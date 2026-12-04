import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from harness.cli import lock, process, publication_record, refresh_access, report
from harness.queue import Queue, digest
from harness.social_queue import confirm_for_published, discover_daily, discovery_report
from scripts.collect import candidate_url, social_post_key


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

    def test_quota_upgrade_retains_six_starts_and_allows_44_more(self):
        day = "2026-12-04"
        for n in range(1, 7):
            self.assertTrue(self.queue.reserve(n, limit=6, day=day))
        self.assertFalse(self.queue.reserve(7, limit=6, day=day))
        self.queue.close()
        upgraded = Queue(self.state / "queue.db")
        self.addCleanup(upgraded.close)
        for n in range(7, 51):
            self.assertTrue(upgraded.reserve(n, day=day))
        self.assertFalse(upgraded.reserve(51, day=day))
        self.assertTrue(upgraded.reserve(1, day=day))
        self.assertEqual(upgraded.db.execute("SELECT COUNT(*) FROM starts").fetchone()[0], 50)
        self.assertTrue(upgraded.reserve(51, day="2026-12-05"))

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


class SocialQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.queue = Queue(self.state / "queue.db")
        self.addCleanup(self.queue.close)

    def lead(self, identifier):
        url = "https://x.com/editor/status/" + str(identifier)
        return {"title": "AI 인터뷰", "speakers": ["얀 르쿤"], "url": url,
                "sources": [url], "profileUrl": "https://x.com/editor", "authorConfirmed": True}

    def candidates(self, general, social):
        rows = []
        for n in range(1, general + social + 1):
            url = f"https://example.org/story/{n}" if n <= general else f"https://threads.net/@alice/post/a{n}"
            issue = {"number": n, "title": "관련 자료", "body": "### 게시물 URL\n\n" + url}
            rows.append(self.queue.put("issue-" + str(n), {"kind": "candidate", "issue": issue}))
        return rows

    def reserve_ranked(self, rows, day):
        selected = []
        for _, row in self.queue.prioritize(rows, [], day=day):
            n = json.loads(row["payload"])["issue"]["number"]
            if self.queue.reserve(n, day=day):
                selected.append(n)
        return selected

    def test_34_social_and_16_general(self):
        selected = self.reserve_ranked(self.candidates(general=20, social=55), "2099-01-01")
        self.assertEqual(selected, list(range(21, 55)) + list(range(1, 17)))

    def test_unused_general_slots_fill_with_social(self):
        selected = self.reserve_ranked(self.candidates(general=3, social=55), "2099-01-01")
        self.assertEqual(selected, list(range(4, 38)) + [1, 2, 3] + list(range(38, 51)))

    def test_unused_social_slots_fill_with_general(self):
        selected = self.reserve_ranked(self.candidates(general=55, social=3), "2099-01-01")
        self.assertEqual(selected, [56, 57, 58] + list(range(1, 48)))

    def test_specific_post_required_for_priority(self):
        self.assertIsNone(social_post_key(candidate_url("### 게시물 URL\n\nhttps://x.com/editor/")))
        self.assertIsNone(social_post_key(candidate_url("### 게시물 URL\n\nhttps://example.org/news\nhttps://x.com/a/status/12345")))
        self.assertEqual(social_post_key("https://threads.net/@alice/post/Ab12?source=x"),
                         social_post_key("https://www.threads.com/t/Ab12/"))

    def test_resume_delivery_without_rerunning_discovery(self):
        lead = self.lead(123456)
        packet = {"leads": [lead], "stats": {"allFailed": False}, "searchedAt": "today", "failures": []}
        issue = {"number": 88, "title": "tested", "state": "open", "body": "x"}
        with (patch("harness.discovery.discover", return_value=packet) as search,
              patch("harness.social_queue.known_issues", return_value={}),
              patch("harness.social_queue.upsert_candidate", side_effect=[OSError("GitHub timeout"), ("existing", issue)])):
            with self.assertRaisesRegex(OSError, "timeout"):
                discover_daily(self.queue, self.state, day="2099-01-01")
            self.assertEqual(discovery_report(self.queue)["state"], "delivering")
            report, _ = discover_daily(self.queue, self.state, day="2099-01-01")
            self.assertEqual((report["state"], report["leads"][0]["issue"]), ("complete", 88))
            discover_daily(self.queue, self.state, day="2099-01-01")
            self.assertEqual(search.call_count, 1)
        registry = self.state / "discovery/registry.json"
        self.assertTrue(registry.exists())

    def test_failed_search_retries_empty_success_waits_next_day(self):
        outage = {"leads": [], "stats": {"allFailed": True}, "failures": ["login wall"]}
        empty = {"leads": [], "stats": {"allFailed": False}, "failures": []}
        with patch("harness.discovery.discover", side_effect=[outage, empty]) as search:
            for expected in ["retry", "complete", "complete"]:
                result, _ = discover_daily(self.queue, self.state, day="2099-01-03")
                self.assertEqual(result["state"], expected)
            self.assertEqual(search.call_count, 2)

    def test_preview_has_no_issue_write_or_registry_acknowledgement(self):
        lead = self.lead(789012)
        packet = {"leads": [lead], "stats": {"allFailed": False}, "failures": []}
        with (patch("harness.discovery.discover", return_value=packet),
              patch("harness.social_queue.known_issues", return_value={}),
              patch("scripts.collect.gh") as gh):
            _, synthetic = discover_daily(self.queue, self.state, dry=True)
            gh.assert_not_called()
            self.assertTrue(synthetic[0]["number"] > 1_000_000_000)
        self.assertFalse((self.state / "discovery/registry.json").exists())

    def test_promotion_needs_two_distinct_verified_live_author_posts(self):
        person = "https://x.com/editor"
        published = {"state": "published", "urls": ["https://example.org/live"]}
        for n, identifier, verified in [(1,123456,True), (2,123457,False), (3,123458,True), (4,123459,True)]:
            lead = self.lead(identifier)
            if n == 4:
                lead["authorConfirmed"] = False
            self.queue.db.execute("INSERT INTO social_leads(post, issue, lead, day) VALUES (?,?,?,?)",
                                  ("x:"+str(identifier), n, json.dumps(lead), "2099-01-02"))
            self.queue.db.commit()
            job = {"kind": "candidate", "issue": {"number": n}}
            result = {"status": "verified" if verified else "hold", "quote": {"sharedUrl": lead["url"]},
                      "evidence": {"sources": [{"url": lead["url"], "status":"ok"}],
                                   "stages": {"review":{"decision":"pass"},"verify":{"decision":"pass"}}}}
            confirmed = confirm_for_published(self.queue, job, result, published)
            if verified and lead["authorConfirmed"]:
                self.assertEqual(confirmed[0]["promoted"], n == 3)
                self.assertEqual(confirm_for_published(self.queue, job, result, published), [])
            else:
                self.assertEqual(confirmed, [])
        registry = json.loads((self.state / "discovery/registry.json").read_text())
        self.assertEqual(len(registry["profiles"][person]), 2)

    def test_failed_started_jobs_dont_consume_new_or_shift_social_reserved_seats(self):
        day = "2099-01-05"
        rows = self.candidates(general=20, social=45)
        # One ordinary and two social reservations survive a failed earlier run.
        for n in (1, 21, 22):
            self.assertTrue(self.queue.reserve(n, day=day))
            self.queue.update("issue-" + str(n), "error", error="temporary outage")
        selected = self.reserve_ranked(rows, day)
        self.assertEqual(selected, [1, 21, 22] + list(range(23, 55)) + list(range(2, 17)))
        # Changes to an issue after a review started cannot reclassify the consumed seat.
        revised = {"number":21,"title":"update","body":"### 게시물 URL\n\nhttps://example.org/changed"}
        self.queue.put("issue-21", {"kind":"candidate","issue":revised})
        categories = self.queue.db.execute("SELECT social,COUNT(*) FROM starts GROUP BY social ORDER BY social").fetchall()
        self.assertEqual([tuple(r) for r in categories], [(0,16),(1,34)])

    def test_tick_preview_never_writes_live_health_registry_or_quota(self):
        from harness.cli import main
        import os
        from contextlib import redirect_stdout
        from io import StringIO
        lead = self.lead(843829)
        packet = {"leads":[lead],"stats":{"allFailed":False},"failures":[]}
        for n in range(1, 51):
            self.queue.reserve(n)
        registry = self.state / "discovery/registry.json"
        registry.parent.mkdir()
        registry.write_text('{"profiles":{},"seen":{}}')
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)
        with (patch("harness.discovery.discover", return_value=packet) as search,
              patch("harness.social_queue.known_issues", return_value={}),
              patch("harness.cli.checkout", return_value=self.state),
              patch("harness.cli.content", return_value=[]),
              patch("harness.cli.issues", return_value=[]),
              patch("harness.cli.diagnose") as doctor,
              patch("scripts.collect.gh") as gh,
              redirect_stdout(StringIO())):
            main(["--state-dir", str(self.state), "tick", "--dry-run"])
        self.assertTrue(search.call_args.kwargs["dry_run"])
        doctor.assert_not_called()
        gh.assert_not_called()
        self.assertEqual(discovery_report(self.queue)["state"], "not-run")
        self.assertEqual(self.queue.all(), [])
        self.assertEqual(registry.read_text(), '{"profiles":{},"seen":{}}')
        self.assertFalse((self.state / "launch-health.json").exists())
