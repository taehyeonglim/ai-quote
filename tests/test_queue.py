import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from harness.cli import lock, process, publication_record, refresh_access, report
from harness.queue import Queue, digest


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.queue = Queue(self.state / "queue.db")
        self.addCleanup(self.queue.close)

    def issue(self, n, text):
        job = {"kind": "candidate", "issue": {"number": n, "title": "후보", "body": text}}
        return self.queue.put("issue-" + str(n), job)

    def test_quota_once_per_issue_and_seoul_day(self):
        for n in range(1, 7):
            self.assertTrue(self.queue.reserve(n, day="2026-12-04"))
        self.assertFalse(self.queue.reserve(7, day="2026-12-04"))
        self.assertTrue(self.queue.reserve(1, day="2026-12-04"))
        self.assertTrue(self.queue.reserve(7, day="2026-12-05"))

    def test_distinct_people_before_second_candidate(self):
        rows = [self.issue(number, person) for number, person in [(1, "가"), (2, "가"), (3, "나")]]
        self.queue.configure("last-person", "가")
        rotated = self.queue.rotate(rows, [{"name": "가"}, {"name": "나"}])
        self.assertEqual([r["key"] for _, r in rotated], ["issue-3", "issue-1", "issue-2"])

    def test_duplicate_inputs_reuse_results_and_edits_invalidate(self):
        item = self.issue(1, "original")
        self.queue.update(item["key"], "held", result={"status": "hold", "reason": "missing"})
        self.assertEqual(self.issue(1, "original")["state"], "held")
        changed = self.issue(1, "new URL")
        self.assertIsNone(changed["result"])
        self.assertEqual(changed["state"], "queued")

    def test_in_flight_job_cannot_be_replaced(self):
        orig = self.issue(3, "original URL")
        self.queue.update(orig["key"], "publishing")
        later = self.issue(3, "different URL")
        self.assertEqual(later["fingerprint"], orig["fingerprint"])

    def test_temporary_failure_resumes_only_unfinished_jobs(self):
        first, second = self.issue(1, "x"), self.issue(2, "y")
        hold = dict(status="hold", reason="추가 근거 필요", quote=None, evidence={"stages": {}})
        def evaluate(row, state, catalog):
            if row["key"] == first["key"]:
                return hold
            raise RuntimeError("offline")
        with patch("harness.cli.evaluate_one", side_effect=evaluate):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                process(self.queue, self.state, [first, second], [], True, 1)
        self.assertEqual(self.queue.get(first["key"])["state"], "held")
        with patch("harness.cli.evaluate_one", return_value=hold) as runner:
            process(self.queue, self.state, self.queue.all(), [], True, 1)
            self.assertEqual(runner.call_count, 1)
        self.assertEqual(self.queue.get(second["key"])["attempts"], 2)

    def test_duplicate_attaches_share_without_changing_canonical(self):
        row = self.issue(8, "duplicate share")
        old = {"id": "original", "person": "p", "en": "Open source.", "ko": "공개 소스.",
               "sharedUrl": "https://example.com/old"}
        new = {**old, "id": "fresh-slug", "sharedUrl": "https://example.org/new", "ko": "오픈소스."}
        result = {"status": "verified", "reason": "확인", "quote": new,
                  "evidence": {"sources": [], "checkedAt": "2026-11-01", "stages": {"test": {}}}}
        self.queue.update(row["key"], "ready", result=result)
        record = publication_record(self.queue.get(row["key"]), [old])
        self.assertEqual(record["duplicateOf"], old)
        self.assertEqual(record["quote"]["sharedUrl"], new["sharedUrl"])

    def test_rechecking_retries_from_current_published_base(self):
        q = {"id": "open", "en": "Evidence."}
        job = {"kind": "audit", "quote": q}
        self.queue.put("audit-open", job)
        updated = dict(q, status="rechecking", reviewNote="접근 제한")
        receipt = {"state": "published", "publishedQuoteHash": digest(updated)}
        self.queue.update("audit-open", "published", receipt=receipt)
        self.assertEqual(self.queue.put("audit-open", {"kind": "audit", "quote": updated})["state"], "published")
        self.queue.db.execute("UPDATE jobs SET updated='2020-01-01T00:00:00+00:00'")
        self.queue.db.commit()
        refresh_access(self.queue, [updated], self.state)
        row = self.queue.get("audit-open")
        self.assertEqual(json.loads(row["payload"])["quote"], updated)
        self.assertEqual(row["state"], "queued")

    def test_status_retains_reason_and_receipt(self):
        row = self.issue(1, "x")
        self.queue.update(row["key"], "held", result={"status": "hold", "reason": "근거 부족"},
                          receipt={"reviewIssue": 2})
        result, = report(self.queue)
        self.assertEqual((result["reason"], result["receipt"]["reviewIssue"]), ("근거 부족", 2))

    def test_bad_audit_receipt_only_holds_that_quote(self):
        from harness.publish import PublishRejected
        rows = []
        for name in ("valid", "invalid"):
            q = {"id": name, "person": "p", "en": name, "url": "https://example.com"}
            row = self.queue.put("audit-" + name, {"kind": "audit", "quote": q})
            self.queue.update(row["key"], "ready", result={
                "status": "verified", "reason": "verified", "quote": q,
                "evidence": {"checkedAt": "2026-01-01", "sources": [], "stages": {"verify": {}}}})
            rows.append(self.queue.get(row["key"]))

        def validate(record, _catalog):
            if record["quote"]["id"] == "invalid":
                raise PublishRejected("Missing actual primary evidence")

        with patch("harness.cli.preflight", side_effect=validate):
            with patch("harness.cli.start_batch") as publish:
                process(self.queue, self.state, rows, [], True, 1)
                actual = publish.call_args.args[2]
                self.assertEqual([record["quote"]["id"] for _, record in actual], ["valid"])
        bad = self.queue.get("audit-invalid")
        self.assertEqual(bad["state"], "held")
        self.assertEqual(json.loads(bad["result"])["proposedStatus"], "verified")

    def test_pending_publish_keeps_receipt_and_input_for_retry(self):
        from harness.cli import start_batch, publish_batch
        from harness.publish import PublishPending
        row = self.issue(9, "test")
        self.queue.update(row["key"], "ready", result={"status": "verified", "reason": "verified"})
        record = {"quote": {"id": "sample"}, "evidence": {}, "baseQuote": None}
        with patch("harness.publish.publish", side_effect=PublishPending("timeout")):
            with self.assertRaises(PublishPending):
                start_batch(self.queue, self.state, [(row, record)], True)
        manifest = json.loads(self.queue.setting("publication"))
        self.assertEqual(self.queue.get(row["key"])["state"], "publishing")
        self.assertEqual(manifest["records"], [record])
        receipt = {"state": "dry-run", "urls": ["https://example.org/sample/"], "pr": 45}
        with patch("harness.publish.publish", return_value=receipt) as submit:
            publish_batch(self.queue, self.state, manifest, True)
            self.assertEqual(submit.call_args.kwargs["job_key"], manifest["id"])
        self.assertEqual(self.queue.get(row["key"])["state"], "published")

    def test_parallel_command_cannot_claim_same_state(self):
        with lock(self.state):
            with self.assertRaisesRegex(RuntimeError, "active"):
                with lock(self.state):
                    self.fail("acquired duplicate lock")
