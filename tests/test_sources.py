import hashlib
import json
import socket
import unittest
from unittest.mock import MagicMock, patch

from harness import sources


def public_addresses(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


class SourcesTests(unittest.TestCase):
    def test_nonpublic_address_and_schemes_rejected_before_http(self):
        cases = [
            "file:///etc/hosts",
            "https://localhost/",
            "https://user:pw@example.com",
            "https://example.com:8000/a",
            "https://127.0.0.1/",
            "http://169.254.169.254/",
            "https://[::1]/",
            "https://[ff02::1]/",
        ]
        with patch.object(sources, "_get") as transport:
            for url in cases:
                with self.subTest(url=url):
                    result = sources.fetch_source(url)
                    self.assertEqual(result["status"], "inaccessible")
                    self.assertFalse(result["text"])
        transport.assert_not_called()

    def test_redirect_rechecks_address_before_following(self):
        def resolver(host, port, **kwargs):
            if host == "redir.test":
                return public_addresses(host, port)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.100.10", 443))
            ]

        first = MagicMock()
        response = first.getresponse.return_value
        response.status = 302
        response.getheader.return_value = "https://inside.test/file"
        with (
            patch.object(socket, "getaddrinfo", side_effect=resolver),
            patch.object(
                sources.http.client, "HTTPSConnection", return_value=first
            ) as connect,
        ):
            with self.assertRaisesRegex(sources.Unavailable, "Non-public"):
                sources._get("https://redir.test/")
            self.assertEqual(connect.call_count, 1)

    def test_third_party_page_and_exact_words_with_speaker(self):
        dialogue = [
            {
                "speaker": "Speaker A",
                "paras": [
                    {
                        "t": 10.5,
                        "text": "I think that it may help.",
                        "words": [
                            {"w": "I", "s": 10.5},
                            {"w": "think", "s": 10.8},
                            {"w": "that", "s": 11},
                            {"w": "it", "s": 11.2},
                            {"w": "may", "s": 11.5},
                            {"w": "help.", "s": 12},
                        ],
                    }
                ],
            }
        ]
        data = json.dumps({"dialogue": dialogue}, separators=(",", ":"))
        raw = (
            "<title>Meeting</title><article><p>The original meeting transcript is provided here.</p><time>October 24, 2014</time></article><script>self.__next_f.push("
            + json.dumps([1, data])
            + ")</script>"
        )
        result = sources._html(
            raw, "https://elonmuskarchive.org/video/test", "it may help.", 11
        )
        self.assertTrue(result["intermediary"])
        self.assertEqual(result["segments"][0]["speaker"], "Speaker A")
        self.assertEqual(result["segments"][0]["excerptSeconds"], 11.2)
        self.assertEqual(result["publishedAt"], "October 24, 2014")

    def test_timed_transcript_preserves_speaker_and_adjacent_turn(self):
        raw = """<article><time datetime="2024-01-01">January 1</time>
        <div class="ts-segment"><span class="ts-name">Host</span><a href="https://youtube.com/watch?v=abc&amp;t=60">01:00</a><span class="ts-text">What would happen?</span></div>
        <div class="ts-segment"><span class="ts-name">Guest</span><a href="https://youtube.com/watch?v=abc&amp;t=65">01:05</a><span class="ts-text">It could happen later.</span></div></article>"""
        result = sources._html(
            raw, "https://lexfridman.com/unit-transcript/", "What would happen?", 60
        )
        self.assertEqual(
            [(r["speaker"], r["seconds"]) for r in result["segments"]],
            [("Host", 60), ("Guest", 65)],
        )
        self.assertIn("Guest: It could happen later.", result["text"])
        self.assertEqual(result["publishedAt"], "2024-01-01")

    def test_tracking_metadata_tied_to_requested_reddit_post(self):
        raw = """<a id="embed-title" href="https://www.reddit.com/r/Test/comments/abc/sample/">An interview</a>
        <faceplate-timeago ts="2024-03-07T20:01:00Z"></faceplate-timeago>
        <a href="https://www.reddit.com/user/talk/">talk</a>
        <faceplate-tracker data-faceplate-tracking-context='{"post":{"id":"t3_xyz","url":"https://wrong.example/"}}'></faceplate-tracker>
        <faceplate-tracker data-faceplate-tracking-context='{"post":{"id":"t3_abc","url":"https://example.com/interview"}}'></faceplate-tracker>"""
        result = sources._reddit_embed(raw, "abc")
        self.assertIn("https://example.com/interview", result["links"])
        self.assertNotIn("https://wrong.example/", result["links"])
        self.assertEqual(result["publishedAt"], "2024-03-07T20:01:00Z")
        with self.assertRaises(sources.Unavailable):
            sources._reddit_embed(raw, "other")

    def test_blocked_or_empty_page_is_not_a_factual_conflict(self):
        for content in [
            "<title>Attention Required!</title><article>Security check. Please sign in to view this content.</article>",
            "<title>Reddit</title><body>Reddit</body>",
        ]:
            with (
                patch.object(socket, "getaddrinfo", side_effect=public_addresses),
                patch.object(
                    sources,
                    "_get",
                    return_value=("https://example.org", content.encode(), "utf-8"),
                ),
            ):
                result = sources.fetch_source("https://example.org")
            self.assertEqual(result["status"], "inaccessible")
            self.assertEqual(result["text"], "")

    def test_x_article_evidence_is_official_preview_and_identity_matches(self):
        item = {
            "id_str": "123",
            "user": {"name": "Test User", "screen_name": "test"},
            "text": "",
            "created_at": "2026-03-25T00:00:00Z",
            "article": {
                "title": "Public essay",
                "preview_text": "A public short passage.",
            },
        }
        body = json.dumps(item).encode()
        with (
            patch.object(socket, "getaddrinfo", side_effect=public_addresses),
            patch.object(
                sources,
                "_get",
                return_value=(
                    "https://cdn.syndication.twimg.com/tweet-result?id=123",
                    body,
                    "utf-8",
                ),
            ),
        ):
            result = sources.fetch_source("https://x.com/test/status/123")
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["intermediary"])
        self.assertEqual(result["sha256"], hashlib.sha256(body).hexdigest())
        self.assertIn("Article preview: A public short passage.", result["text"])
        with self.assertRaises(sources.Unavailable):
            sources._x(body.decode(), "wrong")

    def test_youtube_metadata_cannot_verify_timed_claim(self):
        html = """<head><link rel="canonical" href="https://www.youtube.com/watch?v=12345678901">
        <meta property="og:title" content="An interview"><meta itemprop="datePublished" content="2024-03-18"></head>
        <body>Viewer comment: the speaker said this at 33:00.</body>"""
        result = sources._youtube_watch(html, "12345678901")
        self.assertEqual(result["publishedAt"], "2024-03-18")
        self.assertEqual(result["segments"], [])
        self.assertNotIn("Viewer comment", result["text"])
        with self.assertRaises(sources.Unavailable):
            sources._youtube_watch(html, "123")

    def test_html_text_ignores_navigation_scripts_hidden_and_footer(self):
        html = """<title>Speech</title><nav>Advertised quote</nav><article><p>Spoken line in this article.</p>
        <script>fake quote</script><span hidden>Hidden prose</span><footer>Terms</footer></article>"""
        result = sources._html(html, "https://example.org/page", "", None)
        self.assertIn("Spoken line in this article.", result["text"])
        for text in ["Advertised", "fake quote", "Hidden prose", "Terms"]:
            self.assertNotIn(text, result["text"])

    def test_threads_requires_canonical_identity_and_actual_post_content(self):
        url = "https://www.threads.com/@alice/post/aB12345/"
        raw = f'<meta property="og:url" content="{url}"><meta property="og:description" content="My argument about machine learning."><meta property="article:published_time" content="2025-03-01">'
        doc = sources._threads(raw, url, "aB12345")
        self.assertEqual((doc["author"], doc["publishedAt"]), ("@alice", "2025-03-01"))
        self.assertIn("My argument about machine learning.", doc["text"])
        with self.assertRaises(sources.Unavailable):
            sources._threads(raw, url, "different")
        with self.assertRaises(sources.Unavailable):
            sources._threads(
                "<title>Threads</title><body>Log in or join Threads today.</body>",
                url,
                "aB12345",
            )

    def test_mirror_never_marked_as_first_party(self):
        for domain in ["www.elonmuskarchive.org", "fxtwitter.com", "api.fxtwitter.com"]:
            meta = sources._html(
                "<article><p>This quotation appears on a third-party source.</p></article>",
                "https://" + domain + "/page",
                "",
                None,
            )
            self.assertTrue(meta["intermediary"])
