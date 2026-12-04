import copy
import json
import tempfile
import unittest
from pathlib import Path

from harness.induction import (
    ROLES,
    InductionError,
    anonymous_text,
    axis_problem,
    capture_corpus,
    check_notes,
    corpus_digest,
    dependency_groups,
    discover_edition,
    verified_members,
)
from harness.publish import digest


def corpus():
    return [
        {
            "id": "q-" + str(i),
            "en": f"We need to test the idea with {i} measurements.",
            "person": "yann-lecun",
            "date": f"2024-02-0{i + 1}",
            "url": f"https://example.org/interview/{i}",
            "ko": "화자 이름과 인기 조회수",
            "source": "Yann LeCun at Meta",
        }
        for i in range(6)
    ]


def receipts(quotes):
    return {
        q["id"]: {"quoteId": q["id"], "decision": "verified", "quoteDigest": digest(q)}
        for q in quotes
    }


def offline(url, **kwargs):
    return {"url": url, "status": "inaccessible"}


def mock_model(calls, revise=False):
    def agent(role, payload, schema):
        calls.append((role, copy.deepcopy(payload)))
        ids = sorted(row["ref"] for row in payload["records"])
        if role == ROLES[0]:
            return {
                "notes": [
                    {"ref": r, "claim": "시험이 필요하다.", "code": "측정"} for r in ids
                ],
                "groups": [
                    {
                        "label": "시험",
                        "meaning": "검증이 필요하다.",
                        "refs": ids,
                        "withinGroup": "적용이 다르다.",
                        "limits": "한계가 있다.",
                    }
                ],
                "coverage": "여섯 발언을 비교했다.",
            }
        if role == ROLES[1]:
            return {
                "axes": [
                    {
                        "title": "시험 관점",
                        "question": "무엇을 재나?",
                        "low": "현상",
                        "high": "결과",
                        "lowRule": "현상을 재는가.",
                        "highRule": "결과를 재는가.",
                        "boundary": "관점이 겹칠 때.",
                        "exclusions": "근거가 없을 때.",
                        "representatives": {
                            "low": ids[:2],
                            "high": ids[2:4],
                            "boundary": ids[4:5],
                            "counterexample": ids[5:],
                        },
                    }
                ],
                "overview": "시험 대상을 중심으로 읽는다.",
            }
        decision = (
            "revise"
            if revise and sum(r == ROLES[2] for r, _ in calls) == 1
            else "approved"
        )
        return {
            "decision": decision,
            "reason": "두 근거를 더 자세히 비교했다.",
            "rivalReading": "다른 목적도 있을 수 있다.",
        }

    return agent


class InductionTests(unittest.TestCase):
    def setUp(self):
        self.quotes = corpus()
        self.evidence = receipts(self.quotes)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_blind_packet_excludes_names_source_metadata_and_legacy_analysis(self):
        self.quotes[0]["en"] = (
            "Yann LeCun at Meta said @ylecun uses OpenAI and https://example.com."
        )
        self.evidence = receipts(self.quotes)
        _, records, inverse = capture_corpus(
            self.quotes, self.evidence, self.work, offline
        )
        serialized = json.dumps(records)
        for disallowed in (
            "LeCun",
            "Yann",
            "Meta",
            "OpenAI",
            "ylecun",
            "example.",
            "quoteId",
            "person",
            "q-0",
            "조회수",
            "source",
            "openness",
        ):
            self.assertNotIn(disallowed, serialized)
        self.assertCountEqual(inverse.values(), [q["id"] for q in self.quotes])
        self.assertTrue(
            all(set(r) == {"ref", "cluster", "text", "nearby"} for r in records)
        )
        self.assertEqual(anonymous_text("AI can help humans."), "AI can help humans.")

    def test_verified_snapshot_only_and_stable_order(self):
        self.evidence["q-0"]["quoteDigest"] = "bad"
        self.evidence["q-1"]["decision"] = "held"
        self.quotes[2]["status"] = "withdrawn"
        self.assertEqual(
            set(verified_members(self.quotes, self.evidence)), {"q-3", "q-4", "q-5"}
        )
        self.assertEqual(
            corpus_digest(self.quotes, self.evidence),
            corpus_digest(list(reversed(self.quotes)), self.evidence),
        )

    def test_collapse_same_episode_and_near_repeats_across_days(self):
        self.quotes[0]["video"] = "https://www.youtube.com/watch?v=example&t=15s"
        self.quotes[1]["video"] = "https://www.youtube.com/watch?v=example&t=28s"
        self.quotes[2].update(
            en="I think we should monitor the entire group of models at once."
        )
        self.quotes[3].update(
            en="I think we should monitor the whole group of models at once."
        )
        g = dependency_groups(self.quotes)
        self.assertEqual(g[0], g[1])
        self.assertEqual(g[2], g[3])

    def test_each_input_must_get_individual_claim_and_code(self):
        with self.assertRaises(InductionError):
            check_notes(
                {
                    "notes": [{"ref": "x", "claim": "가", "code": "나"}],
                    "groups": [],
                    "coverage": "다",
                },
                {"x", "y"},
            )

    def test_repeated_one_side_or_unknown_refs_cannot_pass(self):
        records = [{"ref": f"u{i:03}", "cluster": f"g{i}"} for i in range(1, 7)]
        axis = mock_model([])(ROLES[1], {"records": records}, {})["axes"][0]
        groups = {r["ref"]: r["cluster"] for r in records}
        self.assertFalse(axis_problem([axis], groups))
        groups["u001"] = groups["u002"]
        self.assertTrue(axis_problem([axis], groups))
        axis["representatives"]["low"] = ["x", "y"]
        self.assertTrue(axis_problem([axis], groups))

    def test_independent_complete_roles_cached_replay_and_unseen_prior(self):
        # Keep the independent synthetic rows structurally different; duplicated
        # utterances are grouped deliberately by the dependence gate.
        for i, q in enumerate(self.quotes):
            q["en"] = [
                "Observe a surface.",
                "Plans select actions.",
                "Images preserve geometry.",
                "Programs interact.",
                "Experiments measure outcomes.",
                "Unexpected results need validation.",
            ][i]
        self.evidence = receipts(self.quotes)
        c = []
        edition = discover_edition(
            self.quotes,
            self.evidence,
            self.work,
            agent=mock_model(c, revise=True),
            fetch=offline,
        )
        self.assertEqual([x[0] for x in c].count(ROLES[0]), 2)
        coders = [r[1] for r in c if r[0] == ROLES[0]]
        self.assertNotEqual(coders[0], coders[1])
        self.assertTrue(all(set(r) == {"records"} for r in coders))
        self.assertEqual(
            edition["method"]["history"][0]["critique"]["decision"], "revise"
        )
        self.assertEqual(len(edition["axes"]), 1)
        self.assertEqual(
            edition["editionDigest"],
            digest({k: v for k, v in edition.items() if k != "editionDigest"}),
        )
        prior = {**edition, "axes": [{"title": "LEGACY FRAME"}]}
        second = discover_edition(
            self.quotes,
            self.evidence,
            self.work,
            agent=lambda *a, **kw: self.fail("cached role recalled"),
            fetch=offline,
            previous=prior,
        )
        self.assertIn("LEGACY FRAME", second["method"]["changeSummary"])
        self.assertNotIn("LEGACY FRAME", json.dumps(c))

    def test_representatives_have_corpus_specific_json_schema(self):
        from harness.induction import stage

        records = [{"ref": f"u{i:03}"} for i in range(1, 7)]

        def invalid(role, payload, schema):
            fields = schema["properties"]["axes"]["items"]["properties"][
                "representatives"
            ]["properties"]
            self.assertEqual(
                fields["low"]["items"]["enum"], [row["ref"] for row in records]
            )
            output = mock_model([])(role, payload, schema)
            output["axes"][0]["representatives"]["low"][0] = "실제 발언의 한국어 설명"
            return output

        with self.assertRaises(ValueError):
            stage(self.work, ROLES[1], "bad-proposal", {"records": records}, invalid)

    def test_no_question_is_permitted_to_pass_on_a_rejected_corpus(self):
        def rejecting(role, payload, schema):
            if role == ROLES[1]:
                return {
                    "axes": [],
                    "overview": "양쪽을 지지하는 독립적인 묶음이 부족하다.",
                }
            if role == ROLES[2]:
                return {
                    "decision": "reject",
                    "reason": "대비가 한쪽에서만 반복된다.",
                    "rivalReading": "공통 주제를 공유한다.",
                }
            return mock_model([])(role, payload, schema)

        with self.assertRaisesRegex(InductionError, "독립 심사"):
            discover_edition(
                self.quotes, self.evidence, self.work, agent=rejecting, fetch=offline
            )

    def test_opaque_codes_with_korean_particles_require_fresh_public_critique(self):
        for i, q in enumerate(self.quotes):
            q["en"] = [
                "Observe geometry.",
                "Plans select actions.",
                "Materials bend.",
                "Programs interact.",
                "Measure outcomes.",
                "Validate results.",
            ][i]
        self.evidence = receipts(self.quotes)
        calls = []
        base = mock_model(calls)

        def critic(role, payload, schema):
            output = base(role, payload, schema)
            if role == ROLES[2] and "publicWritingRequirement" not in payload:
                output["reason"] = "u001에서 봤듯이 G02의 발언을 다르게 읽을 수 있다."
            return output

        final = discover_edition(
            self.quotes, self.evidence, self.work, agent=critic, fetch=offline
        )
        self.assertEqual([x[0] for x in calls].count(ROLES[2]), 2)
        receipt = final["method"]["stages"]["critique"]
        self.assertEqual(
            receipt["outputHash"],
            digest(
                {
                    "decision": "approved",
                    "reason": final["method"]["limitations"],
                    "rivalReading": final["method"]["rivalReading"],
                }
            ),
        )
        self.assertNotIn("u001", final["method"]["limitations"])
