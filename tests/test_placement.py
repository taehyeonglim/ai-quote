"""Source binding, edition identity, and independent placement review."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from harness.placement import (
    CLASSIFY,
    PAIRED,
    method_version,
    paired_version,
    place_quotes,
    placement_current,
)
from harness.publish import digest


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.quotes = [
            {
                "id": "demo-a",
                "person": "demis-hassabis",
                "en": "We measured the result.",
                "date": "2024-01-01",
                "url": "https://example.org/first",
            },
            {
                "id": "demo-b",
                "person": "demis-hassabis",
                "en": "I expect a good result.",
                "date": "2024-01-02",
                "url": "https://example.org/second",
            },
        ]
        self.receipts = {
            q["id"]: {
                "quoteId": q["id"],
                "quoteDigest": digest(q),
                "decision": "verified",
            }
            for q in self.quotes
        }
        self.edition = {
            "id": "corpus-test",
            "axes": [{"id": "axis1", "title": "관찰과 전망"}],
            "snapshot": {q["id"]: digest(q) for q in self.quotes},
            "clusters": {"demo-a": "g01", "demo-b": "g02"},
        }
        self.edition["editionDigest"] = digest(self.edition)
        self.calls = []
        self.fetches = []

    def fetch(self, url, *, needle, seconds):
        self.fetches.append(url)
        return {
            "status": "ok",
            "url": url,
            "retrievedUrl": url,
            "sha256": digest(needle),
            "fetchedAt": "2026-01-01T00:00:00+00:00",
            "segments": [
                {"speaker": "Demis Hassabis", "seconds": 20, "text": needle},
                {
                    "speaker": "Interviewer",
                    "seconds": 22,
                    "text": "Other speaker words.",
                },
            ],
        }

    def agent(self, role, payload, *, schema):
        self.calls.append(role)
        self.assertNotIn("axis2", str(schema))
        out = []
        for t in payload["targets"]:
            qid = t["quoteId"]
            if role == CLASSIFY:
                score = "-2" if qid == "demo-a" else "unknown"
                row = {
                    "score": score,
                    "rationale": "결과 측정 여부를 설명한다.",
                    "excerpt": t["claim"] if score != "unknown" else "",
                    "passageId": "quote" if score != "unknown" else "",
                }
                out.append(
                    {
                        "quoteId": qid,
                        "axes": {"axis1": row},
                        "reason": "발언의 성격을 확인했다.",
                        "comparison": {
                            "quoteId": "demo-b" if qid == "demo-a" else "demo-a",
                            "reason": "두 발언은 결과를 다루지만 측정과 전망이 다르다.",
                        },
                    }
                )
            else:
                out.append(
                    {
                        "quoteId": qid,
                        "decision": "approved",
                        "reason": "해당 근거와 비교를 확인했다.",
                        "binding": t["reviewBinding"],
                        "scores": {
                            k: v["score"] for k, v in t["proposal"]["axes"].items()
                        },
                    }
                )
        return {"items": out}

    def run_batch(self, **kwargs):
        return place_quotes(
            self.edition,
            self.quotes,
            self.receipts,
            self.root,
            agent=kwargs.pop("agent", self.agent),
            fetch=kwargs.pop("fetch", self.fetch),
            **kwargs,
        )

    def test_one_axis_batch_reader_two_fresh_captures_and_incremental_reuse(self):
        results = self.run_batch()
        records = {qid: out["record"] for qid, out in results.items()}
        self.assertEqual(self.calls, ["placement-classify", "placement-review"])
        self.assertEqual(len(self.fetches), 4)
        first, second = records.values()
        self.assertEqual(first["source"]["anchors"][0]["speakerId"], "demis-hassabis")
        self.assertEqual(first["methodVersion"], method_version())
        for stage in first["stages"].values():
            key = stage["inputHash"]
            request = json.loads((self.root / "requests" / (key + ".json")).read_text())
            self.assertEqual(digest(request), key)
            response = json.loads((self.root / (key + ".json")).read_text())["items"]
            accepted = next(
                item for item in response if item["quoteId"] == first["quoteId"]
            )
            self.assertEqual(digest(accepted), stage["outputHash"])
        self.assertIsNone(second["axes"]["axis1"]["score"])
        self.assertEqual(second["source"]["anchors"], [])
        self.assertTrue(
            all(r["reused"] for r in self.run_batch(existing=records).values())
        )
        self.assertEqual(len(self.fetches), 4)
        self.assertEqual(len(self.calls), 2)
        # The target has not changed but its comparison was re-edited.
        other = dict(self.quotes[1], en="A new sentence.")
        catalog = {q["id"]: q for q in [self.quotes[0], other]}
        self.assertFalse(
            placement_current(
                first, self.edition, self.quotes[0], self.receipts["demo-a"], catalog
            )
        )

    def test_reworded_rationale_cannot_reuse_approved_review_even_if_rehashed(self):
        original = self.run_batch(target_ids=["demo-a"])["demo-a"]["record"]
        changed = copy.deepcopy(original)
        changed["axes"]["axis1"]["rationale"] = (
            "검토자가 확인하지 않은 새로운 해석이다."
        )
        changed["placementDigest"] = digest(
            {k: v for k, v in changed.items() if k != "placementDigest"}
        )
        catalog = {q["id"]: q for q in self.quotes}
        self.assertFalse(
            placement_current(
                changed, self.edition, self.quotes[0], self.receipts["demo-a"], catalog
            )
        )

    def test_transient_source_response_can_recover_without_substituting_a_mirror(self):
        requests = []

        def fetch(url, **kwargs):
            requests.append(url)
            if len(requests) == 1:
                return {"status": "inaccessible", "url": url}
            return self.fetch(url, **kwargs)

        result = self.run_batch(target_ids=["demo-a"], fetch=fetch)["demo-a"]
        self.assertEqual(result["status"], "approved")
        self.assertEqual(requests, [self.quotes[0]["url"]] * 3)

    def test_mixed_center_cannot_use_another_speakers_words(self):
        def agent(role, payload, **kwargs):
            result = self.agent(role, payload, **kwargs)
            if role == CLASSIFY:
                result["items"][0]["axes"]["axis1"].update(
                    score="0", excerpt="Other speaker words.", passageId="next"
                )
            return result

        result = self.run_batch(target_ids=["demo-a"], agent=agent)
        self.assertEqual(result["demo-a"]["status"], "held")
        self.assertIn("화자", result["demo-a"]["reason"])

    def test_ineligible_source_and_forged_mixed_score_are_never_approved(self):
        def fetch(url, **kwargs):
            doc = self.fetch(url, **kwargs)
            if self.fetches.count(url) == 2:
                doc["segments"][0]["speaker"] = "Interviewer"
            return doc

        result = self.run_batch(target_ids=["demo-a"], fetch=fetch)
        self.assertEqual(result["demo-a"]["status"], "held")
        self.assertEqual(self.calls, ["placement-classify"])

    def test_cannot_compare_against_repeated_source_family(self):
        self.edition["clusters"]["demo-b"] = "g01"
        self.edition["editionDigest"] = digest(
            {k: v for k, v in self.edition.items() if k != "editionDigest"}
        )
        result = self.run_batch(target_ids=["demo-a"])
        self.assertEqual(result["demo-a"]["status"], "held")
        self.assertIn("다른 출처", result["demo-a"]["reason"])

    def test_repair_uses_prior_real_review_and_a_new_independent_verdict(self):
        def hold(role, payload, **kwargs):
            output = self.agent(role, payload, **kwargs)
            if role != CLASSIFY:
                output["items"][0].update(
                    decision="hold", reason="발췌문의 범위를 다시 확인해야 한다."
                )
            return output

        self.assertEqual(
            self.run_batch(target_ids=["demo-a"], agent=hold)["demo-a"]["status"],
            "held",
        )

        def repair(role, payload, **kwargs):
            if role == CLASSIFY:
                self.assertEqual(
                    payload["targets"][0]["previousReview"]["reason"],
                    "발췌문의 범위를 다시 확인해야 한다.",
                )
            result = self.agent(role, payload, **kwargs)
            if role == CLASSIFY:
                result["items"][0]["axes"]["axis1"]["rationale"] = (
                    "결과를 직접 측정했다고 보고한다."
                )
            return result

        result = self.run_batch(target_ids=["demo-a"], agent=repair)
        self.assertEqual(result["demo-a"]["status"], "approved")

    def test_separate_spans_follow_review_then_receive_a_new_bound_verdict(self):
        need = "두 근거를 따로 인용해야 한다."

        def source(url, **kwargs):
            doc = self.fetch(url, **kwargs)
            doc["segments"][0]["text"] += (
                " The group recorded a second trial. We predicted the next result."
            )
            return doc

        def agent(role, payload, **kwargs):
            if role == PAIRED:
                proposal = self.agent(CLASSIFY, payload, **kwargs)
                item = proposal["items"][0]
                item["requestedByReview"] = need
                item["axes"]["axis1"].update(
                    score="0",
                    also={
                        "excerpt": "We predicted the next result.",
                        "passageId": "turn",
                    },
                )
                return proposal
            output = self.agent(role, payload, **kwargs)
            if (
                role != CLASSIFY
                and "requestForPairedEvidence" not in payload["targets"][0]
            ):
                output["items"][0].update(decision="revise", reason=need)
            return output

        result = self.run_batch(target_ids=["demo-a"], fetch=source, agent=agent)[
            "demo-a"
        ]
        self.assertEqual(result["status"], "approved")
        row = result["record"]
        self.assertEqual(row["methodVersion"], paired_version())
        self.assertEqual(row["source"]["anchors"][1]["part"], "also")
        self.assertEqual(
            row["axes"]["axis1"]["also"]["sourceUrl"], self.quotes[0]["url"]
        )
        self.assertTrue(
            placement_current(
                row,
                self.edition,
                self.quotes[0],
                self.receipts["demo-a"],
                {q["id"]: q for q in self.quotes},
            )
        )
        changed = copy.deepcopy(row)
        changed["axes"]["axis1"]["also"]["excerpt"] = "A fabricated extra claim."
        changed["placementDigest"] = digest(
            {k: v for k, v in changed.items() if k != "placementDigest"}
        )
        self.assertFalse(
            placement_current(
                changed,
                self.edition,
                self.quotes[0],
                self.receipts["demo-a"],
                {q["id"]: q for q in self.quotes},
            )
        )

    def test_independent_score_disagreement_is_held(self):
        def agent(role, payload, **kwargs):
            output = self.agent(role, payload, **kwargs)
            if role != CLASSIFY:
                output["items"][0]["scores"]["axis1"] = "0"
            return output

        result = self.run_batch(target_ids=["demo-a"], agent=agent)
        self.assertEqual(result["demo-a"]["status"], "held")

    def test_ineligible_input_is_skipped_before_model_and_seals_bound_review(self):
        self.receipts["demo-a"]["decision"] = "hold"
        result = self.run_batch(target_ids=["demo-a"])
        self.assertEqual(result["demo-a"]["status"], "held")
        self.assertFalse(self.calls)
        self.assertFalse(self.fetches)
        corrupt = copy.deepcopy(self.edition)
        corrupt["axes"][0]["title"] = "달라진 정의"
        with self.assertRaisesRegex(ValueError, "digest"):
            place_quotes(corrupt, self.quotes, self.receipts, self.root)


if __name__ == "__main__":
    unittest.main()
