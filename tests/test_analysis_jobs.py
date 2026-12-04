from hashlib import sha256
import json
from io import BytesIO
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness import analysis_jobs as jobs, analysis_publish as publisher, cli, induction, placement
from harness import publish as pub


def edition(name, snapshot):
    return {"id": name, "editionDigest": pub.digest(name), "snapshot": snapshot, "method": {"changeSummary": "새 개정판"}}


class JobsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "spool"
        self.quotes = [{"id": f"quote-{i}", "en": str(i)} for i in range(20)]
        self.prior = edition("first", jobs.membership({q["id"]: q for q in self.quotes[:8]}))
        self.store()
        self.generate = self.mock(placement, "place_quotes", self.place)
        self.mock(placement, "placement_current", self.is_current)
        self.gate = self.mock(jobs, "validate_bundle", lambda *a: None)
        self.induce = self.mock(induction, "discover_edition", self.discover)
        self.holds = set()

    def mock(self, module, name, function):
        patcher = patch.object(module, name, side_effect=function)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def store(self):
        pub.save(self.root / "src/data/quotes.json", self.quotes)
        pub.save(self.root / jobs.EDITION, self.prior)
        for q in self.quotes:
            pub.save(self.root / jobs.EVIDENCE / (q["id"] + ".json"),
                     dict(quoteId=q["id"], decision="verified", quoteDigest=pub.digest(q)))

    def place(self, active, quotes, evidence, workdir, *, target_ids, **kw):
        result = {}
        for key in target_ids:
            if (key, active["id"]) in self.holds:
                result[key] = dict(status="held", reason="need source", record=None)
            else:
                row = dict(quoteId=key, editionId=active["id"], quoteDigest=evidence[key]["quoteDigest"])
                result[key] = dict(status="approved", reason="", record=row)
        return result

    def is_current(self, row, active, quote, evidence, catalog):
        return bool(row and row["editionId"] == active["id"] and row["quoteDigest"] == pub.digest(quote))

    def discover(self, quotes, *args, previous):
        self.assertEqual(previous, self.prior)
        return edition("second", {q["id"]: pub.digest(q) for q in quotes})

    def plan(self, **kw):
        return jobs.plan(jobs.Snapshot(self.root), self.state, workers=2, **kw)

    def apply(self, batch):
        for name, record in jobs.expected_files(jobs.Snapshot(self.root), batch).items():
            pub.save(self.root / name, record)

    def test_twelve_distinct_changes_trigger_atomic_transition_once(self):
        status, batches = self.plan()
        self.assertEqual(len(status["changed"]), 12)
        self.assertEqual(status["transition"], "ready")
        self.assertEqual(len(batches), 1)
        self.assertTrue(batches[0]["newEdition"])
        self.assertEqual(len(batches[0]["items"]), 20)
        with self.assertRaises(ValueError):
            jobs.expected_files(jobs.Snapshot(self.root), dict(batches[0], items=batches[0]["items"][:-1]))
        self.plan()
        self.induce.assert_called_once()
        self.generate.assert_called_once()
        self.apply(batches[0])
        status, batches = self.plan()
        self.assertFalse(status["changed"])
        self.assertEqual(batches, [])
        self.induce.assert_called_once()
        self.generate.assert_called_once()

    def test_eleven_additions_and_updates_use_existing_axes_and_do_not_count_removed_quotes(self):
        self.quotes.pop()  # eleven newly added
        self.quotes.pop(0)  # one withdrawn
        self.store()
        status, batches = self.plan()
        self.assertEqual(len(status["changed"]), 11)
        self.assertFalse(batches[0]["newEdition"])
        self.apply(batches[0])
        self.plan()
        self.induce.assert_not_called()
        self.quotes[0]["en"] += " correction"
        self.store()
        status, batches = self.plan()
        self.assertEqual(len(status["changed"]), 12)
        self.assertTrue(batches[0]["newEdition"])

    def test_held_transition_preserves_old_edition_and_incremental_publication(self):
        self.holds.add(("quote-19", "second"))
        status, batches = self.plan()
        self.assertEqual(status["transition"], "held")
        self.assertEqual(status["heldPlacements"]["quote-19"]["state"], "held")
        self.assertEqual(len(batches), 1)
        self.assertFalse(batches[0]["newEdition"])
        self.assertFalse((self.root / jobs.PLACEMENTS).exists())
        self.plan()
        self.assertEqual(self.generate.call_count, 2)
        self.induce.assert_called_once()
        self.holds.clear()
        status, batches = self.plan(retry_held=True)
        self.assertTrue(batches[0]["newEdition"])
        self.assertEqual(self.generate.call_count, 3)

    def test_induction_failure_and_public_pages_lag_do_not_change_the_edition(self):
        self.induce.side_effect = induction.InductionError("unresolved tension")
        status, batches = self.plan()
        self.assertEqual(status["transition"], "held")
        self.assertFalse(batches[0]["newEdition"])
        self.plan()
        self.induce.assert_called_once()
        live = {"quotes": {q["id"]: {"record": pub.digest(q), "png": "c" * 64} for q in self.quotes[:-1]}}
        status, batches = self.plan(live=live)
        self.assertEqual(status["quotes"]["quote-19"]["state"], "awaiting-pages")
        self.assertFalse(batches[0]["newEdition"])
        self.induce.assert_called_once()

    def test_changed_inputs_and_external_edits_block_stale_publication(self):
        _, batches = self.plan(target="quote-4")
        batch = batches[0]
        pub.save(self.root / jobs.PLACEMENTS / "quote-4.json", {"edited": True})
        with self.assertRaises(jobs.InputsChanged):
            self.apply(batch)
        (self.root / jobs.PLACEMENTS / "quote-4.json").unlink()
        self.quotes[4]["en"] += " correction"
        self.store()
        with self.assertRaises(jobs.InputsChanged):
            self.apply(batch)
        self.assertFalse((self.root / "queue.db").exists())

    def test_pending_publication_is_preserved_until_deployment_or_supersession(self):
        _, batches = self.plan(target="quote-4")
        batch = batches[0]
        pending = self.state / "pending.json"
        pub.save(pending, batch)
        with patch.object(publisher, "publish_analysis", side_effect=pub.PublishPending("awaiting Pages")):
            with self.assertRaises(pub.PublishPending):
                jobs.deliver(batch, self.state, pending)
        self.assertTrue(pending.exists())
        with patch.object(publisher, "publish_analysis", side_effect=jobs.InputsChanged("new edition")):
            jobs.deliver(batch, self.state, pending)
        self.assertFalse(pending.exists())
        self.assertTrue((self.state / "superseded" / (pub.digest(batch) + ".json")).is_file())

    def test_deployment_checks_edition_placement_and_both_rendered_pages(self):
        _, batches = self.plan(target="quote-4")
        batch = batches[0]
        sha = "a" * 40
        record = batch["items"][0]["placement"]
        pages = {"analysis/": b"analysis", "quotes/quote-4/": b"detail"}
        manifest = {"commit": sha, "analysisEdition": self.prior["id"], "analysisEditionDigest": self.prior["editionDigest"],
                    "analyses": {"quote-4": pub.digest(record)}, "analysisHtml": sha256(pages["analysis/"]).hexdigest(),
                    "quotes": {"quote-4": {"record": record["quoteDigest"], "html": sha256(pages["quotes/quote-4/"]).hexdigest()}}}
        def public(path, commit, *, digest_only=False):
            data = json.dumps(manifest).encode() if path == "editorial-release.json" else pages[path]
            return sha256(data).hexdigest() if digest_only else data

        with patch.object(publisher, "get_public", side_effect=public):
            self.assertEqual(publisher.is_live(Mock(), sha, batch), sha)
            manifest["analysisEdition"] = "old"
            self.assertIsNone(publisher.is_live(Mock(), sha, batch))
            manifest["analysisEdition"] = self.prior["id"]
            pages["quotes/quote-4/"] = b"stale detail"
            self.assertIsNone(publisher.is_live(Mock(), sha, batch))
            pages["analysis/"] = b"stale map"
            self.assertIsNone(publisher.is_live(Mock(), sha, batch))

    def test_matching_definition_on_an_older_release_does_not_authorize_new_main(self):
        with patch.object(cli, "checkout", return_value=self.root), patch.object(cli, "command", return_value="b" * 40), \
             patch.object(jobs, "get_public", return_value=json.dumps({"commit": "a" * 40,
                              "analysisEditionDigest": self.prior["editionDigest"]}).encode()):
            with self.assertRaises(pub.PublishPending):
                jobs.published_snapshot(self.state)

    def test_publisher_can_resume_mixed_review_methods_without_reclassifying(self):
        def record(key, axes, version):
            return {"placement": {"quoteId": key, "axes": axes, "methodVersion": version}}
        single = record("single", {"axis1": {"excerpt": "first"}}, placement.method_version())
        paired = record("paired", {"axis1": {"excerpt": "first", "also": {"excerpt": "second"}}}, placement.paired_version())
        batch = {"edition": self.prior, "newEdition": False, "items": [single, paired]}
        with patch.object(cli, "checkout", return_value=self.root), patch.object(publisher, "publish_checked", return_value="ok") as send:
            self.assertEqual(publisher.publish_analysis(batch, self.state), "ok")
            paired["placement"]["methodVersion"] = placement.method_version()
            with self.assertRaises(jobs.InputsChanged):
                publisher.publish_analysis(batch, self.state)
            send.assert_called_once()

    def test_public_snapshot_checks_the_supplemental_method_separately(self):
        revision = "a" * 40
        published = json.loads(subprocess.check_output(
            ["node", "--input-type=module", "-e",
             "import {methods} from './scripts/check-analysis.mjs'; process.stdout.write(JSON.stringify(methods()));"],
            cwd=jobs.ROOT))
        release = {"commit": revision, "analysisEditionDigest": self.prior["editionDigest"],
                   "analysisPlacementMethod": published["placement"], "analysisPairedPlacementMethod": published["paired"],
                   "analysisInductionMethod": published["induction"]}
        snap = jobs.Snapshot(self.root)
        with patch.object(cli, "checkout", return_value=self.root), patch.object(cli, "command", return_value=revision), \
             patch.object(jobs, "Snapshot", return_value=snap), patch.object(jobs, "get_public", side_effect=lambda p, r: json.dumps(release)):
            self.assertEqual(jobs.published_snapshot(self.state), (snap, release))
            release["analysisPairedPlacementMethod"] = "stale"
            with self.assertRaisesRegex(RuntimeError, "analysis methods differ"):
                jobs.published_snapshot(self.state)

    def test_full_html_digest_is_verified_beyond_four_megabytes(self):
        data = b"test" * 1_200_000
        response = BytesIO(data)
        response.status = 200
        response.geturl = lambda: pub.SITE + "analysis/"
        with patch.object(pub, "urlopen", return_value=response):
            self.assertEqual(pub.get_public("analysis/", "a" * 40, digest_only=True), sha256(data).hexdigest())

    def test_local_journal_can_finish_a_half_written_worktree_without_remote_mutations(self):
        _, batches = self.plan()
        batch = batches[0]
        pending = self.state / "local-pending.json"
        pub.save(pending, batch)
        item = batch["items"][0]["placement"]
        pub.save(self.root / jobs.PLACEMENTS / (item["quoteId"] + ".json"), item)
        with patch.object(jobs, "ROOT", self.root), patch.object(publisher, "publish_analysis", side_effect=AssertionError):
            jobs.deliver(batch, self.state, pending, local=True)
        self.assertEqual(jobs.Snapshot(self.root).edition, batch["edition"])
        self.assertFalse(pending.exists())

    def test_analysis_only_install_and_uninstall_while_editorial_run_is_locked(self):
        runtime = self.state / "analysis/runtime"
        (runtime / "harness").mkdir(parents=True)
        (runtime / "harness/analysis_jobs.py").touch()
        label = cli.LABEL + ".analysis"
        base = self.root / "Library/LaunchAgents"
        base.mkdir(parents=True)
        editorial = base / (cli.LABEL + ".plist")
        editorial.write_bytes(plistlib.dumps({"Label": cli.LABEL}))
        original = editorial.read_bytes()
        plist = base / (label + ".plist")
        args = ["--state-dir", str(self.state)]
        with cli.lock(self.state), patch.object(Path, "home", return_value=self.root), \
             patch.object(cli, "checkout", return_value=runtime) as checkout, patch.object(cli, "command", return_value="") as command, \
             patch.object(cli.subprocess, "run", return_value=Mock(returncode=0)) as launchctl:
            cli.main(args + ["install", "--analysis-only"])
            service = plistlib.loads(plist.read_bytes())
            self.assertEqual(service["WorkingDirectory"], str(runtime))
            self.assertEqual(service["ProgramArguments"][-1], "analyze")
            self.assertFalse(service["RunAtLoad"])
            self.assertEqual(service["StartInterval"], 3600)
            cli.main(args + ["uninstall", "--analysis-only"])
            self.assertFalse(plist.exists())
            checkout.assert_called_once_with((self.state / "analysis").resolve(), refresh=True)
            launchctl.assert_called_once()
            self.assertTrue(launchctl.call_args.args[0][-1].endswith("/" + label))
            self.assertFalse(any(call.args[0][0] == "launchctl" and call.args[0][-1].endswith("/" + cli.LABEL)
                                 for call in command.call_args_list))
            self.assertEqual(editorial.read_bytes(), original)
            with cli.lock(self.state / "analysis"), self.assertRaisesRegex(RuntimeError, "active"):
                cli.main(args + ["install", "--analysis-only"])

    def test_full_install_uses_distinct_runtime_for_each_agent(self):
        def runtime(state, *, refresh):
            result = state / "runtime"
            (result / "harness").mkdir(parents=True)
            (result / "harness/analysis_jobs.py").touch()
            return result
        with patch.object(Path, "home", return_value=self.root), patch.object(cli, "checkout", side_effect=runtime), \
             patch.object(cli, "command", return_value=""):
            cli.main(["--state-dir", str(self.state), "install"])
        for label, folder in ((cli.LABEL, self.state), (cli.LABEL + ".analysis", self.state / "analysis")):
            plist = self.root / "Library/LaunchAgents" / (label + ".plist")
            self.assertEqual(plistlib.loads(plist.read_bytes())["WorkingDirectory"], str((folder / "runtime").resolve()))
