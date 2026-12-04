"""Publish reviewed placements and their edition as a single Git tree."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess

from .analysis_jobs import EDITION, InputsChanged, Snapshot, expected_files
from .publish import (GitHub, PublishPending, PublishRejected, REPO, SHA, SITE,
                      digest, get_public, pretty, publish_checked, write_revision)


def publication_id(batch):
    return digest({"type": "corpus-edition", "batch": batch, "repository": REPO})


def is_live(gh, merge, batch):
    try:
        manifest = json.loads(get_public("editorial-release.json", merge))
        served = manifest.get("commit", "")
        if not SHA.fullmatch(served):
            return None
        if served != merge:
            comparison = gh.api(f"compare/{merge}...{served}", missing=True)
            if not comparison or comparison["status"] != "ahead":
                return None
        edition = batch["edition"]
        if manifest.get("analysisEditionDigest") != edition["editionDigest"] or manifest.get("analysisEdition") != edition["id"]:
            if served != merge and gh.file(EDITION, served, missing=True) != edition:
                raise InputsChanged("A newer public edition superseded the approved batch")
            return None
        if get_public("analysis/", merge, digest_only=True) != manifest.get("analysisHtml"):
            return None

        def check(item):
            record = item["placement"]
            key = record["quoteId"]
            row = manifest.get("quotes", {}).get(key, {})
            if (row.get("record") != record["quoteDigest"]
                    or manifest.get("analyses", {}).get(key) != digest(record)):
                if served != merge:
                    latest = gh.file(f"editorial/placements/{key}.json", served, missing=True)
                    if latest != record or row.get("record") != record["quoteDigest"]:
                        raise InputsChanged("A newer deployment superseded placement: " + key)
                return False
            return get_public(f"quotes/{key}/", merge, digest_only=True) == row.get("html")

        with ThreadPoolExecutor(max_workers=3) as pool:
            if all(pool.map(check, batch["items"])):
                return served
    except (ValueError, PublishPending):
        return None
    return None


def publish_analysis(batch, state, *, wait_seconds=360):
    from .cli import checkout
    from .induction import algorithm_digest
    from .placement import record_method
    if (batch["newEdition"] and batch["edition"]["method"]["algorithmDigest"] != algorithm_digest()
            or any(row["placement"]["methodVersion"] != record_method(row["placement"]) for row in batch["items"])):
        raise InputsChanged("The installed analysis methods changed during review")
    fingerprint = publication_id(batch)
    branch = "analysis/records-" + fingerprint[:24]
    path = state / "publications" / fingerprint / "publisher.json"
    archive = checkout(state, refresh=True)
    known = {}

    def files(base):
        if base not in known:
            if not SHA.fullmatch(base):
                raise PublishRejected("Invalid analysis base revision")
            found = subprocess.run(["git", "-C", str(archive), "cat-file", "-e", base + "^{commit}"], capture_output=True)
            if found.returncode:
                checkout(state, refresh=True)
            known[base] = {key: pretty(value) for key, value in expected_files(Snapshot(archive, base), batch).items()}
        return known[base]

    def create(gh, base, old_head, branch, _, receipt, path):
        return write_revision(gh, base, old_head, branch, files(base), receipt, path,
                              "Publish independently reviewed corpus analysis")

    def verify(gh, head, receipt, _):
        commit = gh.api("git/commits/" + head)
        base = receipt["base"]
        if (not commit["message"].endswith("AI-Quote-Bundle: " + receipt["bundle"])
                or commit["parents"][-1]["sha"] != base):
            raise PublishRejected("Unexpected analysis branch revision")
        tree = gh.api("git/trees", method="POST", data={
            "base_tree": gh.api("git/commits/" + base)["tree"]["sha"],
            "tree": [{"path": key, "mode": "100644", "type": "blob", "content": data} for key, data in files(base).items()],
        })
        if tree["sha"] != commit["tree"]["sha"]:
            raise PublishRejected("Remote tree differs from the reviewed edition or placements")

    ids = [row["placement"]["quoteId"] for row in batch["items"]]
    edition = batch["edition"]
    urls = [SITE + "analysis/"] + [SITE + "quotes/" + key + "/" for key in ids]
    action = "분석 기준판 갱신" if batch["newEdition"] else "발언 배치 갱신"
    return publish_checked(GitHub(REPO), batch, fingerprint, branch, path, urls, wait_seconds,
                           create_revision=create, verify_revision=verify, is_live=is_live,
                           workflow="analysis.yml", required_job="Verify analysis records",
                           title=f"{action} · {len(ids)}건", body=f"분석 기준판 `{edition['id']}`\n\n" +
                           (edition["method"]["changeSummary"] if batch["newEdition"] else "기존 판의 독립 감수 결과를 반영합니다."))
