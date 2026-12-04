"""Private, resumable editorial queue. A process lock serializes CLI invocations."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.collect import candidate_url, social_post_key

DAILY_LIMIT = 50
SOCIAL_PRIORITY = 34


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def seoul_day():
    return datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()


class Queue:
    def __init__(self, path):
        self.directory = Path(path).parent
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs (
                key TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                fingerprint TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0, result TEXT, receipt TEXT,
                error TEXT, updated TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS starts (
                issue INTEGER PRIMARY KEY, local_day TEXT NOT NULL, social INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS social_runs (
                day TEXT PRIMARY KEY, state TEXT NOT NULL, packet TEXT, summary TEXT, updated TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS social_leads (
                post TEXT PRIMARY KEY, issue INTEGER NOT NULL, lead TEXT NOT NULL,
                day TEXT NOT NULL, confirmed TEXT
            );
            CREATE INDEX IF NOT EXISTS social_issue ON social_leads(issue);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, at TEXT, job TEXT, state TEXT, detail TEXT
            );
        """)
        # Older installations have a two-column reservation ledger. Freeze the category
        # at the first start so later edits to a GitHub issue cannot rebalance today's slots.
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(starts)")}
        if "social" not in columns:
            with self.db:
                self.db.execute("ALTER TABLE starts ADD COLUMN social INTEGER NOT NULL DEFAULT 0")
                for row in self.db.execute("SELECT issue FROM starts").fetchall():
                    self.db.execute("UPDATE starts SET social=? WHERE issue=?",
                                    (self._social_issue(row["issue"]), row["issue"]))

    def close(self):
        self.db.close()

    def get(self, key):
        return self.db.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()

    def all(self, kind=None):
        if kind:
            return list(self.db.execute("SELECT * FROM jobs WHERE kind=? ORDER BY rowid", (kind,)))
        return list(self.db.execute("SELECT * FROM jobs ORDER BY rowid"))

    def setting(self, key):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def configure(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))

    def put(self, key, payload, *, fresh=False):
        fingerprint = digest(payload)
        row = self.get(key)
        if row and not fresh and row["fingerprint"] == fingerprint:
            return row
        if row and row["state"] in ("publishing", "notifying"):
            # A merge may already exist. Reconcile it before importing new input.
            return row
        if row and not fresh and row["receipt"] and payload["kind"] == "audit":
            receipt = json.loads(row["receipt"])
            if receipt.get("publishedQuoteHash") == digest(payload["quote"]):
                return row
        with self.db:
            self.db.execute("""
                INSERT OR REPLACE INTO jobs
                (key,kind,payload,fingerprint,state,updated) VALUES (?,?,?,?,'queued',?)
            """, (key, payload["kind"], json.dumps(payload, ensure_ascii=False), fingerprint, stamp()))
            self.event(key, "queued", fingerprint)
        return self.get(key)

    def event(self, key, state, detail):
        self.db.execute("INSERT INTO events (at,job,state,detail) VALUES (?,?,?,?)",
                        (stamp(), key, state, detail))

    def update(self, key, state, *, result=None, receipt=None, error=None):
        def encode(obj):
            return json.dumps(obj, ensure_ascii=False) if obj is not None else None
        with self.db:
            self.db.execute("""
                UPDATE jobs SET state=?, updated=?, result=COALESCE(?,result),
                  receipt=COALESCE(?,receipt), error=?, attempts=attempts+? WHERE key=?
            """, (state, stamp(), encode(result), encode(receipt), error,
                  int(state == "evaluating"), key))
            self.event(key, state, error or digest(result or receipt or state))

    def restart(self, key, payload):
        # Preserve event history and quota while resetting this input revision for a fresh audit.
        return self.put(key, payload, fresh=True)

    def _social_issue(self, number):
        job = self.get("issue-" + str(number))
        return int(bool(job and social_post_key(candidate_url(json.loads(job["payload"])["issue"]["body"]))))

    def reserve(self, issue, limit=DAILY_LIMIT, day=None):
        day = day or seoul_day()
        with self.db:
            if self.db.execute("SELECT 1 FROM starts WHERE issue=?", (issue,)).fetchone():
                return True
            used = self.db.execute("SELECT COUNT(*) FROM starts WHERE local_day=?", (day,)).fetchone()[0]
            if used >= limit:
                return False
            self.db.execute("INSERT INTO starts(issue,local_day,social) VALUES (?,?,?)", (issue, day, self._social_issue(issue)))
            return True

    def prioritize(self, rows, people, *, priority=SOCIAL_PRIORITY, day=None):
        """Resume started work, then fill reserved social slots and ordinary slots."""
        ranked = self.rotate(rows, people)
        started = {row[0] for row in self.db.execute("SELECT issue FROM starts")}
        prior_social = self.db.execute(
            "SELECT COUNT(*) FROM starts WHERE local_day=? AND social=1", (day or seoul_day(),)
        ).fetchone()[0]
        resumed, social, other = [], [], []
        for item in ranked:
            issue = json.loads(item[1]["payload"])["issue"]
            if issue["number"] in started:
                resumed.append(item)
            elif social_post_key(candidate_url(issue["body"])):
                social.append(item)
            else:
                other.append(item)
        remaining = max(0, priority - prior_social)
        return resumed + social[:remaining] + other + social[remaining:]

    def rotate(self, rows, people):
        """Put the oldest candidate for the next available person first."""
        rows = sorted(rows, key=lambda row: json.loads(row["payload"])["issue"]["number"])
        names = [p["name"] for p in people]
        last = self.setting("last-person")
        start = (names.index(last) + 1) if last in names else 0
        order = names[start:] + names[:start]
        ranked = []
        while rows:
            consumed = False
            for name in order:
                for i, row in enumerate(rows):
                    issue = json.loads(row["payload"])["issue"]
                    if name in issue["body"] or name in issue["title"]:
                        ranked.append((name, rows.pop(i)))
                        consumed = True
                        break
            if not consumed:
                ranked.extend(("", row) for row in rows)
                break
        return ranked
