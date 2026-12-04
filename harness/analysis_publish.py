"""Publish only reviewed analysis records, through an exact-head PR and Pages check."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json

from .analysis_jobs import ANALYSES, EVIDENCE, eligible, validate_records
from .publish import (GitHub, PublishPending, PublishRejected, QUOTE_FILE, REPO, SHA, SITE, SLUG,
                      digest, get_public, pretty, publish_checked, write_revision)


class InputsChanged(PublishRejected):
    """Restart from current inputs. The previous analysis must not replace new work."""


def contents(gh, base, items):
    quotes = {q["id"]: q for q in gh.file(QUOTE_FILE, base)}

    def read(item):
        record = item["analysis"]
        key = record["quoteId"]
        quote = quotes.get(key)
        evidence = gh.file(f"{EVIDENCE}/{key}.json", base, missing=True)
        target = f"{ANALYSES}/{key}.json"
        previous = gh.file(target, base, missing=True)
        if (not quote or not eligible(quote, evidence) or digest(quote) != record["quoteDigest"]
                or digest(evidence) != item["evidenceDigest"] or digest(previous) != item["baseDigest"]):
            raise InputsChanged("Reviewed inputs or tracked analysis changed: " + key)
        return key, quote, evidence, target, pretty(record)

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(read, items))
    validate_records([row[1] for row in rows], {row[0]: row[2] for row in rows}, [x["analysis"] for x in items])
    return {row[3]: row[4] for row in rows}


def create_revision(gh, base, old_head, branch, items, receipt, path):
    return write_revision(gh, base, old_head, branch, contents(gh, base, items), receipt, path,
                          "Publish independently reviewed quote analysis")


def verify_revision(gh, head, receipt, items):
    commit = gh.api("git/commits/" + head)
    base = receipt["base"]
    if (not commit["message"].endswith("AI-Quote-Bundle: " + receipt["bundle"])
            or commit["parents"][-1]["sha"] != base):
        raise PublishRejected("Unexpected analysis branch revision")
    files = contents(gh, base, items)
    tree = gh.api("git/trees", method="POST", data={
        "base_tree": gh.api("git/commits/" + base)["tree"]["sha"],
        "tree": [{"path": path, "mode": "100644", "type": "blob", "content": data} for path, data in files.items()],
    })
    if tree["sha"] != commit["tree"]["sha"]:
        raise PublishRejected("Remote tree differs from the approved analysis-only changes")


def is_live(gh, merge, items):
    try:
        manifest = json.loads(get_public("editorial-release.json", merge))
        served = manifest.get("commit", "")
        if not SHA.fullmatch(served):
            return None
        if served != merge:
            comparison = gh.api(f"compare/{merge}...{served}", missing=True)
            if not comparison or comparison["status"] != "ahead":
                return None
        if sha256(get_public("analysis/", merge)).hexdigest() != manifest.get("analysisHtml"):
            return None

        def check(item):
            record = item["analysis"]
            key = record["quoteId"]
            row = manifest.get("quotes", {}).get(key, {})
            if (row.get("record") != record["quoteDigest"]
                    or manifest.get("analyses", {}).get(key) != digest(record)):
                if served != merge:
                    latest = gh.file(f"{ANALYSES}/{key}.json", served, missing=True)
                    if latest != record or row.get("record") != record["quoteDigest"]:
                        raise InputsChanged("Published content was superseded by a newer deployment: " + key)
                return False
            return sha256(get_public(f"quotes/{key}/", merge)).hexdigest() == row.get("html")

        with ThreadPoolExecutor(max_workers=3) as pool:
            if all(pool.map(check, items)):
                return served
    except (ValueError, PublishPending):
        return None
    return None


def publication_id(items):
    return digest({"type": "analysis", "items": items, "repository": REPO})


def publish_analysis(items, state, *, wait_seconds=360):
    from .analysis import rubric_version
    ids = [row["analysis"]["quoteId"] for row in items]
    if not ids or len(set(ids)) != len(ids) or not all(SLUG.fullmatch(key) for key in ids):
        raise PublishRejected("Invalid or duplicate analysis identifiers")
    fingerprint = publication_id(items)
    branch = "analysis/records-" + fingerprint[:24]
    path = state / "publications" / fingerprint / "publisher.json"
    version = rubric_version()
    if any(row["analysis"]["rubricVersion"] != version for row in items):
        raise InputsChanged("The active analysis rubric has changed")
    urls = [SITE + "analysis/"] + [SITE + "quotes/" + key + "/" for key in ids]
    return publish_checked(GitHub(REPO), items, fingerprint, branch, path, urls, wait_seconds,
                           create_revision=create_revision, verify_revision=verify_revision, is_live=is_live,
                           workflow="analysis.yml", required_job="Verify analysis records",
                           title=f"발언 분석 {len(ids)}건 반영", body="발언별 근거 문장과 독립 검토 결과를 반영합니다.")
