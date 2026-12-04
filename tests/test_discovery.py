import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from scripts.people import BY_ID
from harness.discovery import (
    SEED_PROFILES,
    acknowledge_leads,
    confirm_account,
    discover,
    identity,
    load_registry,
    post_anchors,
    post_key,
    search_groups,
    search_roundups,
    search_x_accounts,
    attributed_people,
)

A = "https://x.com/tsarnick/status/1882525450955886818"
B = "https://www.threads.com/@choi.openai/post/Dfbz0oXiQly"
C = "https://x.com/interviewdesk/status/2000000000000000001"
ROUND = "https://public.example/roundup"
DAY = date(2026, 12, 4)


def candidate(url, evidence=""):
    return {
        "postUrl": url,
        "evidencePage": evidence,
        "originUrls": [],
        "summary": "인터뷰 공유",
        "speakerIds": ["demis-hassabis"],
    }


def result(posts, pages=()):
    return {
        "status": "ok" if posts or pages else "empty",
        "queries": ["query"],
        "note": "",
        "posts": posts,
        "pages": list(pages),
    }


def doc(url, author, text, links=(), status="ok", name=""):
    return {
        "status": status,
        "reason": "blocked" if status != "ok" else "",
        "title": name,
        "text": text,
        "author": author,
        "url": url,
        "links": links,
        "publishedAt": "2026-11-30",
        "intermediary": False,
    }


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.lookup = {
            A: doc(
                A,
                "Tsarathustra (@tsarnick)",
                "Demis Hassabis says AGI could reason about science.",
            ),
            B: doc(
                B,
                "@choi.openai",
                "새 AI 제품을 출시했습니다. 나만의 캐릭터를 만들어 보세요.",
            ),
            C: doc(
                C,
                "@interviewdesk",
                "Geoffrey Hinton discusses AI safety in an interview.",
            ),
            ROUND: doc(
                ROUND,
                "news",
                "AI roundup: unrelated paragraphs and many different speakers.",
                [A, B, C],
            ),
        }

    def scan(self, agent, roundup=None):
        return discover(
            self.state,
            dry_run=True,
            as_of=DAY,
            agent=agent,
            fetch=lambda u: self.lookup.get(u, doc(u, "", "", status="inaccessible")),
            roundup=roundup,
            x_accounts=None,
        )

    def test_third_party_clip_post_vs_speaker_and_negative_product_control(self):
        data = self.scan(lambda g: result([candidate(A), candidate(B)]))
        self.assertEqual(len(data["leads"]), 1)
        lead = data["leads"][0]
        self.assertEqual(
            (lead["account"], lead["speakers"], lead["profileUrl"]),
            ("@tsarnick", ["데미스 허사비스"], SEED_PROFILES[0]),
        )
        self.assertTrue(lead["authorConfirmed"])
        self.assertEqual(lead["postedAt"], "2026-11-30")
        self.assertGreater(data["stats"]["rejected"]["unrelated"], 0)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_fake_named_x_path_and_profile_are_not_material(self):
        false = A.replace("tsarnick", "fakename")
        self.lookup[false] = self.lookup[A]
        data = self.scan(
            lambda g: result([candidate(false), candidate("https://x.com/tsarnick")])
        )
        self.assertEqual(data["leads"], [])
        self.assertGreater(data["stats"]["rejected"]["wrongAuthor"], 0)

    def test_indirect_roundup_link_and_unknown_sharer(self):
        data = self.scan(lambda g: result([], pages=[ROUND]))
        leads = {l["url"]: l for l in data["leads"]}
        self.assertEqual(set(leads), {A, C})
        self.assertIn(ROUND, leads[C]["sources"])
        self.assertEqual(leads[C]["speakers"], ["제프리 힌튼"])

    def test_multiperson_page_is_not_proof_about_unavailable_post(self):
        self.lookup[C] = doc(C, "", "", status="inaccessible")
        data = self.scan(lambda g: result([candidate(C, ROUND)]))
        self.assertEqual(data["leads"], [])
        self.assertTrue(data["stats"]["partial"])

    def test_link_local_context_can_support_a_blocked_lead(self):
        self.lookup[C] = doc(C, "", "", status="inaccessible")
        row = {
            **candidate(C, ROUND),
            "anchorText": "Geoffrey Hinton discusses AI risks.",
        }
        data = self.scan(lambda g: result([]), roundup=lambda d: result([row]))
        lead = data["leads"][0]
        self.assertEqual(lead["access"], "linked-page-only")
        self.assertFalse(lead["authorConfirmed"])
        self.assertEqual(lead["postedAt"], "")

    def test_social_writer_is_not_assumed_to_be_discussed_speaker(self):
        url = C.replace("interviewdesk", "sama")
        self.lookup[url] = doc(
            url,
            "Sam Altman (@sama)",
            "X post by Sam Altman\nSam Altman (@sama)\n"
            "Geoffrey Hinton says AI will alter healthcare.",
            name="X post by Sam Altman",
        )
        self.assertEqual(
            self.scan(lambda g: result([candidate(url)]))["leads"][0]["speakers"],
            ["제프리 힌튼"],
        )

    def test_same_post_across_link_spelling_and_runs(self):
        alias = "https://twitter.com/tsarnick/status/1882525450955886818?ref=roundup"
        self.assertEqual(post_key(alias), post_key(A))
        data = self.scan(lambda g: result([candidate(A), candidate(alias)]))
        self.assertEqual(len(data["leads"]), 1)
        acknowledge_leads(self.state, data["leads"])
        again = self.scan(lambda g: result([candidate(alias)]))
        self.assertEqual(again["leads"], [])

    def test_promotion_requires_distinct_verified_posts_for_same_handle(self):
        profile = "https://x.com/interviewdesk"
        second = C.replace("00001", "00002")
        first = confirm_account(
            self.state, profile, [C, C.replace("x.com", "twitter.com"), A]
        )
        self.assertEqual(first["distinctPosts"], 1)
        self.assertFalse(first["promoted"])
        second_result = confirm_account(self.state, profile, [C, second])
        self.assertTrue(second_result["promoted"])
        groups = search_groups(DAY, load_registry(self.state))
        self.assertIn(profile, groups[0]["profiles"])
        self.assertIn(SEED_PROFILES[1], groups[1]["profiles"])
        self.assertEqual(set(groups[0]["people"]), set(BY_ID))

    def test_failure_empty_and_partial_are_distinct(self):
        def fail(g):
            raise RuntimeError("search unavailable")

        broken = self.scan(fail)
        self.assertTrue(broken["stats"]["allFailed"])
        self.assertTrue(broken["failures"])
        empty = self.scan(lambda g: result([]))
        self.assertFalse(empty["stats"]["allFailed"])
        self.assertFalse(empty["stats"]["partial"])
        partial = self.scan(
            lambda g: fail(g) if g["platform"] == "X" else result([candidate(B)])
        )
        self.assertFalse(partial["stats"]["allFailed"])
        self.assertTrue(partial["stats"]["partial"])

    def test_x_ranked_timeline_has_observed_date_and_hn_permalink(self):
        synthetic = {
            "id_str": "1882525450955886818",
            "permalink": "/tsarnick/status/1882525450955886818",
            "user": {"screen_name": "tsarnick"},
            "created_at": "Thu Jan 23 20:26:57 +0000 2025",
            "full_text": "Demis Hassabis says AGI can help advance science.",
        }
        index = {
            "props": {
                "pageProps": {
                    "timeline": {"entries": [{"content": {"tweet": synthetic}}]}
                }
            }
        }
        dom = (
            '<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(index)
            + "</script>"
        )

        def read(url):
            payload = (
                dom
                if "/timeline-profile/" in url
                else json.dumps(
                    {
                        "hits": [
                            {
                                "objectID": "100000",
                                "url": A,
                                "title": "Demis Hassabis: AI for science",
                            }
                        ]
                    }
                )
            )
            return url, payload.encode(), "utf-8"

        snapshot = search_x_accounts(DAY, [SEED_PROFILES[0]], read=read)
        self.assertEqual(
            snapshot["timelineCoverage"][0]["latestVisiblePostDate"], "2025-01-23"
        )
        self.assertEqual(
            snapshot["timelineCoverage"][0]["windowCoverage"], "historical-or-empty"
        )
        self.assertEqual(len(snapshot["posts"]), 2)
        self.assertEqual(
            snapshot["posts"][1]["evidencePage"],
            "https://news.ycombinator.com/item?id=100000",
        )
        self.assertEqual(
            search_x_accounts(DAY, [SEED_PROFILES[0]], seen={post_key(A)}, read=read)[
                "posts"
            ],
            [],
        )

    def test_subject_is_distinguished_from_other_people_named_by_speaker(self):
        self.assertEqual(
            attributed_people(
                "Mark Zuckerberg says Sam Altman deserves credit for AI."
            ),
            [],
        )
        self.assertEqual(
            attributed_people(
                "Geoffrey Hinton says Sam Altman could invest more in AI safety."
            ),
            ["geoffrey-hinton"],
        )
        self.assertEqual(
            post_key(A), post_key(A.replace("/tsarnick/status/", "/i/web/status/"))
        )

    def test_roundup_joins_only_statement_adjacent_to_specific_link(self):
        text = f'<article><p>LeCun says AI needs world models.</p><p>출처: <a href="{A}">source</a></p><h3>Products</h3><p>No speaker.</p><p><a href="{B}">post</a></p></article>'
        pairs = dict(post_anchors(ROUND, text))
        self.assertIn("LeCun", pairs[A])
        self.assertNotIn("LeCun", pairs[B])
        sample = f"<rss><channel><item><title>오늘의 AI 흐름</title><pubDate>Mon, 23 Nov 2026 19:00:00 +0900</pubDate><link>https://pemtpemt16.github.io/roundup</link></item></channel></rss>"
        calls = []

        def read(url):
            calls.append(url)
            return url, (sample if url.endswith(".xml") else text).encode(), "utf-8"

        response = search_roundups(DAY, read=read)
        self.assertEqual([r["postUrl"] for r in response["posts"]], [A])
        self.assertEqual(len(calls), 2)
        self.assertFalse(identity("https://www.threads.com/@choi.openai"))
