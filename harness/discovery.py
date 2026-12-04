"""Public-search discovery of interview clips. A discovery lead is never a verified quotation."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from .editorial import PEOPLE, SPECS, checkpoint, run_agent, safe_url
from .sources import Node, Page, _get, fetch_source

SEED_PROFILES = ("https://x.com/tsarnick", "https://www.threads.com/@choi.openai")
SPEAKERS = {p["id"]: p["name"] for p in PEOPLE}
ALIASES = {
    "elon-musk": ("Elon Musk", "Musk", "일론 머스크", "머스크", "@elonmusk"),
    "yann-lecun": ("Yann LeCun", "LeCun", "얀 르쿤", "르쿤", "르캉", "@ylecun"),
    "geoffrey-hinton": (
        "Geoffrey Hinton",
        "Hinton",
        "제프리 힌튼",
        "힌턴",
        "힌튼",
        "@geoffreyhinton",
    ),
    "sam-altman": (
        "Sam Altman",
        "Altman",
        "샘 올트먼",
        "샘 알트먼",
        "올트먼",
        "알트먼",
        "@sama",
    ),
    "fei-fei-li": (
        "Fei-Fei Li",
        "Fei Fei Li",
        "Feifei Li",
        "페이페이 리",
        "리페이페이",
        "@drfeifei",
    ),
    "demis-hassabis": (
        "Demis Hassabis",
        "Hassabis",
        "데미스 허사비스",
        "하사비스",
        "허사비스",
        "@demishassabis",
    ),
}
OWN_X = {
    "elonmusk": "elon-musk",
    "ylecun": "yann-lecun",
    "geoffreyhinton": "geoffrey-hinton",
    "sama": "sam-altman",
    "drfeifei": "fei-fei-li",
    "demishassabis": "demis-hassabis",
}
AI = re.compile(
    r"(?<![A-Za-z0-9])(ai|agi|asi|llms?|alphafold|alphago|gpt(?:-\d+)?|chatgpt|openai|deepmind|grok|artificial intelligence|machine learning|neural networks?|world models?|superintelligen\w*|language models?|deep learning|spatial intelligence|robotics)(?![A-Za-z0-9])|인공지능|딥러닝|신경망|초지능|언어\s*모델|세계\s*모델|공간\s*지능|알파고|챗지피티",
    re.I,
)
STATEMENT = re.compile(
    r"\b(interviews?|discuss\w*|says?|asks?|said|thinks?|predic\w*|explain\w*|told|argue\w*|warn\w*|believe\w*|talk\w*|podcast|clips?|keynote|convers\w*|according to|speaks?|quoted?|thoughts|video)\b|인터뷰|발언|강연|연설|대담|대화|영상|클립|팟캐스트|말했|말합|말하|설명|답했|예측|전망|밝혔|번역|주장|비판|강조|[“”「」]",
    re.I,
)
SCHEMA = json.loads((SPECS / "discover-schema.json").read_text())


def identity(url):
    """Platform identity ignores query tracking, spelling variants and the claimed X handle."""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").casefold().removeprefix("www.")
        if (
            p.scheme not in {"http", "https"}
            or p.username
            or p.password
            or p.port
            or "\\" in url
        ):
            return None
        if host in {"x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"}:
            path = (
                p.path.replace("/i/web/status/", "/i/status/", 1)
                if p.path.startswith("/i/web/status/")
                else p.path
            )
            m = re.fullmatch(
                r"/([A-Za-z0-9_]{1,15})/status/(\d{5,21})(?:/(?:video|photo)/\d+)?/?",
                path,
            )
            if m:
                return "X", m[1].lower(), m[2]
        if host in {"threads.net", "threads.com"}:
            m = re.fullmatch(
                r"/@([A-Za-z0-9_.]{1,30})/post/([A-Za-z0-9_-]{4,64})/?", p.path
            )
            if m:
                return "Threads", m[1].lower(), m[2]
            m = re.fullmatch(r"/t/([A-Za-z0-9_-]{4,64})/?", p.path)
            if m:
                return "Threads", "", m[1]
    except (ValueError, TypeError):
        return None
    return None


def profile_id(url):
    if not isinstance(url, str):
        return None
    try:
        p = urlsplit(url)
        if (
            p.scheme != "https"
            or p.username
            or p.password
            or p.port
            or p.query
            or p.fragment
        ):
            return None
        host = (p.hostname or "").lower().removeprefix("www.")
        pattern = (
            r"/([A-Za-z0-9_]{1,15})/?"
            if host in {"x.com", "twitter.com"}
            else r"/@([A-Za-z0-9_.]{1,30})/?"
        )
        m = re.fullmatch(pattern, p.path)
        if m and host in {"x.com", "twitter.com", "threads.com", "threads.net"}:
            return profile(
                "X" if host in {"x.com", "twitter.com"} else "Threads", m[1].lower()
            )
    except ValueError:
        pass
    return None


def profile(platform, handle):
    return (
        "https://x.com/" if platform == "X" else "https://www.threads.com/@"
    ) + handle


def canonical(parts):
    platform, handle, id_ = parts
    if platform == "X":
        return profile(platform, handle or "i") + "/status/" + id_
    return (
        profile(platform, handle) + "/post/" + id_
        if handle
        else "https://www.threads.com/t/" + id_
    )


def post_key(url):
    parts = identity(url)
    return f"{parts[0]}:{parts[2]}" if parts else ""


def load_registry(state_dir):
    path = Path(state_dir) / "discovery" / "registry.json"
    return (
        json.loads(path.read_text()) if path.exists() else {"profiles": {}, "seen": {}}
    )


@contextmanager
def transaction(state_dir):
    directory = Path(state_dir) / "discovery"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "registry.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_registry(state_dir)
        yield data
        checkpoint(directory / "registry.json", data)


def acknowledge_leads(state_dir, leads):
    """Record success only after the caller has durably attached each lead to a candidate."""
    with transaction(state_dir) as data:
        for lead in leads:
            key = post_key(lead["url"])
            if key:
                data["seen"][key] = datetime.now(timezone.utc).date().isoformat()
        data["seen"] = dict(list(data["seen"].items())[-5000:])


def confirm_account(state_dir, profile_url, post_urls):
    """The publisher passes only post URLs from accepted review receipts."""
    canonical_profile = profile_id(profile_url)
    if not canonical_profile:
        raise ValueError("A canonical X or Threads profile is required")
    verified = set()
    for url in post_urls:
        parts = identity(url)
        if (
            parts
            and parts[1] not in {"", "i"}
            and profile(*parts[:2]) == canonical_profile
        ):
            verified.add(post_key(url))
    with transaction(state_dir) as data:
        old = data["profiles"].get(canonical_profile, [])
        ids = sorted(set(old) | verified)
        if ids:
            data["profiles"][canonical_profile] = ids
    return {
        "profileUrl": canonical_profile,
        "distinctPosts": len(ids),
        "promoted": len(ids) >= 2,
    }


def search_groups(as_of, registry):
    """Two named accounts, newly qualified sharers and an open discovery path."""
    people = list(ALIASES)
    shift = as_of.toordinal() % len(people)
    rotation = people[shift:] + people[:shift]
    promoted = [
        p
        for p, posts in registry["profiles"].items()
        if len(set(posts)) >= 2 and profile_id(p) == p
    ]
    groups = []
    cutoff = (as_of - timedelta(days=21)).isoformat()
    for platform, seed in zip(("X", "Threads"), SEED_PROFILES):
        eligible = sorted(
            p for p in promoted if p != seed and ("x.com/" in p) == (platform == "X")
        )
        start = as_of.toordinal() % max(1, len(eligible))
        profiles = [seed, *(eligible[start:] + eligible[:start])[:3]]
        seed_handle = urlsplit(seed).path.strip("/@")
        site = "x.com" if platform == "X" else "threads.com"
        queries = [
            f"site:{site}/{urlsplit(p).path.strip('/')} (AI OR 인공지능 OR AGI) (interview OR says OR 인터뷰 OR 발언) after:{cutoff}"
            for p in profiles
        ]
        for group in (rotation[:3], rotation[3:]):
            names = " OR ".join('"' + ALIASES[k][0] + '"' for k in group)
            korean = " OR ".join('"' + SPEAKERS[k] + '"' for k in group)
            queries += [
                f'"{seed_handle}" ({names}) (interview OR says OR clip)',
                f'"{seed_handle}" ({korean}) (인터뷰 OR 발언 OR 영상)',
            ]
        groups.append(
            {
                "name": platform + " accounts",
                "platform": platform,
                "profiles": profiles,
                "queries": queries,
            }
        )
    queries = []
    for person in rotation:
        queries += [
            f'"{ALIASES[person][0]}" (AI OR AGI) (interview OR says) ("x.com" OR "threads.net" OR "threads.com")',
            f'"{SPEAKERS[person]}" (AI OR 인공지능) (인터뷰 OR 발언 OR 번역) (스레드 OR 트위터 OR 레딧 OR 뉴스레터)',
        ]
    groups.append(
        {
            "name": "Other sharers and linked reports",
            "platform": "both",
            "profiles": [],
            "queries": queries,
        }
    )
    for group in groups:
        group.update(
            asOf=as_of.isoformat(),
            recentSharesSince=cutoff,
            people={p: {"ko": SPEAKERS[p], "aliases": ALIASES[p]} for p in rotation},
            excludedPostIds=list(registry["seen"])[-70:],
        )
    return groups


def account_from_document(doc, parts):
    raw = doc.get("author", "")
    match = re.search(r"(?:^|\()@([A-Za-z0-9_.]{1,30})\)?$", raw)
    if match:
        return match[1].lower()
    for link in doc.get("links", []):
        observed = identity(link)
        if (
            observed
            and observed[0] == parts[0]
            and observed[2] == parts[2]
            and observed[1] not in {"i", ""}
        ):
            return observed[1]
    return ""


def matching_people(text):
    words = text.casefold()
    compact = re.sub(r"[\s\-·]", "", words)
    results = []
    for person, aliases in ALIASES.items():
        for name in aliases:
            if re.search(r"[가-힣]", name):
                matched = re.sub(r"\s", "", name) in compact
            else:
                matched = re.search(
                    r"(?<![\w@])" + re.escape(name.casefold()) + r"(?!\w)", words
                )
            if matched:
                results.append(person)
                break
    return results


def attributed_people(text):
    people = matching_people(text)
    quoted_verb = r"(?:says?|said|discuss(?:es)?|explain(?:s|ed)?|warn(?:s|ed)?|believe(?:s)?|think(?:s)?|argue(?:s|d)?|predict(?:s|ed)?)\b"
    attributed = [
        key
        for key in people
        if any(
            re.search(re.escape(alias) + r"\s+" + quoted_verb, text, re.I)
            for alias in ALIASES[key]
        )
    ]
    if attributed:
        return attributed
    # "Zuckerberg says Sam Altman ..." is a statement by Zuckerberg.
    first_speech = re.search(r"\b" + quoted_verb, text, re.I)
    if first_speech and not matching_people(text[: first_speech.start()]):
        return []
    return people


def search_x_accounts(as_of, profiles, seen=(), read=_get):
    """Inspect the public embeddable timeline and HN's searchable links to each account."""
    cutoff = as_of - timedelta(days=21)
    rows, failures, queries, coverage = [], [], [], []
    for url in profiles[:4]:
        handle = urlsplit(url).path.strip("/")
        embed = (
            "https://syndication.twitter.com/srv/timeline-profile/screen-name/" + handle
        )
        queries.append(embed)
        try:
            _, body, charset = read(embed)
            dom = Page(body.decode(charset, errors="replace"))
            node = next(
                (
                    n
                    for n in dom.root.nodes()
                    if n.tag == "script" and n.attrs.get("id") == "__NEXT_DATA__"
                ),
                None,
            )
            if node is None:
                raise ValueError("공개 타임라인 데이터가 없습니다.")
            entries = json.loads(node.content(raw=True))["props"]["pageProps"][
                "timeline"
            ]["entries"]
            account_rows, dates = [], []
            for entry in entries[:120]:
                tweet = entry.get("content", {}).get("tweet", {})
                if tweet.get("user", {}).get("screen_name", "").lower() != handle:
                    continue
                actual = identity(urljoin("https://x.com", tweet.get("permalink", "")))
                if not actual or actual != ("X", handle, tweet.get("id_str")):
                    continue
                pub = parsedate_to_datetime(tweet["created_at"]).date()
                dates.append(pub)
                text = tweet.get("full_text") or tweet.get("text", "")
                if post_key(canonical(actual)) in seen or not (
                    attributed_people(text)
                    and AI.search(text)
                    and STATEMENT.search(text)
                ):
                    continue
                account_rows.append(
                    (
                        pub,
                        {
                            "postUrl": canonical(actual),
                            "evidencePage": "",
                            "originUrls": [],
                            "summary": "",
                            "speakerIds": [],
                        },
                    )
                )
            newest = max(dates) if dates else None
            current = any(cutoff <= d <= as_of for d in dates)
            coverage.append(
                {
                    "profile": url,
                    "latestVisiblePostDate": newest.isoformat() if newest else "",
                    "windowCoverage": "recent-visible"
                    if current
                    else "historical-or-empty",
                    "visiblePosts": len(dates),
                }
            )
            rows.extend(
                r
                for _, r in sorted(
                    account_rows, key=lambda item: item[0], reverse=True
                )[:6]
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append({"url": embed, "reason": str(exc)[:180]})
        index = "https://hn.algolia.com/api/v1/search?" + urlencode(
            {
                "query": handle + "/status",
                "restrictSearchableAttributes": "url",
                "tags": "story",
                "hitsPerPage": 24,
            }
        )
        queries.append(index)
        try:
            _, body, _ = read(index)
            index_rows = []
            for hit in json.loads(body)["hits"]:
                parts = identity(hit.get("url", ""))
                if not (
                    parts
                    and parts[:2] == ("X", handle)
                    and str(hit.get("objectID", "")).isdigit()
                ):
                    continue
                if (
                    not attributed_people(hit.get("title", ""))
                    or post_key(canonical(parts)) in seen
                ):
                    continue
                hn = "https://news.ycombinator.com/item?id=" + str(hit["objectID"])
                index_rows.append(
                    {
                        "postUrl": canonical(parts),
                        "evidencePage": hn,
                        "originUrls": [],
                        "speakerIds": [],
                        "summary": "",
                    }
                )
            rows.extend(index_rows[:4])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append({"url": index, "reason": str(exc)[:180]})
    status = (
        "failed"
        if queries and len(failures) == len(queries)
        else ("ok" if rows else "empty")
    )
    return {
        "status": status,
        "posts": rows,
        "pages": [],
        "queries": queries,
        "accessFailures": failures,
        "note": "공개 임베드와 Hacker News에 남은 계정 게시물 링크. 과거 게시물도 발견될 수 있습니다.",
        "timelineCoverage": coverage,
    }


def http_url(value):
    return isinstance(value, str) and safe_url(value) and not urlsplit(value).fragment


def open_search(group):
    return run_agent("discover", group, schema=SCHEMA, search=True)


ROUNDUP_FEED = "https://pemtpemt16.github.io/index.xml"


def post_anchors(page_url, html):
    """Pair a link with its own paragraph or preceding sibling, never unrelated roundup text."""
    page = Page(html)
    pairs = []
    for parent in page.root.nodes():
        children = [n for n in parent.children if isinstance(n, Node)]
        for index, node in enumerate(children):
            if node.tag not in {"p", "li", "blockquote"}:
                continue
            text = " ".join(node.content().split())
            for link in node.nodes():
                if link.tag != "a":
                    continue
                url = urljoin(page_url, link.attrs.get("href", ""))
                if not identity(url):
                    continue
                context = text
                if (
                    len(text) < 100
                    and index
                    and children[index - 1].tag == "p"
                    and not any(n.tag == "a" for n in children[index - 1].nodes())
                ):
                    context = (
                        " ".join(children[index - 1].content().split()) + " " + context
                    )
                pairs.append((url, context[:850]))
    return pairs


def search_roundups(as_of, read=_get):
    """Directly inspect recent linked reports when social indexes or native profiles are sparse."""
    feed_url, body, _ = read(ROUNDUP_FEED)
    pages = []
    cutoff = as_of - timedelta(days=21)
    for item in ET.fromstring(body).findall("./channel/item"):
        url = item.findtext("link", "")
        if (
            not http_url(url)
            or urlsplit(url).hostname != urlsplit(feed_url).hostname
            or "오늘의 AI 흐름" not in item.findtext("title", "")
            or url in pages
        ):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).date()
        except (TypeError, ValueError):
            continue
        if cutoff <= published <= as_of:
            pages.append(url)
        if len(pages) == 16:
            break
    rows, failures = [], []

    def extract(url):
        final, html, encoding = read(url)
        return [
            (link, context, final)
            for link, context in post_anchors(
                final, html.decode(encoding, errors="replace")
            )
        ]

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [(u, pool.submit(extract, u)) for u in pages]
        for page, future in futures:
            try:
                for url, paragraph, source in future.result():
                    if (
                        matching_people(paragraph)
                        and STATEMENT.search(paragraph)
                        and AI.search(paragraph)
                    ):
                        rows.append(
                            {
                                "postUrl": url,
                                "evidencePage": source,
                                "anchorText": paragraph,
                                "originUrls": [],
                                "speakerIds": [],
                                "summary": "",
                            }
                        )
            except (OSError, ValueError, TimeoutError, LookupError) as exc:
                failures.append({"url": page, "reason": str(exc)[:180]})
    status = (
        "failed"
        if pages and len(failures) == len(pages)
        else ("ok" if rows else "empty")
    )
    return {
        "status": status,
        "queries": [ROUNDUP_FEED],
        "note": f"최근 라운드업 {len(pages)}건의 출처 링크 확인",
        "posts": rows[:24],
        "pages": [],
        "accessFailures": failures,
    }


def discover(
    state_dir,
    *,
    dry_run=False,
    as_of=None,
    agent=open_search,
    fetch=fetch_source,
    roundup=search_roundups,
    x_accounts=search_x_accounts,
):
    """Read-only discovery. Both modes leave GitHub writes and acknowledgement to the caller."""
    day = as_of or datetime.now(ZoneInfo("Asia/Seoul")).date()
    if isinstance(day, str):
        day = date.fromisoformat(day)
    data = load_registry(state_dir)
    groups = search_groups(day, data)
    now = datetime.now(timezone.utc).isoformat()
    outcomes, failures, diagnostics = [], [], []
    tasks = [(group, agent, (group,)) for group in groups]
    if x_accounts:
        tasks.insert(
            0,
            (
                {"name": "Public X timelines and HN links"},
                x_accounts,
                (day, groups[0]["profiles"], data["seen"]),
            ),
        )
    if roundup:
        tasks.insert(0, ({"name": "Linked Korean roundups"}, roundup, (day,)))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [(group, pool.submit(fn, *args)) for group, fn, args in tasks]
        for group, job in jobs:
            try:
                outcome = job.result()
                if outcome["status"] not in {"ok", "empty", "failed"} or not isinstance(
                    outcome["posts"], list
                ):
                    raise ValueError("invalid search response")
            except (
                RuntimeError,
                ValueError,
                OSError,
                KeyError,
                TypeError,
                ET.ParseError,
            ) as exc:
                outcome = {
                    "status": "failed",
                    "note": str(exc),
                    "queries": [],
                    "posts": [],
                    "pages": [],
                }
            status = outcome["status"]
            if not outcome.get("queries") and status != "failed":
                status = "failed"
                outcome["note"] = "검색 실행 내역이 없습니다."
            if status == "failed":
                failures.append(
                    {"group": group["name"], "reason": outcome["note"][:400]}
                )
            group_report = {
                "name": group["name"],
                "status": status,
                "queries": outcome.get("queries", [])[:14],
                "note": outcome["note"][:420],
                "found": 0,
            }
            if "timelineCoverage" in outcome:
                group_report["timelineCoverage"] = outcome["timelineCoverage"]
            diagnostics.append(group_report)
            if status != "failed":
                outcomes.append((group_report, outcome))

    cache, seen, candidates = {}, set(data["seen"]), {}
    rejected, access = Counter(), []

    def get(url):
        if url not in cache:
            cache[url] = fetch(url)
        return cache[url]

    for report, outcome in outcomes:
        from_feed = report["name"] == "Linked Korean roundups"
        deterministic = from_feed or report["name"] == "Public X timelines and HN links"
        access.extend(outcome.get("accessFailures", []) if deterministic else [])
        rows = list(outcome["posts"][: 36 if deterministic else 6])
        # Linked articles furnish exact, inspectable post links even when native search misses them.
        for page in dict.fromkeys(outcome.get("pages", [])[:3]):
            if not http_url(page) or identity(page):
                continue
            doc = get(page)
            if doc["status"] != "ok":
                access.append({"url": page, "reason": doc["reason"][:180]})
                continue
            found = [u for u in doc.get("links", []) if identity(u)]
            rows.extend(
                {
                    "postUrl": u,
                    "evidencePage": page,
                    "originUrls": [],
                    "summary": "",
                    "speakerIds": [],
                }
                for u in found[:6]
            )
        for row in rows:
            parts = identity(row.get("postUrl", ""))
            if not parts:
                rejected["nonPost"] += 1
                continue
            platform, author, post_id = parts
            key = platform + ":" + post_id
            if key in seen:
                rejected["alreadyQueued"] += 1
                continue
            raw_url = canonical(parts)
            doc = get(raw_url)
            page = row.get("evidencePage", "")
            referring = {}
            if http_url(page) and page != raw_url and not identity(page):
                indirect = get(page)
                if indirect["status"] == "ok" and any(
                    post_key(u) == key for u in indirect.get("links", [])
                ):
                    referring = indirect
            direct = doc["status"] == "ok" and not doc.get("intermediary")
            if direct:
                actual_author = account_from_document(doc, parts)
                if actual_author and author not in {"", "i", actual_author}:
                    rejected["wrongAuthor"] += 1
                    continue
                author = actual_author or author
            else:
                access.append(
                    {
                        "url": raw_url,
                        "reason": doc.get("reason", "원본 접근 제한")[:180],
                    }
                )
                if not referring:
                    rejected["unconfirmedPost"] += 1
                    continue
            # A blocked original can be queued only from observed link-local
            # evidence. Page-wide text from a multiperson roundup is ambiguous.
            if direct:
                meta = {
                    doc.get(k, "").strip() for k in ("title", "author", "publishedAt")
                }
                body = "\n".join(
                    line
                    for line in doc.get("text", "").splitlines()
                    if line.strip() not in meta
                )
            else:
                body = row.get("anchorText", "") if from_feed and referring else ""
            speakers = attributed_people(body)
            self_authored = OWN_X.get(author) if platform == "X" and direct else None
            if self_authored and not speakers:
                speakers = [self_authored]
            if (
                not speakers
                or not AI.search(body)
                or (not self_authored and not STATEMENT.search(body))
            ):
                rejected["unrelated"] += 1
                continue
            if author in {"", "i"}:
                rejected["unknownAuthor"] += 1
                continue
            authors_page = profile(platform, author)
            post_url = canonical((platform, author, post_id))
            sources = [post_url]
            if referring:
                sources.append(page)
            possible_origins = [
                u
                for u in row.get("originUrls", [])[:3]
                if http_url(u) and not identity(u)
            ]
            for origin in possible_origins:
                if origin in sources:
                    continue
                page_doc = get(origin)
                if page_doc["status"] == "ok" and set(speakers).intersection(
                    matching_people(page_doc["title"] + " " + page_doc["text"])
                ):
                    sources.append(origin)
            lead = candidates.get(key)
            if lead:
                lead["sources"] = list(dict.fromkeys(lead["sources"] + sources))
                lead["speakers"] = list(
                    dict.fromkeys(lead["speakers"] + [SPEAKERS[p] for p in speakers])
                )
                if report["name"] not in lead["foundVia"]:
                    lead["foundVia"].append(report["name"])
                continue
            posted_at = doc.get("publishedAt", "") if direct else ""
            people_ko = [SPEAKERS[p] for p in speakers]
            label = row.get("summary", "").strip().replace("\n", " ")[:135]
            title = f"{platform} @{author} · {', '.join(people_ko)}" + (
                " · " + label if label else " 발언 공유 자료"
            )
            candidates[key] = {
                "url": post_url,
                "title": title,
                "speakers": people_ko,
                "sources": sources,
                "platform": platform,
                "account": "@" + author,
                "profileUrl": authors_page,
                "postId": post_id,
                "postedAt": posted_at,
                "foundVia": [report["name"]],
                "access": "post" if direct else "linked-page-only",
                "authorConfirmed": bool(direct and actual_author),
            }
            report["found"] += 1
    leads = list(candidates.values())
    return {
        "searchedAt": now,
        "leads": leads,
        "failures": failures,
        "stats": {
            "groups": diagnostics,
            "allFailed": len(failures) == len(tasks),
            "partial": bool(failures or access),
            "found": len(leads),
            "rejected": dict(rejected),
            "accessFailures": access,
            "fetches": len(cache),
        },
        "dryRun": dry_run,
    }
