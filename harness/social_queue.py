"""Daily, crash-resumable delivery of social discovery evidence to candidate issues."""
import json

from scripts.collect import known_issues, social_post_key, upsert_candidate
from .queue import digest, seoul_day, stamp

REPO = "taehyeonglim/ai-quote"


def _key(url):
    parts = social_post_key(url)
    return ":".join(parts) if parts else None


def _update(queue, day, state, packet, summary):
    with queue.db:
        queue.db.execute(
            "INSERT OR REPLACE INTO social_runs VALUES (?,?,?,?,?)",
            (day, state, json.dumps(packet, ensure_ascii=False) if packet is not None else None,
             json.dumps(summary, ensure_ascii=False), stamp()))


def discovery_report(queue, day=None):
    if day:
        row = queue.db.execute("SELECT * FROM social_runs WHERE day=?", (day,)).fetchone()
    else:
        row = queue.db.execute("SELECT * FROM social_runs ORDER BY day DESC LIMIT 1").fetchone()
    if not row:
        return {"state": "not-run", "day": day}
    summary = json.loads(row["summary"])
    for lead in summary.get("leads", []):
        job = queue.get("issue-" + str(lead["issue"]))
        if job:
            result = json.loads(job["result"] or "{}")
            lead["review"] = {"state": job["state"], "decision": result.get("status"),
                              "reason": result.get("reason"), "receipt": json.loads(job["receipt"] or "{}")}
        saved = queue.db.execute("SELECT confirmed FROM social_leads WHERE post=?", (_key(lead["url"]),)).fetchone()
        if saved and saved["confirmed"]:
            lead["accountConfirmation"] = json.loads(saved["confirmed"])
    return {"day": row["day"], "state": row["state"], "updated": row["updated"], **summary}


def _checked_profiles(queue, state, issue, result, receipt):
    from .discovery import confirm_account

    if (result.get("status") != "verified" or receipt.get("state") != "published" or not receipt.get("urls")):
        return []
    evidence = result.get("evidence") or {}
    stages = evidence.get("stages") or {}
    if (stages.get("verify", {}).get("decision") != "pass"
            or stages.get("review", {}).get("decision") != "pass"):
        return []
    record = result.get("quote") or {}
    checked = {_key(s["url"]) for s in evidence.get("sources", []) if s.get("url") and s.get("status") == "ok"}
    verified = {_key(record.get(k, "")) for k in ("url", "sharedUrl")} & checked
    updates = []
    for row in queue.db.execute("SELECT * FROM social_leads WHERE issue=? AND confirmed IS NULL", (issue,)):
        lead = json.loads(row["lead"])
        if row["post"] not in verified or not lead.get("profileUrl") or not lead.get("authorConfirmed"):
            continue
        outcome = confirm_account(state, lead["profileUrl"], [lead["url"]])
        with queue.db:
            queue.db.execute("UPDATE social_leads SET confirmed=? WHERE post=?",
                             (json.dumps(outcome, ensure_ascii=False), row["post"]))
        updates.append(outcome)
    return updates


def confirm_for_published(queue, job, result, receipt):
    if job["kind"] == "candidate":
        return _checked_profiles(queue, queue.directory, job["issue"]["number"], result, receipt)
    return []


def confirm_previous(queue, state, number):
    # Discovery may revisit a previously reviewed submission under its platform alias.
    previous = queue.get("issue-" + str(number))
    if previous and previous["state"] == "published":
        _checked_profiles(queue, state, number, json.loads(previous["result"]), json.loads(previous["receipt"]))


def _deliver(queue, state, day, packet, dry):
    from .discovery import acknowledge_leads
    summary = {"searchedAt": packet.get("searchedAt"), "stats": packet["stats"],
               "failures": packet.get("failures", []), "leads": []}
    checkpoint = queue.db.execute("SELECT summary FROM social_runs WHERE day=?", (day,)).fetchone()
    if checkpoint:
        summary["leads"] = json.loads(checkpoint["summary"]).get("leads", [])
    delivered = {_key(row["url"]) for row in summary["leads"]}
    known = known_issues(repo=REPO) if any(_key(lead["url"]) not in delivered for lead in packet["leads"]) else {}
    synthetic = []
    for lead in packet["leads"]:
        key = _key(lead["url"])
        if not key:
            raise ValueError("Discovery returned an invalid social post URL")
        if key in delivered:
            if not dry:
                durable = queue.db.execute("SELECT issue FROM social_leads WHERE post=?", (key,)).fetchone()
                acknowledge_leads(state, [lead])
                if durable:
                    confirm_previous(queue, state, durable["issue"])
            continue
        previously = queue.db.execute("SELECT issue FROM social_leads WHERE post=?", (key,)).fetchone()
        action, issue = upsert_candidate(lead, known, dry_run=dry, reopen=False, repo=REPO)
        if dry and issue.get("number") is None:
            issue["number"] = 1_000_000_000 + int(digest(key)[:8], 16)
            synthetic.append({k: issue[k] for k in ("number", "body", "title")})
        number = issue["number"]
        with queue.db:
            queue.db.execute("""
                INSERT INTO social_leads(post, issue, lead, day) VALUES (?,?,?,?)
                ON CONFLICT(post) DO UPDATE SET issue=excluded.issue, lead=excluded.lead
                """, (key, number, json.dumps(lead, ensure_ascii=False), day))
        summary["leads"].append({"url": lead["url"], "platform": key.split(":")[0], "issue": number,
                                 "action": action, "profileUrl": lead.get("profileUrl"),
                                 "seenBefore": bool(previously)})
        delivered.add(key)
        _update(queue, day, "delivering", packet, summary)
        if not dry:
            acknowledge_leads(state, [lead])
            confirm_previous(queue, state, number)
    _update(queue, day, "complete", packet, summary)
    return synthetic


def _resume_delivery(queue, state, day, packet, dry):
    try:
        return _deliver(queue, state, day, packet, dry)
    except Exception as error:
        row = queue.db.execute("SELECT summary FROM social_runs WHERE day=?", (day,)).fetchone()
        summary = json.loads(row["summary"])
        summary["deliveryError"] = str(error)[:700]
        _update(queue, day, "delivering", packet, summary)
        raise


def discover_daily(queue, state, *, dry=False, day=None, refresh=False):
    """Persist a search packet before issue upserts so delivery can resume independently."""
    from .discovery import discover
    day = day or seoul_day()
    preview_issues = []
    waiting = list(queue.db.execute(
        "SELECT day,packet FROM social_runs WHERE state='delivering' ORDER BY day"))
    for row in waiting:
        preview_issues.extend(_resume_delivery(queue, state, row["day"], json.loads(row["packet"]), dry))
    previous = discovery_report(queue, day)
    if previous["state"] == "complete" and not refresh:
        return previous, preview_issues
    try:
        packet = discover(state, dry_run=dry)
    except Exception as error:
        _update(queue, day, "retry", None, {"failures": [str(error)[:700]], "leads": []})
        raise
    if packet["stats"].get("allFailed") and not packet["leads"]:
        summary = {"stats": packet["stats"], "failures": packet.get("failures", []),
                   "searchedAt": packet.get("searchedAt"), "leads": []}
        _update(queue, day, "retry", packet, summary)
        return discovery_report(queue, day), preview_issues
    _update(queue, day, "delivering", packet,
            {"searchedAt": packet.get("searchedAt"), "stats": packet["stats"], "leads": []})
    preview_issues.extend(_resume_delivery(queue, state, day, packet, dry))
    return discovery_report(queue, day), preview_issues
