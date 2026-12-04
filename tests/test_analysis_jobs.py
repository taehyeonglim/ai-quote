import hashlib
import json
import plistlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness import cli
from harness import analysis_jobs as jobs
from harness import analysis_publish as publisher
from harness import publish as pub


class JobsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.q = {"id": "speaker-interview", "status": "published", "en": "One observation"}
        self.ev = {"quoteId": self.q["id"], "decision": "verified", "quoteDigest": pub.digest(self.q)}
        self.record = {"quoteId": self.q["id"], "quoteDigest": pub.digest(self.q), "rubricVersion": "v1"}
        pub.save(self.root / "src/data/quotes.json", [self.q])
        pub.save(self.root / jobs.EVIDENCE / "speaker-interview.json", self.ev)
        self.snapshot = jobs.Snapshot(self.root)
        self.approved = {"status": "approved", "reason": "Confirmed", "analysis": self.record}
        self.agent = Mock(return_value=self.approved)
        patcher = patch.object(jobs, "validate_records")
        self.validate = patcher.start()
        self.addCleanup(patcher.stop)

    def prepare(self, *, live=None, retry=False):
        return jobs._prepare(self.q, self.snapshot, self.state, "v1", live, retry, self.agent)

    def test_only_published_verified_inputs_and_live_release_are_eligible(self):
        self.assertFalse(jobs.eligible(self.q, dict(self.ev, quoteDigest="old")))
        self.assertFalse(jobs.eligible(dict(self.q, status="rechecking"), self.ev))
        for page in ({}, {"record": pub.digest(self.q), "png": None}):
            self.assertEqual(self.prepare(live={"quotes": {self.q["id"]: page}})["state"], "awaiting-pages")
        self.agent.assert_not_called()
        live = {"quotes": {self.q["id"]: {"record": pub.digest(self.q), "png": "a" * 64}}}
        self.assertEqual(self.prepare(live=live)["state"], "approved")

    def test_current_records_skip_roles_cached_approvals_reused(self):
        result = self.prepare()
        self.assertEqual(self.prepare(), result)
        self.agent.assert_called_once()
        item = result["item"]
        self.assertEqual(item["baseDigest"], pub.digest(None))
        self.assertEqual(item["evidenceDigest"], pub.digest(self.ev))
        pub.save(self.root / jobs.ANALYSES / "speaker-interview.json", self.record)
        self.assertEqual(self.prepare(), {"state": "current"})
        self.agent.assert_called_once()

    def test_review_hold_waits_and_explicit_retry_reopens_a_fresh_attempt(self):
        self.agent.side_effect = [{"status": "held", "reason": "missing context"}, self.approved]
        self.assertEqual(self.prepare()["state"], "held")
        self.assertEqual(self.prepare()["state"], "held")
        self.assertEqual(self.prepare(retry=True)["state"], "approved")
        attempts = [call.args[1].name for call in self.agent.call_args_list]
        self.assertEqual(attempts, ["attempt-1", "attempt-2"])

    def test_transport_error_reuses_same_checkpoints(self):
        self.agent.side_effect = [RuntimeError("timeout"), self.approved]
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.assertEqual(self.prepare()["state"], "approved")
        self.assertEqual(self.agent.call_args_list[0].args[1], self.agent.call_args_list[1].args[1])

    def test_publication_pending_survives_failure_and_stale_inputs_are_archived(self):
        items = [self.prepare()["item"]]
        pending = self.state / "pending.json"
        pub.save(pending, items)
        with patch.object(publisher, "publish_analysis", side_effect=pub.PublishPending("CI pending")):
            with self.assertRaises(pub.PublishPending):
                jobs.deliver(items, self.state, pending)
        self.assertTrue(pending.is_file())
        with patch.object(publisher, "publish_analysis", side_effect=publisher.InputsChanged("new version")):
            jobs.deliver(items, self.state, pending)
        self.assertFalse(pending.exists())
        self.assertEqual(jobs.read_json(self.state / "superseded" / (pub.digest(items) + ".json"))["items"], items)

    def test_revision_accepts_only_reviewed_base_evidence_and_records(self):
        item = self.prepare()["item"]
        gh = Mock()
        records = {pub.QUOTE_FILE: [self.q], f"{jobs.EVIDENCE}/speaker-interview.json": self.ev}
        gh.file.side_effect = lambda name, sha, **kwargs: records.get(name)
        with patch.object(publisher, "validate_records") as check:
            files = publisher.contents(gh, "base", [item])
            self.assertEqual(set(files), {f"{jobs.ANALYSES}/speaker-interview.json"})
            check.assert_called_once_with([self.q], {self.q["id"]: self.ev}, [self.record])
            records[f"{jobs.ANALYSES}/speaker-interview.json"] = {"manually": "edited"}
            with self.assertRaises(publisher.InputsChanged):
                publisher.contents(gh, "base", [item])
            del records[f"{jobs.ANALYSES}/speaker-interview.json"]
            records[f"{jobs.EVIDENCE}/speaker-interview.json"] = dict(self.ev, decision="withdrawn")
            with self.assertRaises(publisher.InputsChanged):
                publisher.contents(gh, "base", [item])

    def test_analysis_service_is_hourly_and_does_not_trigger_editorial_review(self):
        runtime = self.state / "runtime"
        (runtime / "harness").mkdir(parents=True)
        (runtime / "harness/analysis_jobs.py").touch()
        with patch.object(Path, "home", return_value=self.root), patch.object(cli, "checkout", return_value=runtime), \
             patch.object(cli, "command", return_value="") as command:
            cli.service(self.state, True, analysis_only=True)
            plist = self.root / "Library/LaunchAgents" / (cli.LABEL + ".analysis.plist")
            service = plistlib.loads(plist.read_bytes())
            self.assertEqual(service["ProgramArguments"][-1], "analyze")
            self.assertFalse(service["RunAtLoad"])
            self.assertEqual(service["StartInterval"], 3600)
            self.assertFalse(plist.with_name(cli.LABEL + ".plist").exists())
            self.assertEqual(command.call_args.args[0][-1], str(plist))

    def test_local_generation_does_not_publish_or_consume_editorial_quota(self):
        with patch("harness.analysis.analyze_quote", self.agent), patch("harness.analysis.rubric_version", return_value="v1"), \
             patch.object(publisher, "publish_analysis", side_effect=AssertionError("unexpected remote mutation")):
            statuses, _ = jobs.generate(self.snapshot, self.state, workers=2, local=True)
        self.assertEqual(statuses[self.q["id"]]["state"], "approved")
        self.assertEqual(jobs.read_json(self.root / jobs.ANALYSES / "speaker-interview.json"), self.record)
        self.assertFalse(list(self.root.rglob("queue.db")))

    def test_deployment_requires_live_analysis_and_detail_html_bytes(self):
        item = self.prepare()["item"]
        sha = "a" * 40
        pages = {"analysis/": b"analysis", "quotes/speaker-interview/": b"detail"}
        digest = lambda data: hashlib.sha256(data).hexdigest()
        manifest = {"commit": sha, "analyses": {self.q["id"]: pub.digest(self.record)},
                    "analysisHtml": digest(pages["analysis/"]),
                    "quotes": {self.q["id"]: {"record": pub.digest(self.q), "html": digest(pages["quotes/speaker-interview/"])}}}
        pages["editorial-release.json"] = json.dumps(manifest).encode()
        with patch.object(publisher, "get_public", side_effect=lambda path, merge: pages[path]):
            self.assertEqual(publisher.is_live(Mock(), sha, [item]), sha)
            pages["quotes/speaker-interview/"] = b"stale detail"
            self.assertIsNone(publisher.is_live(Mock(), sha, [item]))
            pages["analysis/"] = b"stale dashboard"
            self.assertIsNone(publisher.is_live(Mock(), sha, [item]))
