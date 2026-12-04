"""Run with python3 -m harness.cli. Only the coordinator holds publishing credentials."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
from urllib.request import urlopen

from .queue import DAILY_LIMIT, Queue, digest, stamp
from .social_queue import confirm_for_published, discover_daily, discovery_report

ROOT = Path(__file__).resolve().parents[1]
REPO = "taehyeonglim/ai-quote"
REMOTE = "https://github.com/" + REPO + ".git"
DEFAULT_STATE = Path.home() / "Library/Application Support/ai-quote-harness"
LABEL = "io.github.taehyeonglim.ai-quote"
TERMINAL = {"published", "held", "rejected"}


def command(args, *, data=None, timeout=75):
    proc = subprocess.run(args, input=data, capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name}: {proc.stderr.strip()[-600:] or proc.stdout.strip()[-300:]}")
    return proc.stdout


def api(endpoint, *, payload=None, method=None, pages=False):
    args = ["gh", "api"]
    if pages:
        args += ["--paginate", "--slurp"]
    if method:
        args += ["--method", method]
    if payload is not None:
        args += ["--input", "-"]
    output = command(args + ["repos/" + REPO + "/" + endpoint],
                     data=json.dumps(payload, ensure_ascii=False) if payload is not None else None)
    return json.loads(output) if output.strip() else None


def issues():
    pages = api("issues?labels=candidate&state=open&per_page=100", pages=True)
    return [clean_issue(i) for page in pages for i in page if "pull_request" not in i]


def clean_issue(item):
    return {k: item.get(k) or ("" if k != "number" else None) for k in ("number", "title", "body")}


def one_issue(number):
    item = api(f"issues/{number}")
    if "pull_request" in item or not any(lab["name"] == "candidate" for lab in item.get("labels", [])):
        raise ValueError(f"#{number} is not a candidate issue")
    return item


def note(issue, key, body):
    marker = "<!-- ai-quote-harness:" + digest(key)[:24] + " -->"
    endpoint = f"issues/{issue}/comments"
    for page in api(endpoint + "?per_page=100", pages=True):
        for comment in page:
            if marker in comment["body"] and comment["user"]["login"] == "taehyeonglim":
                desired = marker + "\n" + body
                if comment["body"] != desired:
                    api(f"issues/comments/{comment['id']}", payload={"body": desired}, method="PATCH")
                return
    api(endpoint, payload={"body": marker + "\n" + body}, method="POST")


def audit_issue(quote_id, reason, *, resolved=False):
    title = "[재검토] " + quote_id
    marker = "<!-- ai-quote-audit:" + quote_id + " -->"
    for page in api("issues?state=all&per_page=100", pages=True):
        for issue in page:
            if issue.get("user", {}).get("login") == "taehyeonglim" and marker in (issue.get("body") or ""):
                if resolved:
                    if issue["state"] == "open":
                        note(issue["number"], title, "재검증 완료 · " + reason)
                        api(f"issues/{issue['number']}", method="PATCH", payload={"state": "closed"})
                else:
                    if issue["state"] == "closed":
                        api(f"issues/{issue['number']}", method="PATCH", payload={"state": "open"})
                    note(issue["number"], title, reason)
                return issue["number"]
    if resolved:
        return None
    new = api("issues", payload={"title": title, "body": marker + "\n" + reason}, method="POST")
    return new["number"]


@contextmanager
def lock(state):
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "run.lock").open("a+") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another harness invocation is active") from error
        yield


def checkout(state, *, refresh=False):
    runtime = state / "runtime"
    if not runtime.exists():
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            dest = Path(tmp) / "clone"
            command(["git", "clone", "--single-branch", "--branch", "main", REMOTE, str(dest)])
            dest.rename(runtime)
    upstream = command(["git", "-C", str(runtime), "remote", "get-url", "origin"]).strip()
    if upstream != REMOTE:
        raise RuntimeError("The private runtime checkout points to an unexpected origin")
    if refresh:
        command(["git", "-C", str(runtime), "fetch", "--quiet", "origin", "main"])
    return runtime


def content(runtime, filename):
    return json.loads(command(["git", "-C", str(runtime), "show", "origin/main:src/data/" + filename]))


def slot(state, row):
    return state / "jobs" / row["key"] / row["fingerprint"]


def text_key(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def publication_record(row, catalog):
    job, result = json.loads(row["payload"]), json.loads(row["result"])
    verdict = result["status"]
    is_audit = job["kind"] == "audit"
    if verdict == "hold" or (not is_audit and verdict != "verified"):
        return None
    decision = {"verified": "verified", "access_limited": "rechecking", "misquoted": "withdrawn"}[verdict]
    evidence = dict(result["evidence"])
    if not evidence.get("checkedAt") or not isinstance(evidence.get("sources"), list) or not evidence.get("stages"):
        raise ValueError("Review evidence is incomplete")
    base = job.get("quote")
    if verdict == "verified":
        quote = dict(result["quote"])
        if is_audit and quote["id"] != base["id"]:
            raise ValueError("A review cannot rename a published quote")
        quote.pop("reviewNote", None)
        quote.pop("reviewUrl", None)
        quote.pop("status", None)
        if not is_audit:
            for seen in catalog:
                identity = (seen["person"], text_key(seen["en"]))
                if identity == (quote["person"], text_key(quote["en"])):
                    if seen.get("status", "published") != "published":
                        raise ValueError("An existing quote is under editorial review: " + seen["id"])
                    evidence.update(quoteId=quote["id"], decision=decision, reason=result["reason"])
                    return {"quote": quote, "evidence": evidence, "duplicateOf": seen}
                if seen["id"] == quote["id"]:
                    raise ValueError("A different published quote already uses this identifier")
    else:
        quote = dict(base)
        quote.update(status=decision, reviewNote=result["reason"], reviewUrl=base["url"])
    if verdict in ("access_limited", "misquoted"):
        relevant = [s for s in evidence["sources"] if s.get("url") and s.get("status") ==
                    ("unavailable" if verdict == "access_limited" else "ok")]
        if relevant:
            quote["reviewUrl"] = next((s["url"] for s in relevant if s["url"] == base["url"]), relevant[0]["url"])
    evidence.update(quoteId=quote["id"], decision=decision, reason=result["reason"])
    return {"quote": quote, "baseQuote": base, "evidence": evidence}


def preflight(record, catalog):
    from .publish import bind, prepare
    # Use the exact publisher gate on each item, so one bad receipt cannot block a batch.
    if record.get("duplicateOf"):
        prepare([], bind([record]))
    else:
        prepare(catalog, bind([record]))


def sidecar(state, quote_id):
    runtime = state / "runtime"
    if not runtime.exists():
        return None
    path = "editorial/evidence/" + quote_id + ".json"
    if not command(["git", "-C", str(runtime), "ls-tree", "origin/main", "--", path]).strip():
        return None
    return json.loads(command(["git", "-C", str(runtime), "show", "origin/main:" + path]))


def reconcile_duplicate(record, dry):
    # Verify the submitted evidence exactly as for a fresh quote. Keep the canonical entry intact.
    q, old = record["quote"], record["duplicateOf"]
    base = "https://taehyeonglim.github.io/ai-quote/"
    if not dry:
        with urlopen(base + "editorial-release.json?check=" + digest(old), timeout=25) as response:
            release = json.load(response)
        revision = release["quotes"].get(old["id"], {})
        if revision.get("record") != digest(old):
            raise RuntimeError("Canonical record is awaiting deployment")
        url = base + "quotes/" + old["id"] + "/"
        with urlopen(url + "?check=" + release["commit"], timeout=25) as response:
            import hashlib
            from .shares import page_has_shares
            body = response.read()
            if (hashlib.sha256(body).hexdigest() != revision.get("html")
                    or not page_has_shares(body, [q["sharedUrl"]])):
                raise RuntimeError("Canonical page has not deployed the verified share")
    return {"state": "dry-run" if dry else "published", "canonical": old["id"],
            "urls": [base + "quotes/" + old["id"] + "/"], "share": q["sharedUrl"]}


def evaluate_one(row, state, catalog):
    from .editorial import evaluate
    directory = slot(state, row)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = evaluate(json.loads(row["payload"]), directory, archive=catalog)
    if result.get("status") not in {"verified", "access_limited", "misquoted", "hold"} or not result.get("reason"):
        raise ValueError("Invalid editorial result")
    return result


def notify_outcome(queue, key, dry):
    row = queue.get(key)
    job = json.loads(row["payload"])
    result = json.loads(row["result"])
    receipt = json.loads(row["receipt"] or "{}")
    published = receipt.get("state") in ("published", "dry-run")
    notes = result["reason"][:1700]
    sources = result.get("evidence", {}).get("sources", [])
    lines = [f"- {source.get('status', 'unknown')} · {source['url']}" for source in sources[:6]
             if source.get("url", "").startswith("https://")]
    if lines:
        notes += "\n\n대조 자료\n" + "\n".join(lines)
    if job["kind"] == "candidate" and not dry:
        number = job["issue"]["number"]
        current = one_issue(number)
        if published:
            message = "공개 완료 · " + " ".join(receipt["urls"]) + "\n\n" + notes
            if "share" in receipt:
                message += "\n\n같은 발언의 추가 공유 기록 · " + receipt["share"]
            note(number, key, message)
            if clean_issue(current) == job["issue"] and current["state"] == "open":
                api(f"issues/{number}", payload={"state": "closed"}, method="PATCH")
        else:
            note(number, key, "검토 보류\n\n" + notes)
    elif job["kind"] == "audit" and not dry:
        if result["status"] != "verified" or job["quote"].get("status") in {"rechecking", "withdrawn"}:
            receipt["reviewIssue"] = audit_issue(job["quote"]["id"], notes, resolved=result["status"] == "verified")
    if published and not dry:
        confirmations = confirm_for_published(queue, job, result, receipt)
        if confirmations:
            receipt["socialAccounts"] = confirmations
    queue.update(key, "published" if published else "held", receipt=receipt)


def publish_batch(queue, state, manifest, dry):
    from .publish import publish, PublishRejected
    keys, records = manifest["keys"], manifest["records"]
    try:
        receipt = publish(records, job_key=manifest["id"], issue=manifest.get("issue"),
                          dry_run=dry, repo=REPO, state_dir=state / "publications" / manifest["id"])
        if receipt["state"] != ("dry-run" if dry else "published"):
            raise RuntimeError("Unconfirmed publication state: " + str(receipt["state"]))
    except PublishRejected as error:
        for key in keys:
            queue.update(key, "rejected", error=str(error))
        queue.configure("publication", "")
        raise
    for key, record in zip(keys, records):
        updated = dict(receipt, publishedQuoteHash=digest(record["quote"]))
        if "addedShare" in record:
            updated.update(canonical=record["quote"]["id"], share=record["addedShare"])
        page = "https://taehyeonglim.github.io/ai-quote/quotes/" + record["quote"]["id"] + "/"
        if page in receipt["urls"]:
            updated["urls"] = [page]
        queue.update(key, "notifying", receipt=updated)
    queue.configure("publication", "")
    for key in keys:
        notify_outcome(queue, key, dry)


def start_batch(queue, state, items, dry):
    keys = [row["key"] for row, _ in items]
    records = [record for _, record in items]
    fingerprint = digest([(row["key"], row["fingerprint"], digest(record)) for row, record in items])
    manifest = {"keys": keys, "records": records, "id": "review-" + fingerprint[:24]}
    if len(items) == 1 and items[0][0]["kind"] == "candidate":
        manifest["issue"] = json.loads(items[0][0]["payload"])["issue"]["number"]
    queue.configure("publication", json.dumps(manifest, ensure_ascii=False))
    for key in keys:
        queue.update(key, "publishing")
    publish_batch(queue, state, manifest, dry)


def concise_error(error):
    text = str(error)
    assertion = re.search(r"AssertionError[^:]*: ([^\n]+)", text)
    return (assertion[1] if assertion else text.splitlines()[0])[:350]


def process(queue, state, rows, catalog, dry, workers):
    from .publish import PublishRejected
    pending = [row for row in rows if row["state"] not in TERMINAL]
    needs_eval = [row for row in pending if not row["result"]]
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        tasks = {}
        pending_evaluations = iter(needs_eval)

        def submit_next():
            row = next(pending_evaluations, None)
            if row is not None:
                queue.update(row["key"], "evaluating")
                tasks[executor.submit(evaluate_one, row, state, catalog)] = row

        for _ in range(workers):
            submit_next()
        while tasks:
            completed, _ = wait(tasks, return_when=FIRST_COMPLETED)
            for future in completed:
                row = tasks.pop(future)
                try:
                    result = future.result()
                    queue.update(row["key"], "ready", result=result)
                    print(row["key"], result["status"], flush=True)
                except Exception as error:
                    queue.update(row["key"], "error", error=str(error))
                    failures.append(row["key"] + ": " + str(error))
                submit_next()
    from .shares import attach_prior, new_share
    audit_batch = []
    sidecars = {}

    def latest_evidence(quote_id):
        if quote_id not in sidecars:
            sidecars[quote_id] = sidecar(state, quote_id)
        return sidecars[quote_id]

    for original in pending:
        row = queue.get(original["key"])
        if not row["result"] or row["state"] in TERMINAL:
            continue
        if row["state"] == "notifying":
            notify_outcome(queue, row["key"], dry)
            continue
        try:
            record = publication_record(row, catalog)
            if record is not None:
                if record.get("duplicateOf"):
                    preflight(record, catalog)
                    old = record["duplicateOf"]
                    merged = new_share(record, latest_evidence(old["id"]))
                    if merged is not None:
                        record = merged
                elif row["kind"] == "audit":
                    record = attach_prior(record, latest_evidence(record["quote"]["id"]))
                if not record.get("duplicateOf"):
                    preflight(record, catalog)
        except (ValueError, KeyError, TypeError, PublishRejected) as error:
            # Journal the model's result as well as the deterministic checker's decision.
            result = json.loads(row["result"])
            result["proposedStatus"] = result["status"]
            result.update(status="hold", reason="개별 근거 검사에서 보류했습니다. " + concise_error(error))
            queue.update(row["key"], "notifying", result=result, receipt={"state": "held"})
            notify_outcome(queue, row["key"], dry)
            continue
        if record is None:
            queue.update(row["key"], "notifying", receipt={"state": "held"})
            notify_outcome(queue, row["key"], dry)
        elif record.get("duplicateOf"):
            receipt = reconcile_duplicate(record, dry)
            queue.update(row["key"], "notifying", receipt=receipt)
            notify_outcome(queue, row["key"], dry)
        elif row["kind"] == "audit":
            audit_batch.append((row, record))
        else:
            start_batch(queue, state, [(row, record)], dry)
            from .publish import bind
            bound, = bind([record])
            sidecars[record["quote"]["id"]] = bound["evidence"]
            catalog[:] = [q for q in catalog if q["id"] != record["quote"]["id"]] + [record["quote"]]
    if audit_batch:
        start_batch(queue, state, audit_batch, dry)
    if failures:
        raise RuntimeError("; ".join(failures))


def restart_review(queue, key, job, state):
    row = queue.restart(key, job)
    directory = slot(state, row)
    if directory.exists():
        directory.rename(directory.with_name(directory.name + ".before-" + str(datetime.now().timestamp())))
    return row


def refresh_access(queue, catalog, state):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    for q in catalog:
        key = "audit-" + q["id"]
        row = queue.get(key)
        if (row and q.get("status") == "rechecking" and row["state"] in {"published", "held"}
                and datetime.fromisoformat(row["updated"]) <= cutoff):
            restart_review(queue, key, {"kind": "audit", "quote": q}, state)


def run(args, queue, state):
    preview_issues = []
    if args.cmd == "discover" or (args.cmd in ("run", "tick") and not args.issue):
        try:
            outcome, preview_issues = discover_daily(queue, state, dry=args.dry_run)
            print(json.dumps(outcome, ensure_ascii=False, indent=2), flush=True)
        except Exception as error:
            # A platform outage should not prevent previously discovered candidates from being reviewed.
            if args.cmd == "discover":
                raise
            print("소셜 후보 발견을 다음 실행에서 재시도합니다. " + concise_error(error), file=sys.stderr)
        if args.cmd == "discover":
            if outcome["state"] == "retry":
                raise RuntimeError("Social discovery will retry on the next scheduled tick")
            return
    runtime = checkout(state, refresh=True)
    catalog = content(runtime, "quotes.json")
    people = content(runtime, "people.json")
    dry = getattr(args, "dry_run", False)
    manifest = queue.setting("publication")
    if manifest:
        publish_batch(queue, state, json.loads(manifest), dry)
        runtime = checkout(state, refresh=True)
        catalog = content(runtime, "quotes.json")
    for row in queue.all():
        if row["state"] == "notifying":
            notify_outcome(queue, row["key"], dry)
    if args.cmd == "retry":
        row = queue.get(args.key)
        if not row:
            raise ValueError("Unknown job: " + args.key)
        job = json.loads(row["payload"])
        if job["kind"] == "audit":
            latest = next(q for q in catalog if q["id"] == job["quote"]["id"])
            job = {"kind": "audit", "quote": latest}
        else:
            current = one_issue(job["issue"]["number"])
            if current["state"] != "open":
                raise ValueError("Candidate has been closed")
            job = {"kind": "candidate", "issue": clean_issue(current)}
        if row["state"] == "rejected" and row["result"] and not args.fresh:
            row = queue.put(row["key"], job)
            queue.update(row["key"], "ready" if row["result"] else "queued")
            row = queue.get(row["key"])
        elif args.fresh or row["state"] in TERMINAL:
            row = restart_review(queue, row["key"], job, state)
        else:
            row = queue.put(row["key"], job)
        if job["kind"] == "candidate" and not queue.reserve(job["issue"]["number"], DAILY_LIMIT):
            raise ValueError("Today's new-candidate allowance is exhausted")
        process(queue, state, [row], catalog, dry, args.workers)
        return
    if args.cmd == "audit":
        rows = []
        for q in catalog:
            key, job = "audit-" + q["id"], {"kind": "audit", "quote": q}
            row = restart_review(queue, key, job, state) if args.refresh else queue.put(key, job)
            rows.append(row)
        # Re-test records formerly rejected as a batch independently after a gate repair.
        for row in rows:
            if row["state"] == "rejected" and row["result"]:
                queue.update(row["key"], "ready")
        process(queue, state, [queue.get(row["key"]) for row in rows], catalog, dry, args.workers)
        return
    refresh_access(queue, catalog, state)
    # Resume unfinished audit work from a previous explicit audit.
    audits = [row for row in queue.all("audit") if row["state"] not in TERMINAL]
    if audits:
        process(queue, state, audits, catalog, dry, args.workers)
        catalog = content(checkout(state, refresh=True), "quotes.json")
    if args.issue:
        current = one_issue(args.issue)
        if current["state"] != "open":
            raise ValueError("Candidate has been closed")
        incoming = [clean_issue(current)]
    else:
        incoming = issues() + preview_issues
    rows = [queue.put("issue-" + str(i["number"]), {"kind": "candidate", "issue": i}) for i in incoming]
    chosen = []
    for person, row in queue.prioritize([r for r in rows if r["state"] not in TERMINAL], people):
        number = json.loads(row["payload"])["issue"]["number"]
        if queue.reserve(number, DAILY_LIMIT):
            chosen.append(row)
            if person:
                queue.configure("last-person", person)
    print(f"선택한 신규·재개 후보 {len(chosen)}건", flush=True)
    process(queue, state, chosen, catalog, dry, args.workers)


def report(queue):
    records = []
    for row in queue.all():
        result = json.loads(row["result"] or "{}")
        receipt = json.loads(row["receipt"] or "{}")
        records.append({"key": row["key"], "state": row["state"], "decision": result.get("status"),
                        "reason": result.get("reason"), "error": row["error"], "attempts": row["attempts"],
                        "updated": row["updated"], "receipt": receipt})
    return records


def diagnose(state, scheduled=False):
    targets = {}
    for tool in ("git", "gh", "codex", "node", "npm"):
        targets[tool] = shutil.which(tool)
        if not targets[tool]:
            raise RuntimeError("Missing executable: " + tool)
    command(["codex", "login", "status"])
    repo = json.loads(command(["gh", "api", "repos/" + REPO]))
    if not repo.get("permissions", {}).get("push"):
        raise RuntimeError("Repository push access is required")
    current = command(["gh", "api", "user", "--jq", ".login"]).strip()
    if current != "taehyeonglim":
        raise RuntimeError("Unexpected GitHub account: " + current)
    info = {"at": stamp(), "inLaunchAgent": scheduled, "tools": targets,
            "repo": REPO, "githubUser": current, "stateDirectory": str(state)}
    if scheduled:
        path = state / "launch-health.json"
        path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        path = state / "launch-health.json"
        info["lastLaunchHealth"] = json.loads(path.read_text()) if path.exists() else None
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return info


def service(state, install, *, analysis_only=False):
    domain = f"gui/{os.getuid()}"
    agents = [(LABEL + ".analysis", "analyze", "analysis/launch", False, state / "analysis")]
    if not analysis_only:
        agents.insert(0, (LABEL, "tick", "launch", True, state))
    runtimes = {}
    dirs = []
    if install:
        for label, _, _, _, runtime_state in agents:
            runtime = checkout(runtime_state, refresh=True)
            if command(["git", "-C", str(runtime), "status", "--porcelain"]).strip():
                raise RuntimeError(f"Private runtime checkout has local changes: {runtime}")
            command(["git", "-C", str(runtime), "merge", "--ff-only", "origin/main"])
            if not (runtime / "harness/analysis_jobs.py").is_file():
                raise RuntimeError("Deploy the analysis harness to main before installing the LaunchAgent")
            runtimes[label] = runtime
        dirs = [str(Path(sys.executable).parent), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
                "/bin", "/usr/sbin", "/sbin"]
        for tool in ("codex", "gh", "git", "node", "npm"):
            if location := shutil.which(tool):
                dirs.insert(0, str(Path(location).parent))
    for label, subcommand, log, on_load, _ in agents:
        path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
        if path.exists():
            if plistlib.loads(path.read_bytes()).get("Label") != label:
                raise RuntimeError("Unexpected LaunchAgent file: " + str(path))
            registered = subprocess.run(["launchctl", "print", domain + "/" + label], capture_output=True)
            if registered.returncode == 0:
                command(["launchctl", "bootout", domain + "/" + label])
            path.unlink()
        if install:
            (state / log).parent.mkdir(parents=True, exist_ok=True)
            spec = {"Label": label, "WorkingDirectory": str(runtimes[label]),
                    "ProgramArguments": [sys.executable, "-m", "harness.cli", "--state-dir", str(state), subcommand],
                    "EnvironmentVariables": {"PATH": ":".join(dict.fromkeys(dirs)), "PYTHONUNBUFFERED": "1",
                                             "PYTHONDONTWRITEBYTECODE": "1"},
                    "RunAtLoad": on_load, "StartInterval": 3600, "ProcessType": "Background", "Umask": 0o077,
                    "StandardOutPath": str(state / (log + ".log")), "StandardErrorPath": str(state / (log + "-errors.log"))}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(plistlib.dumps(spec))
            command(["launchctl", "bootstrap", domain, str(path)])
            print("Installed", path)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    subs = p.add_subparsers(dest="cmd", required=True)
    for name in ("audit", "run", "retry", "tick"):
        sub = subs.add_parser(name)
        sub.add_argument("--workers", type=int, choices=(1, 2, 3), default=2)
        sub.add_argument("--dry-run", action="store_true")
        if name == "audit":
            sub.add_argument("--all", action="store_true", required=True)
            sub.add_argument("--refresh", action="store_true", help="Fetch and review every record again")
        if name in ("run", "tick"):
            sub.add_argument("--issue", type=int)
        if name == "retry":
            sub.add_argument("key")
            sub.add_argument("--fresh", action="store_true", help="Re-fetch even an incomplete cached review")
    subs.add_parser("doctor")
    for name in ("install", "uninstall"):
        subs.add_parser(name).add_argument("--analysis-only", action="store_true", help="Manage only the hourly analysis service")
    subs.add_parser("discover").add_argument("--dry-run", action="store_true")
    analyze = subs.add_parser("analyze", help="Catch up independently reviewed quote analyses")
    analyze.add_argument("--local", action="store_true", help="Generate approved files in this checkout")
    analyze.add_argument("--workers", type=int, choices=(1, 2, 3), default=1)
    analyze.add_argument("--quote", metavar="ID", help="Process one quote")
    analyze.add_argument("--retry-held", action="store_true", help="Revisit held evidence before its daily retry")
    status = subs.add_parser("status")
    status.add_argument("--json", action="store_true")
    status.add_argument("--analysis", action="store_true", help="Show analysis review and publication progress")
    status.add_argument("--discovery", action="store_true", help="Show the latest daily social search and issue deliveries")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    state = args.state_dir.expanduser().resolve()
    os.umask(0o077)
    if args.cmd == "analyze":
        from .analysis_jobs import run as run_analysis
        run_analysis(args)
        return
    if args.cmd == "doctor":
        diagnose(state)
        return
    if args.cmd == "status":
        if args.analysis:
            from .analysis_jobs import read_json
            from .analysis_publish import publication_id
            root = state / "analysis"
            pending = read_json(root / "pending.json", [])
            pending_ids = ([row["placement"]["quoteId"] for row in pending["items"]] if isinstance(pending, dict)
                           else [row["analysis"]["quoteId"] for row in pending])
            print(json.dumps({"review": read_json(root / "status.json"),
                              "pending": pending_ids,
                              "pendingPublication": read_json(root / "publications" / publication_id(pending) / "publisher.json") if pending else None,
                              "publication": read_json(root / "last-publication.json")}, ensure_ascii=False, indent=2))
            return
        if not (state / "queue.db").exists():
            print('{"state":"not-run"}' if args.discovery else "[]" if args.json else "아직 실행 기록이 없습니다.")
            return
        queue = Queue(state / "queue.db")
        try:
            if args.discovery:
                print(json.dumps(discovery_report(queue), ensure_ascii=False, indent=2))
                return
            rows = report(queue)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                for row in rows:
                    print(row["key"], row["state"], row["decision"] or "-", row["error"] or row["reason"] or "")
        finally:
            queue.close()
        return
    if args.cmd == "tick" and not args.dry_run:
        diagnose(state, scheduled=True)
    if args.cmd in ("install", "uninstall"):
        editorial_lock = nullcontext() if args.analysis_only else lock(state)
        with editorial_lock, lock(state / "analysis"):
            service(state, args.cmd == "install", analysis_only=args.analysis_only)
        return
    with tempfile.TemporaryDirectory(prefix="quote-preview-") as preview:
        if args.dry_run:
            # A preview never reserves live quota, changes the live journal or publishes.
            live = state / "queue.db"
            registry = state / "discovery/registry.json"
            state = Path(preview)
            if registry.is_file():
                (state / "discovery").mkdir()
                shutil.copyfile(registry, state / "discovery/registry.json")
            if live.exists():
                from contextlib import closing
                with closing(sqlite3.connect(live.as_uri() + "?mode=ro", uri=True)) as source:
                    with closing(sqlite3.connect(state / "queue.db")) as target:
                        source.backup(target)
        with lock(state):
            queue = Queue(state / "queue.db")
            try:
                run(args, queue, state)
                if args.dry_run and args.cmd != "discover":
                    print(json.dumps(report(queue), ensure_ascii=False, indent=2))
            finally:
                queue.close()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
