"""Deterministic publication boundaries for additional social posts."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness import publish
from harness.shares import attach_prior, new_share, page_has_shares, post_id
from tests.test_publish import record


class AdditionalShareTests(unittest.TestCase):
    def setUp(self):
        self.canonical, = publish.bind([record()])
        old = self.canonical["quote"]
        self.proposal = record()
        new = self.proposal["quote"]
        new.update(id="second-slug", sharedLabel="X · 인터뷰 공유",
                   sharedUrl="https://x.com/creator/status/456", sharedDate="2024-07-01")
        evidence = self.proposal["evidence"]
        evidence["quoteId"] = new["id"]
        evidence["sources"][-1].update(url=new["sharedUrl"], fetchedUrl=new["sharedUrl"])
        self.proposal["duplicateOf"] = old

    def test_verified_additional_share_survives_a_new_canonical_audit(self):
        attached = new_share(self.proposal, self.canonical["evidence"])
        self.assertEqual(self.canonical["quote"], attached["quote"])
        prior, = publish.bind([attached])
        self.assertEqual([prior["quote"]], publish.prepare([prior["quote"]], [prior]))
        audited = attach_prior(record(), prior["evidence"])
        retained, = audited["evidence"]["additionalShares"]
        self.assertEqual("https://x.com/creator/status/456", retained["quote"]["sharedUrl"])
        self.assertEqual("2024-07-01", retained["quote"]["sharedDate"])
        self.assertEqual("pass", retained["evidence"]["stages"]["verify"]["decision"])
        self.assertEqual(self.canonical["quote"]["id"], audited["quote"]["id"])
        publish.prepare([self.canonical["quote"]], publish.bind([audited]))

    def test_duplicate_receipt_is_not_added_again_under_an_equivalent_post_id(self):
        attached = new_share(self.proposal, self.canonical["evidence"])
        self.proposal["quote"]["sharedUrl"] = "https://twitter.com/i/status/456?s=20"
        self.assertIsNone(new_share(self.proposal, attached["evidence"]))
        for aliases in [
            ("https://www.threads.net/@p/post/ABC", "https://www.threads.com/t/ABC/"),
            ("https://redd.it/abc", "https://www.reddit.com/r/ai/comments/abc/title/"),
            ("https://news.ycombinator.com/item?id=13", "https://news.ycombinator.com/item?id=13&utm_source=x"),
        ]:
            self.assertEqual(*[post_id(link) for link in aliases])

    def test_existing_words_from_other_event_cannot_be_attached(self):
        self.proposal["quote"]["url"] = "https://example.org/other-interview"
        with self.assertRaises(publish.PublishRejected):
            new_share(self.proposal, self.canonical["evidence"])

    def test_tampered_alternative_wording_date_and_verifier_stage_are_rejected(self):
        attached = new_share(self.proposal, self.canonical["evidence"])
        for field in ("en", "date", "decision"):
            item = deepcopy(attached)
            extra, = item["evidence"]["additionalShares"]
            if field == "decision":
                extra["evidence"]["stages"]["verify"]["decision"] = "hold"
            else:
                extra["quote"][field] = "2021-03-01" if field == "date" else "A different observation."
                extra["evidence"]["quoteDigest"] = publish.digest(extra["quote"])
            with self.subTest(field=field), self.assertRaises(publish.PublishRejected):
                publish.prepare([item["quote"]], publish.bind([item]))

    def test_queue_routes_new_social_source_to_canonical_publication(self):
        from harness.cli import process
        from harness.queue import Queue

        issue = {"number": 77, "title": "새 게시물", "body": "원본 인터뷰 공유"}
        submitted = self.proposal
        result = {"status": "verified", "reason": "근거 대조 완료", "quote": submitted["quote"],
                  "evidence": submitted["evidence"]}
        captured = {}

        def capture(records, **_):
            captured.update(records[0])
            return {"state": "dry-run", "urls": ["https://example.org/quote/"]}

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            queue = Queue(directory / "queue.db")
            self.addCleanup(queue.close)
            row = queue.put("issue-77", {"kind": "candidate", "issue": issue})
            queue.update(row["key"], "ready", result=result)
            with patch("harness.cli.sidecar", return_value=self.canonical["evidence"]), patch("harness.publish.publish", side_effect=capture):
                process(queue, directory, [queue.get(row["key"])], [self.canonical["quote"]], True, 1)
            self.assertEqual(self.canonical["quote"], captured["quote"])
            self.assertEqual(1, len(captured["evidence"]["additionalShares"]))
            receipt = json.loads(queue.get("issue-77")["receipt"])
            self.assertEqual(submitted["quote"]["sharedUrl"], receipt["share"])
            self.assertEqual("published", queue.get("issue-77")["state"])

    def test_live_confirmation_reads_the_actual_share_link(self):
        new = self.proposal["quote"]["sharedUrl"]
        html = f'<footer><a href="{new}">x</a></footer><div class="shareinfo"></div>'
        self.assertFalse(page_has_shares(html, [new]))
        html = f'<div class="shareinfo"><a href="https://twitter.com/i/status/456">x</a></div>'
        self.assertTrue(page_has_shares(html, [new]))

    def test_stale_sidecar_prevents_dropping_earlier_share_during_rebase(self):
        original = self.canonical["evidence"]
        audited = attach_prior(record(), original)
        latest = new_share(self.proposal, original)["evidence"]
        gh = Mock()
        gh.file.side_effect = [[audited["quote"]], latest]
        with self.assertRaisesRegex(publish.PublishRejected, "evidence changed"):
            publish.commit_revision(gh, "new-base", None, "branch", publish.bind([audited]), {}, None)
        gh.api.assert_not_called()
