"""Publication boundary regressions; the fixture never contacts GitHub or Pages."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness import publish as pub


def record():
    q = {
        "id": "fixture-interview", "person": "yann-lecun", "date": "2024-05-01",
        "dateKind": "인터뷰 공개일", "topic": "연구", "ko": "테스트 인용문입니다.",
        "en": "This is the fixture quotation.", "context": "질의응답에서 나온 발언입니다.",
        "source": "Fixture interview", "url": "https://example.org/interview",
        "sharedUrl": "https://news.ycombinator.com/item?id=123456",
        "sharedDate": "2024-05-04", "sharedLabel": "Hacker News · 인터뷰 공유",
        "video": "https://www.youtube.com/watch?v=Fixture1234&t=92s", "seconds": 92,
    }
    when = "2026-12-04T00:00:00Z"
    stages = {role: {"decision": choice, "reason": "fixture verdict",
                     "inputHash": "1" * 64, "outputHash": "2" * 64}
              for role, choice in [("research", "found"), ("verify", "pass"),
                                   ("edit", "draft"), ("review", "pass")]}
    stages["verify"]["checks"] = dict.fromkeys(["wording", "speaker", "date", "sharing", "timestamp"], "pass")
    evidence = {"quoteId": q["id"], "decision": "verified", "reason": "fixture verification",
                "checkedAt": when, "stages": stages, "sources": [
                    {"url": url, "fetchedUrl": url, "checkedAt": when, "sha256": "a" * 64,
                     "status": "ok", "locator": "paragraph 1", "excerpt": text}
                    for url, text in [(q["url"], q["en"]), (q["sharedUrl"], "Original recording shared here")]]}
    return dict(quote=q, evidence=evidence, baseQuote=deepcopy(q))


class PublicationTest(unittest.TestCase):
    def test_pending_previous_pr_revision_is_never_merged(self):
        gh = Mock()
        gh.ref.return_value = "new"
        pr = {"base": {"ref": "main"}, "head": {"sha": "old"}}
        self.assertFalse(pub.pr_head_visible(gh, pr, "new", "branch", "old"))
        pr["head"]["sha"] = "different"
        with self.assertRaises(pub.PublishRejected):
            pub.pr_head_visible(gh, pr, "new", "branch", "old")
        pr["head"]["sha"] = "new"
        self.assertTrue(pub.pr_head_visible(gh, pr, "new", "branch", "old"))

    def test_exact_quote_bound_to_evidence(self):
        entries = pub.bind([record()])
        q = entries[0]["quote"]
        self.assertEqual([q], pub.prepare([q], entries))
        q["ko"] += " unexpectedly modified"
        with self.assertRaisesRegex(pub.PublishRejected, "different quote revision"):
            pub.prepare([entries[0]["baseQuote"]], entries)

    def test_stale_base_rejected(self):
        r = record()
        changed = dict(r["baseQuote"], topic="human correction")
        with self.assertRaisesRegex(pub.PublishRejected, "base record has changed"):
            pub.prepare([changed], pub.bind([r]))

    def test_modified_verdict_or_mirror_blocks_publication(self):
        for field in ("failed_review", "mirror", "missing_excerpt"):
            r = record()
            e = r["evidence"]
            if field == "failed_review":
                e["stages"]["verify"]["checks"]["speaker"] = "unknown"
            elif field == "mirror":
                e["sources"][0]["intermediary"] = True
            else:
                e["sources"][0]["excerpt"] = "Something else"
            with self.subTest(field=field), self.assertRaises(pub.PublishRejected):
                pub.prepare([r["baseQuote"]], pub.bind([r]))

    def test_unverified_new_quote_cannot_be_inserted_as_notice(self):
        r = record()
        r["baseQuote"] = None
        r["quote"].update(status="rechecking", reviewNote="Source offline", reviewUrl=r["quote"]["url"])
        r["evidence"]["decision"] = "rechecking"
        r["evidence"]["sources"][0]["status"] = "unavailable"
        with self.assertRaisesRegex(pub.PublishRejected, "Unverified new candidates"):
            pub.prepare([], pub.bind([r]))

    def test_rechecking_can_record_intermediary_only_access(self):
        r = record()
        r["quote"].update(status="rechecking", reviewNote="Only mirror readable", reviewUrl=r["quote"]["url"])
        r["evidence"]["decision"] = "rechecking"
        r["evidence"]["sources"][0]["intermediary"] = True
        self.assertEqual(pub.prepare([r["baseQuote"]], pub.bind([r])), [r["quote"]])

    def test_stale_pr_cannot_merge(self):
        gh = Mock()
        expected = "1" * 40
        gh.pr.return_value = None
        gh.ref.side_effect = lambda name, **kwargs: None if name.startswith("editorial/") else "0" * 40
        gh.api.side_effect = lambda endpoint, **kwargs: (
            {"number": 1, "html_url": "https://github.com/x/y/pull/1"}
            if endpoint == "pulls" else {"head": {"sha": "2" * 40}, "base": {"ref": "main"}})
        with patch.object(pub, "GitHub", return_value=gh), patch.object(pub, "commit_revision", return_value=expected):
            with self.assertRaisesRegex(pub.PublishRejected, "PR changed"):
                pub.publish([record()], job_key="audit", wait_seconds=0)
        self.assertFalse(any("merge" in str(call) for call in gh.api.call_args_list))

    def test_failed_or_missing_check_never_passes(self):
        gh = Mock()
        gh.run_for.return_value = {"status": "completed", "conclusion": "failure", "html_url": "run"}
        with self.assertRaises(pub.PublishPending):
            pub.workflow_passed(gh, "editorial.yml", "head", "pull_request", "branch", "Verify editorial records")
        gh.run_for.return_value.update(conclusion="success", id=123, run_attempt=2)
        gh.api.return_value = {"jobs": [{"name": "Verify editorial records", "conclusion": "skipped"}]}
        with self.assertRaises(pub.PublishRejected):
            pub.workflow_passed(gh, "editorial.yml", "head", "pull_request", "branch", "Verify editorial records")

    def test_pages_failure_can_resume_after_merge_without_new_pr(self):
        r = record()
        tip, merge, base = "2" * 40, "3" * 40, "1" * 40
        merged_pr = {"number": 9, "html_url": "https://github.com/test/pull/9",
                     "head": {"sha": tip}, "base": {"ref": "main"}, "state": "closed",
                     "merged_at": "2026-12-04", "merge_commit_sha": merge}
        gh = Mock()
        gh.pr.return_value = merged_pr
        gh.ref.return_value = None  # Branch may have been removed after merge.
        gh.api.side_effect = lambda endpoint, **kwargs: (
            {"parents": [{"sha": base}]} if endpoint.startswith("git/commits/") else merged_pr)
        with tempfile.TemporaryDirectory() as state, patch.object(pub, "GitHub", return_value=gh), \
                patch.object(pub, "verify_remote_revision"), patch.object(pub, "workflow_passed", return_value=True), \
                patch.object(pub, "live_revision", side_effect=[None, merge]):
            with self.assertRaises(pub.PublishPending):
                pub.publish([r], job_key="audit", state_dir=state, wait_seconds=0)
            receipt = json.loads((Path(state) / "publisher.json").read_text())
            self.assertEqual(receipt["state"], "awaiting-pages")
            final = pub.publish([r], job_key="audit", state_dir=state, wait_seconds=0)
            self.assertEqual(final["pr"], 9)
            self.assertEqual(final["servedCommit"], merge)
            self.assertEqual(final["state"], "published")
        self.assertFalse(any(call.kwargs.get("method") in {"PUT", "POST"} for call in gh.api.call_args_list))

    def test_deployed_page_must_match_manifest_and_data(self):
        r = record()
        merge = "3" * 40
        manifest = {"commit": merge, "quotes": {r["quote"]["id"]: {
            "html": sha256(b"expected page").hexdigest(), "record": pub.digest(r["quote"]),
            "png": sha256(b"expected card").hexdigest(), "preview": sha256(b"preview").hexdigest()}}}
        for web, card, preview, expected in [(b"expected page", b"expected card", b"preview", merge),
                                             (b"other page", b"expected card", b"preview", None),
                                             (b"expected page", b"stale card", b"preview", None),
                                             (b"expected page", b"expected card", b"other preview", None)]:
            with patch.object(pub, "get_public", side_effect=[json.dumps(manifest).encode(), web, card, preview]):
                self.assertEqual(pub.live_revision(Mock(), merge, [r]), expected)
        manifest["quotes"][r["quote"]["id"]]["record"] = "different"
        with patch.object(pub, "get_public", return_value=json.dumps(manifest).encode()) as fetch:
            self.assertIsNone(pub.live_revision(Mock(), merge, [r]))
            self.assertEqual(fetch.call_count, 1)

    def test_ci_rejects_unexpected_files_and_symlinks(self):
        script = pub.ROOT / "scripts/check-editorial.mjs"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
            git("init", "-q")
            git("config", "user.name", "fixture")
            git("config", "user.email", "fixture@example.invalid")
            git("commit", "--allow-empty", "-qm", "base")
            base = git("rev-parse", "HEAD")
            item = root / "editorial/evidence/test.json"
            item.parent.mkdir(parents=True)
            item.symlink_to("../../src/data/quotes.json")
            git("add", ".")
            git("commit", "-qm", "symlink")
            result = subprocess.run(["node", str(script), "--paths", base, git("rev-parse", "HEAD")],
                                    cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("regular file", result.stderr)
            (root / "workflow.sh").write_text("echo changed")
            git("add", ".")
            git("commit", "-qm", "unexpected")
            result = subprocess.run(["node", str(script), "--paths", base, git("rev-parse", "HEAD")],
                                    cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("modify only", result.stderr)


if __name__ == "__main__":
    unittest.main()
