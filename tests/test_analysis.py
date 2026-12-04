import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from harness.analysis import (
    ANALYST,
    REVIEWER,
    InsufficientEvidence,
    analyze_quote,
    inspect_axes,
    rubric_version,
    source_passages,
)
from harness.publish import digest

CLAIM = "We expect these tools to benefit patients."
QUOTE = {
    "id": "tools-and-patients",
    "person": "yann-lecun",
    "en": CLAIM,
    "url": "https://example.org/producer/transcript",
    "date": "2024-02-12",
    "seconds": 120,
}


def doc(quote=QUOTE, number=1):
    return {
        "status": "ok",
        "intermediary": False,
        "url": quote["url"],
        "retrievedUrl": quote["url"],
        "fetchedAt": f"2026-12-01T11:22:0{number}+00:00",
        "sha256": digest(str(number)),
        "locator": "article text",
        "title": "Interview",
        "author": "Publisher",
        "publishedAt": "2024-02-12",
        "text": CLAIM,
        "segments": [
            {
                "speaker": "Host",
                "seconds": 110,
                "text": "Open every system without restrictions.",
            },
            {
                "speaker": "Yann LeCun",
                "seconds": 120,
                "text": "Our trial was small. " + CLAIM,
            },
            {
                "speaker": "Yann LeCun",
                "seconds": 131,
                "text": "The weights should be available to everyone.",
            },
        ],
    }


def receipt(q):
    return {
        "quoteId": q["id"],
        "quoteDigest": digest(q),
        "decision": "verified",
        "checkedAt": "2026-12-01T11:00:00+00:00",
        "stages": {"verify": {"checks": {"speaker": "pass", "wording": "pass"}}},
    }


def axis(score="unknown", excerpt="", passage=""):
    return {
        "score": score,
        "rationale": "이 발언의 직접 근거로 판단했다.",
        "excerpt": excerpt,
        "passageId": passage,
    }


def draft():
    return {
        "axes": {
            "openness": axis("1", "available to everyone", "next"),
            "outlook": axis("1", "benefit patients", "quote"),
        },
        "reason": "발언에 구체적 근거가 있다.",
    }


def review(d, decision="approved"):
    return {
        "decision": decision,
        "reason": "원문의 발언 범위를 확인했다.",
        "scores": {k: v["score"] for k, v in d["axes"].items()},
    }


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workdir = Path(self.folder.name)
        self.fetches, self.calls = [], []

    def run_pipeline(self, answers, *, q=QUOTE, evidence=None, captures=None):
        def fetch(url, *, needle, seconds):
            self.assertEqual(
                (url, needle, seconds), (q["url"], q["en"], q.get("seconds"))
            )
            result = (
                doc(q, len(self.fetches) + 1)
                if captures is None
                else captures[len(self.fetches)]
            )
            self.fetches.append(result)
            return result

        def agent(role, payload):
            self.calls.append((role, deepcopy(payload)))
            return deepcopy(answers[len(self.calls) - 1])

        return analyze_quote(
            q,
            self.workdir,
            agent=agent,
            fetch=fetch,
            evidence=receipt(q) if evidence is None else evidence,
        )

    def test_two_sessions_fresh_attributed_captures_and_proof(self):
        d = draft()
        result = self.run_pipeline([d, review(d)])
        self.assertEqual(result["status"], "approved")
        self.assertEqual([c[0] for c in self.calls], [ANALYST, REVIEWER])
        self.assertEqual(len(self.fetches), 2)
        proposal, reviewer = [c[1] for c in self.calls]
        self.assertNotIn("proposed", proposal)
        self.assertEqual(reviewer["proposed"], d)
        for payload, captured in zip((proposal, reviewer), self.fetches):
            self.assertEqual(
                payload["sourceCapture"]["responseSha256"], captured["sha256"]
            )
            self.assertEqual(payload["sourceCapture"]["speaker"], "Yann LeCun")
            self.assertEqual(
                payload["sourceCapture"]["verifiedReceipt"]["checks"]["speaker"], "pass"
            )
            self.assertNotIn("previous", payload["passages"])
        a = result["analysis"]
        self.assertEqual(a["source"]["sha256"], self.fetches[0]["sha256"])
        self.assertEqual(a["source"]["reviewHash"], self.fetches[1]["sha256"])
        self.assertEqual(a["source"]["url"], QUOTE["url"])
        self.assertEqual(a["source"]["anchors"][0]["kind"], "context")
        self.assertIn("131", a["source"]["anchors"][0]["locator"])
        anchor = a["source"]["anchors"][1]
        self.assertEqual(anchor["offset"], CLAIM.index("benefit patients"))
        self.assertEqual(anchor["kind"], "quote")
        self.assertEqual(anchor["excerptHash"], digest("benefit patients"))
        self.assertEqual(anchor["checkedAt"], self.fetches[1]["fetchedAt"])
        self.assertEqual(a["rubricVersion"], rubric_version())
        self.assertEqual(
            a["analysisDigest"],
            digest({k: v for k, v in a.items() if k != "analysisDigest"}),
        )

    def test_none_does_not_get_zero_or_anchor(self):
        d = {
            "axes": {"openness": axis(), "outlook": axis()},
            "reason": "자료가 부족하다.",
        }
        entry = self.run_pipeline([d, review(d)])["analysis"]
        self.assertEqual(entry["source"]["anchors"], [])
        for a in entry["axes"].values():
            self.assertIsNone(a["score"])
            self.assertEqual((a["locator"], a["excerpt"], a["sourceUrl"]), ("", "", ""))

    def test_balanced_zero_requires_excerpt(self):
        d = draft()
        d["axes"]["outlook"] = axis("0")
        with self.assertRaises(InsufficientEvidence):
            inspect_axes(QUOTE, d["axes"], source_passages(QUOTE, doc()))
        q = dict(QUOTE, en="These tools may help patients but threaten their privacy.")
        capture = dict(doc(q), segments=[], text=q["en"])
        d["axes"] = {"openness": axis(), "outlook": axis("0", q["en"], "quote")}
        result = self.run_pipeline([d, review(d)], q=q, captures=[capture, capture])
        self.assertEqual(result["analysis"]["axes"]["outlook"]["score"], 0)

    def test_one_revision_requests_specific_change_and_fresh_review(self):
        d = draft()
        correction = deepcopy(d)
        correction["axes"]["openness"] = axis()
        revision = review(correction, "revise")
        result = self.run_pipeline([d, revision, correction, review(correction)])
        self.assertEqual(result["status"], "approved")
        self.assertEqual(len(self.fetches), 3)
        self.assertEqual(self.calls[2][1]["feedback"], revision["reason"])
        self.assertEqual(self.calls[3][1]["proposed"], correction)
        self.assertEqual(
            result["analysis"]["stages"]["firstReview"]["decision"], "revise"
        )

    def test_material_disagreement_is_held_after_a_single_revision(self):
        d = draft()
        disagree = review(d)
        disagree["scores"]["outlook"] = "unknown"
        result = self.run_pipeline([d, disagree, d, disagree])
        self.assertEqual(result["status"], "held")
        self.assertIsNone(result["analysis"])
        self.assertEqual(len(self.calls), 4)

    def test_invalid_draft_cannot_be_approved_by_both_agents(self):
        for excerpt, passage in [
            ("benefit everyone", "quote"),
            ("Open every system", "previous"),
            ("expect patients", "quote"),
            ("enefit patients", "quote"),
        ]:
            with self.subTest(excerpt=excerpt):
                d = draft()
                d["axes"]["outlook"] = axis("1", excerpt, passage)
                with self.assertRaises(InsufficientEvidence):
                    inspect_axes(QUOTE, d["axes"], source_passages(QUOTE, doc()))
        d = draft()
        d["axes"]["outlook"] = axis("1", "expect patients", "quote")
        r = self.run_pipeline([d, review(d), d, review(d)])
        self.assertEqual(r["status"], "held")
        self.assertTrue(self.calls[1][1]["evidenceCheck"])

    def test_fresh_capture_can_invalidate_old_passage(self):
        captures = [doc(number=i) for i in (1, 2, 3)]
        for item in captures[1:]:
            item["segments"][2]["speaker"] = "Host"
        d = draft()
        self.assertEqual(
            self.run_pipeline([d, review(d), d, review(d)], captures=captures)[
                "status"
            ],
            "held",
        )

    def test_unverified_unavailable_or_uncorroborated_source(self):
        for e in [
            {},
            dict(receipt(QUOTE), quoteDigest=digest("old")),
            dict(receipt(QUOTE), decision="access_limited"),
        ]:
            self.assertEqual(self.run_pipeline([], evidence=e)["status"], "held")
        self.assertFalse(self.fetches)
        for patch in [
            {"status": "inaccessible"},
            {"intermediary": True},
            {"sha256": ""},
        ]:
            with self.assertRaises(InsufficientEvidence):
                source_passages(QUOTE, dict(doc(), **patch))
        wrong = doc()
        wrong["segments"][1]["speaker"] = "Host"
        with self.assertRaises(InsufficientEvidence):
            source_passages(QUOTE, wrong)

    def test_general_article_does_not_supply_narrator_context(self):
        article = dict(
            doc(), segments=[], text="An observer calls for restrictions. " + CLAIM
        )
        self.assertEqual(set(source_passages(QUOTE, article)), {"quote"})
        article.update(title=CLAIM, text=CLAIM + "\nNo body quote here.")
        with self.assertRaises(InsufficientEvidence):
            source_passages(QUOTE, article)

    def test_x_article_metadata_author_and_attachment_are_not_proof(self):
        q = dict(QUOTE, url="https://x.com/ylecun/status/1234")
        post = dict(
            doc(q),
            segments=[],
            via="X syndication",
            author="Yann LeCun (@ylecun)",
            text="Interview\nYann LeCun (@ylecun)\nArticle preview: "
            + CLAIM
            + "\n[This post includes attached video.]",
        )
        self.assertEqual(set(source_passages(q, post)), {"quote"})
        full = dict(post, via="X syndication + official permalink", text=CLAIM + " More context.")
        self.assertIn("author", source_passages(q, full))
        with self.assertRaises(InsufficientEvidence):
            source_passages(q, dict(full, author="Other (@other)"))
        with self.assertRaises(InsufficientEvidence):
            source_passages(q, dict(post, author="Other (@other)"))
        bad = dict(q, en="This post includes attached video.")
        with self.assertRaises(InsufficientEvidence):
            source_passages(bad, post)

    def test_combined_excerpt_limit(self):
        q = dict(QUOTE, en=" ".join(f"w{i}" for i in range(30)))
        passages = source_passages(q, dict(doc(q), segments=[], text=q["en"]))
        d = draft()
        d["axes"]["openness"] = axis("1", " ".join(q["en"].split()[:13]), "quote")
        d["axes"]["outlook"] = axis("1", " ".join(q["en"].split()[13:26]), "quote")
        with self.assertRaises(InsufficientEvidence):
            inspect_axes(q, d["axes"], passages)
