"""Incremental commentary runs. Editorial publication and its quota use separate state."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess

from .publish import SLUG, canonical, digest, get_public, save

ROOT = Path(__file__).resolve().parents[1]
ANALYSES = "editorial/analysis"
EVIDENCE = "editorial/evidence"


def validate_records(quotes, evidence, records):
    bundle = {"quotes": quotes, "evidence": evidence, "analyses": records}
    proc = subprocess.run(["node", str(ROOT / "scripts/check-analysis.mjs"), "--bundle"],
                          input=canonical(bundle), capture_output=True, text=True, timeout=45)
    if proc.returncode:
        raise ValueError("Analysis evidence gate: " + proc.stderr[-1300:])


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


class Snapshot:
    def __init__(self, directory, revision=None):
        self.directory = Path(directory)
        self.revision = revision
        self.quotes = {q["id"]: q for q in self.read("src/data/quotes.json")}

    def read(self, path):
        if self.revision is None:
            return read_json(self.directory / path)
        result = subprocess.run(["git", "-C", str(self.directory), "show", self.revision + ":" + path],
                                capture_output=True)
        if result.returncode:
            if b"does not exist" in result.stderr or b"exists on disk, but not in" in result.stderr:
                return None
            raise RuntimeError("Cannot read pinned analysis inputs: " + path)
        return json.loads(result.stdout)


def eligible(quote, evidence):
    return (quote.get("status", "published") == "published" and isinstance(evidence, dict)
            and evidence.get("decision") == "verified" and evidence.get("quoteId") == quote["id"]
            and evidence.get("quoteDigest") == digest(quote))


def _prepare(quote, snapshot, state, version, live, retry_held, run_agent):
    identifier = quote["id"]
    if not SLUG.fullmatch(identifier):
        raise ValueError("Invalid quote ID")
    evidence = snapshot.read(f"{EVIDENCE}/{identifier}.json")
    if not eligible(quote, evidence):
        return {"state": "ineligible"}
    quote_hash = digest(quote)
    if live is not None:
        page = live.get("quotes", {}).get(identifier, {})
        if page.get("record") != quote_hash or not re.fullmatch(r"[a-f0-9]{64}", page.get("png") or ""):
            return {"state": "awaiting-pages"}
    filename = f"{ANALYSES}/{identifier}.json"
    before = snapshot.read(filename)
    if (before and before.get("quoteDigest") == quote_hash and before.get("rubricVersion") == version):
        try:
            validate_records([quote], {identifier: evidence}, [before])
            return {"state": "current"}
        except ValueError:
            # Stale or malformed tracked records are repaired only by a freshly reviewed result.
            pass
    inputs = {"quote": quote_hash, "evidence": digest(evidence), "rubric": version}
    if before is not None:
        inputs["trackedAnalysis"] = digest(before)
    key = digest(inputs)
    workdir = state / "jobs" / identifier / key
    workdir.mkdir(parents=True, exist_ok=True)
    result_file = workdir / "result.json"
    cached = read_json(result_file, {})
    if cached.get("status") == "held":
        checked = datetime.fromisoformat(cached["checkedAt"])
        if not retry_held and datetime.now(timezone.utc) - checked < timedelta(days=1):
            return {"state": "held", "reason": cached["reason"]}
    if cached.get("status") != "approved":
        # A transport failure leaves a partial stage directory for the same attempt.
        # Retrying an editorial hold opens a fresh set of sources and model stages.
        attempt = int(cached.get("attempt", 0)) + 1
        attempt_dir = workdir / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        result = run_agent(quote, attempt_dir, evidence=evidence)
        if result.get("status") not in {"approved", "held"}:
            raise ValueError("Unrecognized analysis result")
        cached = dict(result, attempt=attempt, checkedAt=datetime.now(timezone.utc).isoformat())
        if cached["status"] == "approved":
            validate_records([quote], {identifier: evidence}, [cached["analysis"]])
        save(result_file, cached)
    if cached["status"] == "held":
        return {"state": "held", "reason": cached["reason"]}
    record = cached["analysis"]
    if record["quoteId"] != identifier or record["quoteDigest"] != quote_hash or record["rubricVersion"] != version:
        raise ValueError("Analysis result belongs to another quote or rubric revision")
    validate_records([quote], {identifier: evidence}, [record])
    return {"state": "approved", "item": {"analysis": record, "baseDigest": digest(before),
                                          "evidenceDigest": digest(evidence)}}


def generate(snapshot, state, *, workers, target=None, live=None, retry_held=False, local=False):
    from .analysis import analyze_quote, rubric_version
    version = rubric_version()
    outcomes, items = {}, []
    previous = read_json(state / "status.json", {})
    completed = dict(previous.get("quotes", {})) if previous.get("rubricVersion") == version else {}
    completed = {key: value for key, value in completed.items() if key in snapshot.quotes}
    if target and target not in snapshot.quotes:
        raise ValueError("Unknown quote: " + target)
    quotes = [snapshot.quotes[target]] if target else list(snapshot.quotes.values())
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks = {pool.submit(_prepare, q, snapshot, state, version, live, retry_held, analyze_quote): q for q in quotes}
        for finished in as_completed(tasks):
            quote = tasks[finished]
            qid = quote["id"]
            try:
                outcome = finished.result()
                if outcome["state"] == "approved":
                    item = outcome.pop("item")
                    if local:
                        current = Snapshot(snapshot.directory)
                        before = current.read(f"{ANALYSES}/{qid}.json")
                        if (current.quotes.get(qid) != quote or digest(before) != item["baseDigest"]
                                or digest(current.read(f"{EVIDENCE}/{qid}.json")) != item["evidenceDigest"]):
                            raise ValueError("Local inputs changed during review. Run again against the current record.")
                        save(snapshot.directory / ANALYSES / (qid + ".json"), item["analysis"])
                    items.append(item)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as error:
                outcome = {"state": "error", "reason": str(error)[:1400]}
            outcomes[qid] = outcome
            print(qid, outcome["state"], outcome.get("reason", "")[:200], flush=True)
            completed[qid] = outcome
            save(state / "status.json", {"rubricVersion": version, "updatedAt": datetime.now(timezone.utc).isoformat(),
                                         "quotes": completed})
    return outcomes, sorted(items, key=lambda r: r["analysis"]["quoteId"])


def deliver(items, state, pending):
    from .analysis_publish import InputsChanged, publish_analysis
    try:
        receipt = publish_analysis(items, state)
        save(state / "last-publication.json", receipt)
    except InputsChanged as error:
        save(state / "superseded" / (digest(items) + ".json"), {"items": items, "reason": str(error)})
    pending.unlink()


def published_snapshot(state):
    from .analysis import rubric_version
    from .cli import checkout, command
    archive = checkout(state, refresh=True)
    revision = command(["git", "-C", str(archive), "rev-parse", "origin/main"]).strip()
    release = json.loads(get_public("editorial-release.json", revision))
    if release.get("analysisRubric") != rubric_version():
        raise RuntimeError("Deployed and installed analysis versions differ. After Pages finishes, run "
                           "python3 -m harness.cli install --analysis-only from the updated checkout.")
    return Snapshot(archive, revision), release


def run(args):
    from .cli import lock
    state = args.state_dir.expanduser().resolve() / "analysis"
    with lock(state):
        if args.local:
            outcomes, _ = generate(Snapshot(ROOT), state, workers=args.workers, target=args.quote,
                                   retry_held=args.retry_held, local=True)
        else:
            pending = state / "pending.json"
            snapshot, release = published_snapshot(state)
            queued = read_json(pending)
            if queued:
                deliver(queued, state, pending)
                # A resumed merge may have changed main and Pages during this invocation.
                snapshot, release = published_snapshot(state)
            outcomes, items = generate(snapshot, state, workers=args.workers,
                                       target=args.quote, live=release, retry_held=args.retry_held)
            # The CI path allowlist accepts at most 64 analysis records per PR.
            for start in range(0, len(items), 64):
                batch = items[start:start + 64]
                save(pending, batch)
                deliver(batch, state, pending)
        if any(result["state"] == "error" for result in outcomes.values()):
            raise RuntimeError("One or more analyses failed; see " + str(state / "status.json"))
