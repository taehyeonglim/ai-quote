"""Offline newsroom scenarios. All names and URLs identify synthetic test records.

The source fixtures represent a publisher transcript and a separate social post.
Nothing in this module reads the network or invokes a live model.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from harness.editorial import evaluate


TRANSCRIPT = "https://lexfridman.com/fixture-interview-transcript/"
SHARE = "https://news.ycombinator.com/item?id=123456"
VIDEO = "https://www.youtube.com/watch?v=Fixture1234&t=92s"
SPEAKER = "Yann LeCun"
FIRST = "This approach will probably work if the measurement is reliable."
SECOND = "We should publish our measurements."
DRAFT = "측정값을 신뢰할 수 있다면 이 방법은 아마 효과가 있을 것입니다."
CONTEXT = "측정의 불확실성을 묻는 질문에 조건이 맞을 때의 전망을 답했다."
PUBLISHED = "2024-05-01"
SHARED = "2024-05-04"
CHECKED = "2026-01-02T03:04:05Z"
QUOTE = {
    "id": "fixture-on-measurements",
    "person": "yann-lecun",
    "en": FIRST,
    "ko": DRAFT,
    "context": CONTEXT,
    "topic": "세계 모델",
    "date": PUBLISHED,
    "dateKind": "인터뷰 공개일",
    "source": "테스트 인터뷰",
    "url": TRANSCRIPT,
    "video": VIDEO,
    "seconds": 92,
    "sharedUrl": SHARE,
    "sharedLabel": "Hacker News · 인터뷰 토론",
    "sharedDate": SHARED,
}


def source(url, title, body, *, author, date, links=(), segments=()):
    return {
        "url": url,
        "retrievedUrl": url,
        "via": "publisher",
        "status": "ok",
        "reason": "",
        "title": title,
        "author": author,
        "publishedAt": date,
        "text": body,
        "links": list(links),
        "segments": list(segments),
        "sha256": hashlib.sha256(body.encode()).hexdigest(),
        "fetchedAt": CHECKED,
        "intermediary": False,
        "locator": "test fixture",
    }


def sources():
    transcript = source(
        TRANSCRIPT,
        "Test interview with Yann LeCun",
        f"{PUBLISHED} Lex Fridman: What can you predict? "
        f"(00:01:32) {SPEAKER}: {FIRST} (00:02:10) {SPEAKER}: {SECOND}",
        author="Lex Fridman",
        date=PUBLISHED,
        links=[VIDEO],
        segments=[
            {"seconds": 60, "speaker": "Lex Fridman", "text": "What can you predict?"},
            {"seconds": 92, "speaker": SPEAKER, "text": FIRST, "video": VIDEO},
            {"seconds": 130, "speaker": SPEAKER, "text": SECOND},
        ],
    )
    shared = source(
        SHARE, "Test interview with Yann LeCun", f"{SHARED} Shared {TRANSCRIPT}",
        author="community member", date=SHARED, links=[TRANSCRIPT],
    )
    video = source(
        VIDEO, "Test interview with Yann LeCun", f"Producer: Lex Fridman. {PUBLISHED}",
        author="Lex Fridman", date=PUBLISHED, links=[TRANSCRIPT],
    )
    return {TRANSCRIPT: transcript, SHARE: shared, VIDEO: video}


def mark_inaccessible(packet):
    packet.update(status="inaccessible", reason="Sign-in page", text="", segments=[], sha256="")


class SourceFixture:
    def __init__(self):
        self.packets = sources()
        self.calls = []

    def __call__(self, url, *, needle="", seconds=None):
        self.calls.append(url)
        if url not in self.packets:
            unavailable = source(url, "", "", author="", date="")
            mark_inaccessible(unavailable)
            return unavailable
        return deepcopy(self.packets[url])


def all_pass():
    return dict.fromkeys(("wording", "speaker", "sharing", "date", "timestamp"), "pass")


class ScriptedNewsroom:
    """Independent stage outputs. Each call returns its own immutable fixture."""

    def __init__(self, quote):
        article = {k: quote[k] for k in (
            "person", "en", "date", "dateKind", "url", "source", "sharedUrl",
            "sharedDate", "sharedLabel", "video", "seconds",
        )}
        self.output = {
            "research": [{
                **article, "decision": "found", "reason": "조사자 판단을 검증자에게 전달하지 않는다.",
                "corroboration": [],
            }],
            "verify": [{
                "decision": "pass", "reason": "발언자, 원문, 공유 기록과 시점을 대조했다.",
                "checks": all_pass(), "proof": article["en"], "conflictProof": "",
                "location": "공식 전사에서 얀 르쿤의 답변 시작 부분",
            }],
            "edit": [{"ko": quote["ko"], "context": quote["context"], "topic": quote["topic"]}],
            "review": [{"decision": "pass", "reason": "조건과 가능성을 보존했다."}],
        }
        self.calls = []

    def __call__(self, role, payload):
        count = sum(past_role == role for past_role, _ in self.calls)
        self.calls.append((role, deepcopy(payload)))
        return deepcopy(self.output[role][min(count, len(self.output[role]) - 1)])

    def roles(self):
        return [role for role, _ in self.calls]


class EditorialDecisions(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.workdir = Path(scratch.name)
        self.quote = deepcopy(QUOTE)
        self.documents = SourceFixture()
        self.agents = ScriptedNewsroom(self.quote)

    def evaluate(self, job=None):
        return evaluate(
            job or {"kind": "audit", "quote": self.quote}, self.workdir,
            fetch=self.documents, agent=self.agents,
        )

    def test_every_role_completes_and_source_is_reopened(self):
        result = self.evaluate()
        self.assertEqual("verified", result["status"], result["reason"])
        self.assertEqual(["research", "verify", "edit", "review"], self.agents.roles())
        self.assertEqual(FIRST, result["quote"]["en"])
        self.assertEqual(PUBLISHED, result["quote"]["date"])
        self.assertEqual(SHARED, result["quote"]["sharedDate"])
        self.assertGreaterEqual(self.documents.calls.count(TRANSCRIPT), 2)
        self.assertNotIn(self.agents.output["research"][0]["reason"], str(self.agents.calls[1][1]))

    def test_verifier_rejects_host_spoken_line_even_if_researcher_approved_it(self):
        self.agents.output["verify"][0].update(
            decision="conflict", checks={**all_pass(), "speaker": "fail"},
            conflictProof="Lex Fridman: What can you predict?",
        )
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])
        self.assertNotIn("edit", self.agents.roles())

    def test_machine_readable_speaker_overrules_two_agreeing_agents(self):
        page = self.documents.packets[TRANSCRIPT]
        page["segments"][1]["speaker"] = "Lex Fridman"
        page["text"] = page["text"].replace(f"{SPEAKER}: {FIRST}", f"Lex Fridman: {FIRST}")
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])

    def test_agent_agreement_cannot_invent_a_social_share(self):
        mark_inaccessible(self.documents.packets[SHARE])
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])

    def test_absent_original_text_cannot_pass_on_agent_agreement(self):
        self.quote["en"] = "This approach always works."
        self.agents.output["research"][0]["en"] = self.quote["en"]
        self.agents.output["verify"][0]["proof"] = self.quote["en"]
        result = self.evaluate()
        self.assertNotIn(result["status"], ("verified", "misquoted"))

    def test_correct_sentence_at_different_timestamp_is_not_verified_at_wrong_time(self):
        self.quote.update(seconds=130, video=VIDEO.replace("92s", "130s"))
        self.agents.output["research"][0].update(seconds=130, video=self.quote["video"])
        self.documents.packets[self.quote["video"]] = self.documents.packets[VIDEO]
        result = self.evaluate()
        if result["status"] == "verified":
            self.assertNotEqual(130, result["quote"].get("seconds"))
        else:
            self.assertNotEqual("misquoted", result["status"])

    def test_timestamp_must_belong_to_the_recording_in_the_transcript(self):
        unrelated = VIDEO.replace("Fixture1234", "Another1234")
        self.quote["video"] = unrelated
        self.agents.output["research"][0]["video"] = unrelated
        self.documents.packets[unrelated] = source(
            unrelated, "Another interview recording", "A different interview on another day.",
            author="Lex Fridman", date=PUBLISHED,
        )
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])

    def test_new_quote_from_same_interview_validates_at_its_own_segment(self):
        self.quote.update(
            id="fixture-on-publication", en=SECOND, seconds=130,
            video=VIDEO.replace("92s", "130s"), ko="측정값을 공개해야 합니다.",
        )
        self.agents = ScriptedNewsroom(self.quote)
        self.documents.packets[self.quote["video"]] = self.documents.packets[VIDEO]
        result = self.evaluate()
        self.assertEqual("verified", result["status"], result["reason"])
        self.assertEqual(SECOND, result["quote"]["en"])
        self.assertEqual(130, result["quote"]["seconds"])

    def test_social_publication_date_cannot_replace_interview_date(self):
        self.quote["date"] = SHARED
        self.agents.output["research"][0]["date"] = SHARED
        self.agents.output["verify"][0].update(
            decision="conflict", checks={**all_pass(), "date": "fail"},
            conflictProof=PUBLISHED,
        )
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])
        self.assertNotIn("edit", self.agents.roles())

    def test_access_failure_is_rechecking_not_material_misquotation(self):
        mark_inaccessible(self.documents.packets[TRANSCRIPT])
        self.agents.output["research"][0].update(
            decision="access_limited", reason="제작진 전사에서 접근 제한 화면을 받았다.",
        )
        self.agents.output["verify"][0].update(
            decision="access_limited", checks={key: "unknown" for key in all_pass()},
            proof="", reason="현재 원문을 조회할 수 없다.",
        )
        mark_inaccessible(self.documents.packets[VIDEO])
        result = self.evaluate()
        self.assertEqual("access_limited", result["status"])
        self.assertNotIn("edit", self.agents.roles())

    def test_missing_share_does_not_publish_a_new_interview_candidate(self):
        mark_inaccessible(self.documents.packets[SHARE])
        self.agents.output["verify"][0].update(
            decision="hold", checks={**all_pass(), "sharing": "unknown"},
            reason="공유된 작품과 인터뷰의 연결을 입증할 수 없다.",
        )
        issue = {
            "number": 42, "title": "얀 르쿤 인터뷰",
            "body": f"### 게시물 URL\n\n{TRANSCRIPT}\n\n### 인물\n\n얀 르쿤\n\n### 발견 경로\n\n{SHARE}",
        }
        result = self.evaluate({"kind": "candidate", "issue": issue})
        self.assertNotEqual("verified", result["status"])
        self.assertNotIn("review", self.agents.roles())

    def test_curator_post_cannot_be_swapped_for_another_share(self):
        seed = "https://www.threads.com/@aicu/post/Example123"
        issue = {"number": 29, "title": "연구자의 대담 클립",
                 "body": f"### 게시물 URL\n\n{seed}\n\n### 발견 경로\n\n{TRANSCRIPT}"}
        result = self.evaluate({"kind": "candidate", "issue": issue})
        self.assertEqual(result["status"], "hold")
        self.assertEqual(self.agents.roles(), ["research"])
        self.assertIn("공유 게시물", result["reason"])

    def test_translation_repair_preserves_modality_and_conditions(self):
        self.agents.output["edit"].insert(0, {
            "ko": "이 방법은 효과가 있습니다.", "context": CONTEXT, "topic": "세계 모델",
        })
        feedback = "probably와 if의 의미를 번역에 복원하세요."
        self.agents.output["review"].insert(0, {"decision": "revise", "reason": feedback})
        result = self.evaluate()
        self.assertEqual("verified", result["status"], result["reason"])
        self.assertEqual(["edit", "review", "edit", "review"], self.agents.roles()[-4:])
        self.assertEqual(DRAFT, result["quote"]["ko"])
        second_edit = [p for role, p in self.agents.calls if role == "edit"][1]
        self.assertIn(feedback, str(second_edit))

    def test_unresolved_translation_only_one_retry(self):
        self.agents.output["review"][0] = {"decision": "revise", "reason": "조건이 누락됐다."}
        result = self.evaluate()
        self.assertEqual("hold", result["status"])
        self.assertEqual(2, self.agents.roles().count("edit"))
        self.assertEqual(2, self.agents.roles().count("review"))

    def test_affirmative_host_attribution_in_both_audits_withdraws_original(self):
        attributed = f"Lex Fridman: {FIRST}"
        source = self.documents.packets[TRANSCRIPT]
        source["segments"][1]["speaker"] = "Lex Fridman"
        source["text"] = source["text"].replace(f"{SPEAKER}: {FIRST}", attributed)
        self.agents.output["research"][0].update(
            decision="misquoted", reason="공식 전사에서 이 문장의 화자는 인터뷰어로 명시돼 있다.",
        )
        self.agents.output["verify"][0].update(
            decision="conflict", checks={**all_pass(), "speaker": "fail"},
            conflictProof=attributed, reason="92초 답변은 렉스 프리드먼의 발화다.",
        )
        result = self.evaluate()
        self.assertEqual("misquoted", result["status"], result["reason"])

    def test_known_post_creation_date_conflicts_with_claimed_share_date(self):
        self.quote["sharedDate"] = "2024-06-20"
        self.agents.output["research"][0]["sharedDate"] = self.quote["sharedDate"]
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])

    def test_non_primary_mirror_alone_cannot_publish(self):
        self.documents.packets[TRANSCRIPT]["intermediary"] = True
        result = self.evaluate()
        self.assertNotEqual("verified", result["status"])

    def test_verified_work_reuses_roles_but_refetches_the_original(self):
        first = self.evaluate()
        before = self.agents.roles()
        fetch_count = self.documents.calls.count(TRANSCRIPT)
        again = self.evaluate()
        self.assertEqual(first["status"], again["status"])
        self.assertEqual(before, self.agents.roles())
        self.assertGreater(self.documents.calls.count(TRANSCRIPT), fetch_count)

    def test_unanchored_conflict_proof_cannot_withdraw(self):
        self.agents.output["verify"][0].update(
            decision="conflict", checks={**all_pass(), "speaker": "fail"},
            conflictProof="A speaker named here was never present.", proof="",
        )
        result = self.evaluate()
        self.assertNotIn(result["status"], ("verified", "misquoted"))


if __name__ == "__main__":
    unittest.main()
