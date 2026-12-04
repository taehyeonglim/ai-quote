"""Trusted publisher. Only this module uses GitHub write credentials."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
QUOTE_FILE = "src/data/quotes.json"
EVIDENCE = "editorial/evidence"
SHA = re.compile(r"^[0-9a-f]{40}$")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SITE = "https://taehyeonglim.github.io/ai-quote/"
REPO = "taehyeonglim/ai-quote"


class PublishPending(RuntimeError):
    """Temporary failure. Resume the same receipt on the next run."""


class PublishRejected(RuntimeError):
    """Content, branch or evidence diverged. A new review is needed."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def save(path, value):
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(pretty(value))
        os.replace(temporary, path)


def bind(records):
    bound = []
    for item in records:
        q = item["quote"]
        if not SLUG.fullmatch(q["id"]):
            raise PublishRejected("Invalid quote ID")
        evidence = dict(item["evidence"])
        if evidence.get("quoteId") != q["id"]:
            raise PublishRejected("Evidence belongs to another quote")
        evidence["quoteDigest"] = digest(q)
        bound_record = dict(quote=q, evidence=evidence, baseQuote=item.get("baseQuote"))
        if "baseEvidenceDigest" in item:
            bound_record["baseEvidenceDigest"] = item["baseEvidenceDigest"]
        bound.append(bound_record)
    return sorted(bound, key=lambda item: item["quote"]["id"])


def prepare(base, records):
    items = {q["id"]: q for q in base}
    for item in records:
        q = item["quote"]
        previous = items.get(q["id"])
        if previous != item["baseQuote"] and previous != q:
            raise PublishRejected(f'{q["id"]}: the reviewed base record has changed')
        if previous is not None and item["baseQuote"] is None:
            raise PublishRejected(f'{q["id"]}: an existing quote occupies this ID')
        items[q["id"]] = q
    result = list(items.values())
    bundle = {"before": base, "after": result, "evidence": [r["evidence"] for r in records]}
    run = subprocess.run(["node", str(ROOT / "scripts/check-editorial.mjs"), "--bundle"],
                         input=canonical(bundle), text=True, capture_output=True, timeout=30)
    if run.returncode:
        raise PublishRejected("Editorial record validation failed: " + run.stderr[-2000:])
    return result


class GitHub:
    def __init__(self, repo):
        if repo != REPO:
            raise PublishRejected("This publisher is configured for " + REPO)
        self.prefix = "repos/" + repo + "/"

    def api(self, endpoint, *, method="GET", data=None, missing=False):
        command = ["gh", "api", "--method", method, self.prefix + endpoint]
        if data is not None:
            command += ["--input", "-"]
        try:
            proc = subprocess.run(command, input=canonical(data) if data is not None else None,
                                  text=True, capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PublishPending("GitHub request did not finish") from exc
        if proc.returncode:
            if missing and "HTTP 404" in proc.stderr:
                return None
            if "(HTTP 409)" in proc.stderr and method == "PUT":
                raise PublishRejected("PR head changed while merging")
            raise PublishPending(f"GitHub {method} {endpoint}: {proc.stderr.strip()[:400]}")
        return json.loads(proc.stdout) if proc.stdout.strip() else None

    def ref(self, name, *, missing=False):
        value = self.api("git/ref/heads/" + name, missing=missing)
        return value["object"]["sha"] if value else None

    def file(self, path, sha, *, missing=False):
        row = self.api("contents/" + path + "?" + urlencode({"ref": sha}), missing=missing)
        if row is None:
            return None
        if row.get("encoding") == "none":
            row = self.api("git/blobs/" + row["sha"])
        return json.loads(base64.b64decode(row["content"], validate=False))

    def pr(self, branch):
        rows = self.api("pulls?" + urlencode({"base": "main", "state": "all", "head": REPO.split("/")[0] + ":" + branch}))
        return next((r for r in rows if r["head"]["repo"] and r["head"]["repo"]["full_name"] == REPO), None)

    def run_for(self, workflow, sha, event, branch):
        args = urlencode({"head_sha": sha, "event": event, "branch": branch, "per_page": 10})
        rows = self.api(f"actions/workflows/{workflow}/runs?{args}")["workflow_runs"]
        return next((r for r in rows if r["head_sha"] == sha and r["head_branch"] == branch
                     and r["path"] == ".github/workflows/" + workflow
                     and r["head_repository"] and r["head_repository"]["full_name"] == REPO), None)


def assert_same_head(pr, expected):
    if pr["head"]["sha"] != expected or pr["base"]["ref"] != "main":
        raise PublishRejected("PR changed after its editorial revision was recorded")


def pr_head_visible(gh, pr, head, branch, previous):
    # Git refs and the pull request read model propagate separately after
    # a fast-forward. Only the previous head we wrote is eligible to wait.
    if (previous and pr["base"]["ref"] == "main"
            and pr["head"]["sha"] == previous and gh.ref(branch) == head):
        return False
    assert_same_head(pr, head)
    return True


def commit_revision(gh, base_sha, old_head, branch, records, receipt, path):
    previous = gh.file(QUOTE_FILE, base_sha)
    for record in records:
        if "baseEvidenceDigest" in record:
            key = record["quote"]["id"]
            prior = gh.file(f"{EVIDENCE}/{key}.json", base_sha, missing=True)
            if digest(prior) != record["baseEvidenceDigest"]:
                raise PublishRejected(f"{key}: review evidence changed; retry against the latest main")
    next_records = prepare(previous, records)
    contents = {f'{EVIDENCE}/{r["quote"]["id"]}.json': pretty(r["evidence"]) for r in records}
    if next_records != previous:
        contents[QUOTE_FILE] = pretty(next_records)
    return write_revision(gh, base_sha, old_head, branch, contents, receipt, path, "Publish verified editorial records")


def write_revision(gh, base_sha, old_head, branch, contents, receipt, path, message):
    parent = gh.api("git/commits/" + base_sha)
    tree = gh.api("git/trees", method="POST", data={
        "base_tree": parent["tree"]["sha"],
        "tree": [{"path": key, "mode": "100644", "type": "blob", "content": value} for key, value in contents.items()]
    })
    if tree["sha"] == parent["tree"]["sha"]:
        raise PublishRejected("All records already exist identically on main; use the originating publication receipt")
    parents = [old_head, base_sha] if old_head else [base_sha]
    commit = gh.api("git/commits", method="POST", data={
        "tree": tree["sha"], "parents": parents,
        "message": message + "\n\nAI-Quote-Bundle: " + receipt["bundle"],
    })
    head = commit["sha"]
    # Persist before the ref mutation. Recovery distinguishes a lost HTTP reply
    # from an unrelated change to the branch.
    receipt.update(base=base_sha, head=head, previous=old_head)
    save(path, receipt)
    advance_ref(gh, branch, head, old_head)
    return head


def advance_ref(gh, branch, head, old_head):
    if old_head:
        gh.api("git/refs/heads/" + branch, method="PATCH", data={"sha": head, "force": False})
    else:
        gh.api("git/refs", method="POST", data={"ref": "refs/heads/" + branch, "sha": head})


def verify_remote_revision(gh, head, receipt, records):
    commit = gh.api("git/commits/" + head)
    if (not commit["message"].endswith("AI-Quote-Bundle: " + receipt["bundle"])
            or commit["parents"][-1]["sha"] != receipt["base"]):
        raise PublishRejected("Existing branch is not the expected publisher revision")
    base = receipt["base"]
    expected = prepare(gh.file(QUOTE_FILE, base), records)
    if gh.file(QUOTE_FILE, head) != expected:
        raise PublishRejected("Remote quote data differs from the reviewed batch")
    def check_evidence(item):
        actual = gh.file(f'{EVIDENCE}/{item["quote"]["id"]}.json', head)
        if actual != item["evidence"]:
            raise PublishRejected("Remote evidence differs from the reviewed batch")
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(check_evidence, records))
    # GitHub's trees are content-addressed. Rebuilding the expected tree from
    # the trusted parent also detects changes to scripts, workflows and modes.
    expected_paths = {f'{EVIDENCE}/{r["quote"]["id"]}.json': pretty(r["evidence"]) for r in records}
    if gh.file(QUOTE_FILE, base) != expected:
        expected_paths[QUOTE_FILE] = pretty(expected)
    base_tree = gh.api("git/commits/" + base)["tree"]["sha"]
    tree = gh.api("git/trees", method="POST", data={
        "base_tree": base_tree,
        "tree": [{"path": k, "mode": "100644", "type": "blob", "content": v} for k, v in expected_paths.items()],
    })
    if tree["sha"] != commit["tree"]["sha"]:
        raise PublishRejected("Remote tree includes changes outside the approved records")


def workflow_passed(gh, name, sha, event, branch, required_job, retry_failed=None):
    run = gh.run_for(name, sha, event, branch)
    if not run or run["status"] != "completed":
        return False
    if run["conclusion"] != "success":
        if (retry_failed and run["conclusion"] in {"failure", "timed_out", "cancelled"}
                and run["run_attempt"] == 1 and retry_failed(run)):
            return False
        raise PublishPending("Workflow requires repair or rerun: " + run["html_url"] + " (" + str(run["conclusion"]) + ")")
    jobs = gh.api(f'actions/runs/{run["id"]}/attempts/{run["run_attempt"]}/jobs')["jobs"]
    if not any(job["name"] == required_job and job["conclusion"] == "success" for job in jobs):
        raise PublishRejected("Required check did not run successfully: " + required_job)
    return True


def get_public(path, merge, *, digest_only=False):
    url = SITE + path + "?revision=" + merge
    try:
        with urlopen(Request(url, headers={"User-Agent": "AI-Quote-Release-Check/1.0"}), timeout=15) as response:
            if response.status != 200 or not response.geturl().startswith(SITE):
                raise PublishPending("Unexpected Pages response")
            if digest_only:
                hashed = hashlib.sha256()
                while chunk := response.read(1024 * 1024):
                    hashed.update(chunk)
                return hashed.hexdigest()
            if path == "editorial-release.json":
                return response.read()
            return response.read(4_000_000)
    except (URLError, TimeoutError) as exc:
        raise PublishPending("Public Pages address is not yet readable") from exc


def live_revision(gh, merge, records):
    try:
        manifest = json.loads(get_public("editorial-release.json", merge))
    except (ValueError, PublishPending):
        return None
    served = manifest.get("commit", "")
    if not SHA.fullmatch(served):
        return None
    if served != merge:
        comparison = gh.api(f"compare/{merge}...{served}", missing=True)
        if not comparison or comparison["status"] != "ahead":
            return None
    def check(item):
        q = item["quote"]
        row = manifest.get("quotes", {}).get(q["id"], {})
        if row.get("record") != digest(q):
            return False
        data = get_public(f'quotes/{q["id"]}/', merge)
        if hashlib.sha256(data).hexdigest() != row.get("html"):
            return False
        additional = item["evidence"].get("additionalShares", [])
        if additional:
            from .shares import page_has_shares
            if not page_has_shares(data, [share["quote"]["sharedUrl"] for share in additional]):
                return False
        if item["evidence"]["decision"] == "verified":
            expected = row.get("png")
            if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                return False
            png = get_public(f'cards/{q["id"]}.png', merge)
            if hashlib.sha256(png).hexdigest() != expected:
                return False
            image_path = f'social/quotes/{q["id"]}.png'
        else:
            if "png" not in row or row["png"] is not None:
                return False
            image_path = "social/brand.png"
        expected_preview = row.get("preview")
        return bool(expected_preview and hashlib.sha256(get_public(image_path, merge)).hexdigest() == expected_preview)
    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            if all(pool.map(check, records)):
                return served
    except PublishPending:
        pass
    return None


def wait_for(check, deadline, message):
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise PublishPending(message)
        time.sleep(min(6, max(0, deadline - time.monotonic())))


def publish(records, *, job_key, issue=None, dry_run=False, repo=REPO, state_dir=None, wait_seconds=360):
    """Resume a stable content-only PR, gate its exact SHA, verify the Pages artifact.

    The caller owns closing the candidate issue after a published receipt.
    Pass a per-batch directory to persist progress across crashes.
    """
    records = bind(records)
    fingerprint = digest({"job": job_key, "records": records, "repository": repo})
    branch = "editorial/quotes-" + fingerprint[:24]
    path = Path(state_dir) / "publisher.json" if state_dir else None
    gh = GitHub(repo)
    urls = [SITE + "quotes/" + r["quote"]["id"] + "/" for r in records]
    if dry_run:
        prepare(gh.file(QUOTE_FILE, gh.ref("main")), records)
        return {"state": "dry-run", "pr": None, "head": None, "merge": None, "urls": urls}

    body = "조사·독립 검증·편집 판정과 공개 상태를 각 발언의 증거 파일에서 확인할 수 있습니다."
    if issue is not None:
        body += "\n\n후보 이슈 #" + str(int(issue))
    return publish_checked(gh, records, fingerprint, branch, path, urls, wait_seconds,
                           create_revision=commit_revision, verify_revision=verify_remote_revision,
                           is_live=live_revision, workflow="editorial.yml", required_job="Verify editorial records",
                           title=f"발언 검증 결과 {len(records)}건 반영", body=body)


def publish_checked(gh, records, fingerprint, branch, path, urls, wait_seconds, *,
                    create_revision, verify_revision, is_live, workflow, required_job, title, body):
    receipt = json.loads(path.read_text()) if path and path.exists() else {"bundle": fingerprint}
    if receipt["bundle"] != fingerprint:
        raise PublishRejected("The durable receipt belongs to another batch")
    deadline = time.monotonic() + wait_seconds
    pr = gh.pr(branch)
    remote_head = gh.ref(branch, missing=True)
    head = receipt.get("head")
    if head is None and (remote_head or pr):
        # Recovery if the local machine was replaced. Check the complete remote
        # tree against the locally supplied and revalidated records.
        head = remote_head or pr["head"]["sha"]
        if pr and pr["state"] == "closed" and not pr["merged_at"]:
            raise PublishRejected("The publication PR was closed without merging")
        commit = gh.api("git/commits/" + head)
        receipt.update(base=commit["parents"][-1]["sha"], head=head, previous=None)
    elif head and remote_head != head:
        if receipt.get("merge") or (pr and pr["merged_at"]):
            if remote_head:
                raise PublishRejected("The publication branch moved after merging")
        elif remote_head == receipt.get("previous"):
            advance_ref(gh, branch, head, remote_head)
        else:
            raise PublishRejected("The publication branch was changed outside this run")
    if head:
        verify_revision(gh, head, receipt, records)
    if pr:
        # When recovering after a locally initiated branch update GitHub can
        # briefly serve the old PR head. It may never be merged under this check.
        wait_for(lambda: pr_head_visible(gh, gh.api("pulls/" + str(pr["number"])),
                                         head, branch, receipt.get("previous")),
                 deadline, "Waiting for the recorded PR revision")
        if pr["state"] == "closed" and not pr["merged_at"]:
            raise PublishRejected("The publication PR was closed without merging")
    def retry_failed(run):
        # A single retry recovers transient runner/deployment failures. A
        # repeated deterministic failure remains visible in the linked check.
        key = str(run["id"]) + ":" + str(run["run_attempt"])
        retried = receipt.setdefault("retriedRuns", [])
        if key in retried:
            return False
        gh.api("actions/runs/" + str(run["id"]) + "/rerun", method="POST")
        retried.append(key)
        save(path, receipt)
        return True

    if pr and pr["merged_at"]:
        merge = pr["merge_commit_sha"]
    else:
        while True:
            base = gh.ref("main")
            if not head or receipt.get("base") != base:
                head = create_revision(gh, base, head, branch, records, receipt, path)
            if not pr:
                pr = gh.api("pulls", method="POST", data={
                    "base": "main", "head": branch, "title": title, "body": body,
                })
            receipt.update(pr=pr["number"], prUrl=pr["html_url"])
            save(path, receipt)

            def checked():
                if not pr_head_visible(gh, gh.api("pulls/" + str(pr["number"])),
                                       head, branch, receipt.get("previous")):
                    return False
                return workflow_passed(gh, workflow, head, "pull_request", branch, required_job, retry_failed)
            wait_for(checked, deadline, required_job + " is still pending: " + pr["html_url"])
            if gh.ref("main") == base:
                break
            if time.monotonic() >= deadline:
                raise PublishPending("Base branch advanced; resume to refresh its checks")
        reply = gh.api(f'pulls/{pr["number"]}/merge', method="PUT", data={"sha": head, "merge_method": "squash"})
        if not reply.get("merged"):
            raise PublishPending("GitHub has not merged the verified revision")
        merge = reply["sha"]
    receipt.update(pr=pr["number"], prUrl=pr["html_url"], head=head, merge=merge, state="awaiting-pages")
    save(path, receipt)
    wait_for(lambda: workflow_passed(gh, "pages.yml", merge, "push", "main", "deploy", retry_failed),
             deadline, "The matching Pages deployment has not completed: " + merge)
    served = wait_for(lambda: is_live(gh, merge, records), deadline,
                      "Public Pages does not yet serve the verified record and HTML digests")
    receipt.update(state="published", servedCommit=served, urls=urls)
    save(path, receipt)
    return receipt
