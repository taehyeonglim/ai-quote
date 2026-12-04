import unittest

from harness.analysis import InsufficientEvidence, source_passages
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


class SourcePassageTests(unittest.TestCase):
    def test_only_attributed_turns_appear_in_context(self):
        passages = source_passages(QUOTE, doc())
        self.assertEqual(set(passages), {"quote", "turn", "next"})
        self.assertEqual(passages["quote"]["text"], CLAIM)
        self.assertIn("Our trial was small.", passages["turn"]["text"])
        self.assertNotIn("Host", passages["turn"]["locator"])

    def test_unavailable_or_uncorroborated_source(self):
        for change in [{"status": "inaccessible"}, {"intermediary": True}, {"sha256": ""}]:
            with self.subTest(change=change), self.assertRaises(InsufficientEvidence):
                source_passages(QUOTE, dict(doc(), **change))
        capture = doc()
        capture["segments"][1]["speaker"] = "Host"
        with self.assertRaises(InsufficientEvidence):
            source_passages(QUOTE, capture)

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
