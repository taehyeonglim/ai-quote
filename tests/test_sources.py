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

    def test_x_embed_binds_author_to_returned_profile_and_requested_status(self):
        url = "https://twitter.com/i/status/123"
        item = {
            "author_name": "Sam Altman",
            "author_url": "https://x.com/sama",
            "url": "https://x.com/Sama/status/123",
            "html": '<blockquote><p>Example</p>— Sam Altman (@sama) '
                    '<a href="https://x.com/sama/status/123">June 4, 2026</a></blockquote>',
        }
        result = sources._oembed(json.dumps(item), url, "X")
        self.assertEqual(result["author"], "Sam Altman (@sama)")
        self.assertEqual(result["publishedAt"], "2026-06-04")

        for change in (
            {"author_url": ""},
            {"author_url": "https://example.org/sama"},
            {"author_url": "https://x.com/other"},
            {"url": "https://x.com/sama/status/1234"},
            {"url": "https://example.org/sama/status/123"},
        ):
            with self.subTest(change=change), self.assertRaises(sources.Unavailable):
                sources._oembed(json.dumps(item | change), url, "X")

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

    def test_threads_embed_completes_date_and_scopes_links_to_author(self):
        url = "https://www.threads.com/@abc/post/sample"
        html = f'<meta property="og:url" content="{url}"><meta property="og:description" content="An article link https://publisher.org/full"><article><a href="/@b/post/other">Comment</a><time datetime="2000-01-01"></time><a href="https://wrong.com">wrong</a></article>'
        embed = f'<a href="{url}?xmt=abc">Post</a><a class="HeaderLink" href="https://www.threads.com/@abc">abc</a><span class="Timestamp">1:00 AM · Nov 7, 2026</span><span class="BodyTextContainer">Report at Research.ai <a href="https://l.threads.net/?u=https%3A%2F%2Fpublisher.org%2Finterview">interview</a></span>'
        with (
            patch.object(socket, "getaddrinfo", side_effect=public_addresses),
            patch.object(
                sources,
                "_get",
                side_effect=[
                    (url, html.encode(), "utf-8"),
                    (url + "/embed", embed.encode(), "utf-8"),
                ],
            ),
        ):
            result = sources.fetch_source(url)
        self.assertEqual(
            (result["publishedAt"], result["author"], result["via"]),
            ("2026-11-07", "@abc", "Threads official embed"),
        )
        self.assertIn("https://publisher.org/interview", result["links"])
        self.assertIn("https://publisher.org/full", result["links"])
        self.assertIn("https://research.ai/", result["links"])
        self.assertNotIn("https://wrong.com", result["links"])

    def test_threads_returns_accessible_original_when_embed_down(self):
        url = "https://www.threads.com/@abc/post/sample"
        html = f'<meta property="og:url" content="{url}"><meta property="og:description" content="Accessible caption.">'
        with (
            patch.object(socket, "getaddrinfo", side_effect=public_addresses),
            patch.object(
                sources,
                "_get",
                side_effect=[
                    (url, html.encode(), "utf-8"),
                    sources.Unavailable("HTTP 404"),
                ],
            ),
        ):
            result = sources.fetch_source(url)
        self.assertEqual(
            (result["status"], result["retrievedUrl"], result["publishedAt"]),
            ("ok", url, ""),
        )

    def test_threads_discovers_same_author_continuation_without_misattribution(self):
        def post(code, name, text):
            return {
                "post": {
                    "code": code,
                    "user": {"username": name},
                    "caption": {"text": text},
                }
            }

        data = {
            "thread_items": [
                post("main", "abc", "Intro"),
                post("reply", "abc", "See https://publisher.org/full"),
                post("other", "other", "See https://noise.com/x"),
            ]
        }
        page = f'<meta property="og:url" content="https://www.threads.com/@abc/post/main"><meta property="og:description" content="First post."><script type="application/json">{json.dumps(data)}</script>'
        result = sources._threads(
            page, "https://www.threads.com/@abc/post/main", "main"
        )
        self.assertIn("https://www.threads.com/@abc/post/reply", result["links"])
        self.assertIn("https://publisher.org/full", result["links"])
        self.assertNotIn("https://noise.com/x", result["links"])
        self.assertNotIn("publisher.org", result["text"])

    def test_x_keeps_real_media_address_and_quoted_post_out_of_main_text(self):
        raw = json.dumps(
            {
                "id_str": "123",
                "user": {"name": "Sharer", "screen_name": "sharer"},
                "text": "Watch https://t.co/vid",
                "created_at": "2024-01-01T00:00:00Z",
                "entities": {
                    "media": [
                        {
                            "url": "https://t.co/vid",
                            "expanded_url": "https://x.com/sharer/status/123/video/1",
                        }
                    ]
                },
                "quoted_tweet": {
                    "id_str": "234",
                    "user": {"screen_name": "guest"},
                    "text": "Different sentence.",
                },
            }
        )
        result = sources._x(raw, "123")
        self.assertIn("https://x.com/sharer/status/123/video/1", result["links"])
        self.assertIn("https://x.com/guest/status/234", result["links"])
        self.assertNotIn("https://t.co/vid", result["links"])
        self.assertNotIn("Different sentence.", result["text"])

    def test_x_long_note_requires_own_status_author_and_visible_post_text(self):
        url = "https://x.com/author/status/123"
        preview = "The directly attributed first paragraph introduces this long policy statement."
        quote = "Only the author wrote this sentence."
        post = {
            "id_str": "123",
            "user": {"name": "Author", "screen_name": "author"},
            "text": "@someone " + preview,
            "note_tweet": {"id": "note-id"},
            "created_at": "2025-01-02T00:00:00Z",
        }
        api = "https://cdn.syndication.twimg.com/tweet-result?id=123"
        payload = json.dumps(post).encode()

        def article(text, post_id, author):
            return f'<article><a href="/{author}">@{author}</a><a href="/{author}/status/{post_id}">Date</a><div lang="en" dir="auto" class="whitespace-pre-wrap">{text}</div></article>'

        page = (
            f'<meta property="og:url" content="{url}"><meta name="twitter:creator" content="@author">'
            '<meta property="og:description" content="Metadata-only misattribution.">'
            + article("Other speaker's quote.", "456", "other")
            + article(preview + " " + quote, "123", "author")
            + "<script>Untrusted hydration content.</script>"
        )
        invalid_pages = [
            (url, page.replace('content="@author"', 'content="@wrong"')),
            (
                url,
                page.replace(
                    f'content="{url}"', 'content="https://x.com/other/status/456"'
                ),
            ),
            ("https://other.example/status/123", page),
            (
                url,
                page.replace("The directly attributed", "Someone else has a different"),
            ),
            (url, page.replace(quote, "<blockquote>" + quote + "</blockquote>")),
            (
                url,
                page.replace('href="/author/status/123"', 'href="/author/status/999"'),
            ),
        ]

        def load(endpoint, doc):
            with (
                patch.object(socket, "getaddrinfo", side_effect=public_addresses),
                patch.object(
                    sources,
                    "_get",
                    side_effect=[
                        (api, payload, "utf-8"),
                        (endpoint, doc.encode(), "utf-8"),
                    ],
                ),
            ):
                return sources.fetch_source(url, needle=quote)

        result = load(url, page)
        self.assertEqual(result["text"], preview + " " + quote)
        self.assertEqual(result["via"], "X syndication + official permalink")
        self.assertEqual(result["retrievedUrl"], url)
        self.assertEqual(result["author"], "Author (@author)")
        self.assertEqual(result["publishedAt"], post["created_at"])
        self.assertEqual(result["sha256"], hashlib.sha256(page.encode()).hexdigest())
        for endpoint, doc in invalid_pages:
            with self.subTest(endpoint=endpoint, doc=doc[-100:]):
                result = load(endpoint, doc)
                self.assertEqual(result["via"], "X syndication")
                self.assertEqual(result["retrievedUrl"], api)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["sha256"], hashlib.sha256(payload).hexdigest())
                self.assertIn(preview, result["text"])
                self.assertNotIn(quote, result["text"])

    def test_x_does_not_fetch_a_second_page_for_short_posts_or_full_notes(self):
        api = "https://cdn.syndication.twimg.com/tweet-result?id=123"
        for note, expected in [
            ({}, "Short post"),
            ({"id": "note", "text": "Available full note"}, "Available full note"),
        ]:
            packet = dict(
                id_str="123",
                user={"screen_name": "author"},
                text="Short post",
                note_tweet=note,
            )
            with (
                patch.object(socket, "getaddrinfo", side_effect=public_addresses),
                patch.object(
                    sources,
                    "_get",
                    return_value=(api, json.dumps(packet).encode(), "utf-8"),
                ) as http,
            ):
                self.assertIn(
                    expected,
                    sources.fetch_source("https://x.com/author/status/123")["text"],
                )
                http.assert_called_once()
