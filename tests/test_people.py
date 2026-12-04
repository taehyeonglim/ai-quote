import unittest
from datetime import date, timedelta

from harness.analysis import InsufficientEvidence, source_passages
from harness.discovery import matching_people, search_groups
from harness.editorial import proof_problem
from scripts.people import BY_ID, PEOPLE, SIGNED_ESSAYS, personal_author, speaker_label


class PersonRegistryTests(unittest.TestCase):
    def test_all_fourteen_covered_within_any_three_days_and_eligible_daily(self):
        day = date(2026, 12, 5)
        for offset in range(len(PEOPLE)):
            visited = set()
            for i in range(3):
                groups = search_groups(day + timedelta(days=offset + i), {"profiles": {}, "seen": {}})
                self.assertEqual(set(groups[0]["people"]), set(BY_ID))
                queries = groups[-1]["queries"]
                self.assertLessEqual(len(queries), 12)
                focus = {p["id"] for p in PEOPLE
                         if any('"' + p["english"] + '"' in query for query in queries)}
                self.assertLessEqual(len(focus), 6)
                visited.update(focus)
            self.assertEqual(visited, set(BY_ID))

    def test_aliases_are_discovery_leads_and_full_names_verify_transcript_speakers(self):
        self.assertEqual(matching_people("Jen-Hsun Huang discusses GPU training."), ["jensen-huang"])
        self.assertEqual(matching_people("안드레이 카파시의 인공지능 강연"), ["andrej-karpathy"])
        self.assertEqual(matching_people("안드레이 카르파티의 인공지능 강연"), ["andrej-karpathy"])
        self.assertEqual(matching_people("Daniela Amodei discusses AI."), [])
        self.assertTrue(speaker_label("jensen-huang", "Jen-Hsun Huang"))
        self.assertFalse(speaker_label("jensen-huang", "NVIDIA"))
        self.assertFalse(speaker_label("joy-buolamwini", "Buolamwini"))
        self.assertEqual(personal_author("x", "Andrew Ng (@AndrewYNg)"), "andrew-ng")
        for institution in ["NVIDIA", "AnthropicAI", "AJLunited", "Google", "Microsoft"]:
            self.assertIsNone(personal_author("x", "@" + institution))
        for domain in ["blog.google", "microsoft.com", "anthropic.com", "nvidia.com", "mila.quebec"]:
            self.assertNotIn(domain, SIGNED_ESSAYS)

    def test_both_gates_require_verified_author_even_under_a_personal_post_url(self):
        url = "https://x.com/AndrewYNg/status/123456789"
        quote = {"person": "andrew-ng", "en": "We measured this model.", "url": url,
                 "sharedUrl": url, "dateKind": "게시일", "date": "2024-08-01", "sharedDate": "2024-08-01"}
        verification = {"decision": "pass", "reason": "통과", "proof": quote["en"],
                        "checks": {key: "pass" for key in ["speaker", "wording", "date", "sharing"]}}
        verification["checks"]["timestamp"] = "not_applicable"
        doc = {"url": url, "retrievedUrl": url, "status": "ok", "sha256": "a" * 64,
               "via": "X syndication", "text": quote["en"], "author": "Andrew Ng (@AndrewYNg)"}
        self.assertIsNone(proof_problem(quote, verification, [doc]))
        self.assertIn("quote", source_passages(quote, doc))
        for author in ["", "Andrew Ng", "DeepLearning.AI (@DeepLearningAI)"]:
            doc["author"] = author
            self.assertEqual(proof_problem(quote, verification, [doc])[0], "hold")
            with self.assertRaises(InsufficientEvidence):
                source_passages(quote, doc)
