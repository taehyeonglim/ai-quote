"""Read public, attributable evidence. The model never controls a browser or shell."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit, urlunsplit

MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 11000
UA = "AIQuoteArchive/1.0 (+https://github.com/taehyeonglim/ai-quote)"
TLS = ssl.create_default_context()
VOID = set(
    "area base br col embed hr img input link meta param source track wbr".split()
)
BLOCK = set("article div h1 h2 h3 li p section time tr".split())
SKIP = set("aside nav footer script noscript style svg template".split())


class Unavailable(ValueError):
    """No attributable content could be retrieved."""


def _destination(url):
    if len(url) > 3000 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise Unavailable("Invalid public URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise Unavailable("Only public web addresses are supported")
    port = 443 if parsed.scheme == "https" else 80
    if parsed.port not in (None, port):
        raise Unavailable("Nonstandard web port")
    host = parsed.hostname.encode("idna").decode("ascii")
    if host.lower().rstrip(".") == "localhost" or "%" in host:
        raise Unavailable("Non-public hostname")
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise Unavailable("No public address")
    for info in addresses:
        ip = ipaddress.ip_address(info[4][0])
        if (
            not ip.is_global
            or ip.is_multicast
            or (ip.version == 6 and (ip.sixtofour or ip.teredo))
        ):
            raise Unavailable("Non-public destination")
    return parsed, host, port, addresses


def _get(start):
    """Pin a validated IP while preserving TLS hostname verification on each hop."""
    url = start
    deadline = time.monotonic() + 18
    for _ in range(5):
        parsed, host, port, addresses = _destination(url)
        conn = (
            http.client.HTTPSConnection(host, port, timeout=6, context=TLS)
            if parsed.scheme == "https"
            else http.client.HTTPConnection(host, port, timeout=6)
        )

        def connect(_addr, timeout, source_address=None):
            error = None
            for family, kind, proto, _, addr in addresses:
                sock = socket.socket(family, kind, proto)
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Source request timed out")
                    sock.settimeout(min(timeout, remaining))
                    sock.connect(addr)
                    return sock
                except OSError as exc:
                    error = exc
                    sock.close()
            raise error or Unavailable("No reachable address")

        conn._create_connection = connect
        try:
            path = urlunsplit(
                (
                    "",
                    "",
                    quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~"),
                    parsed.query,
                    "",
                )
            )
            conn.request(
                "GET",
                path,
                headers={
                    "User-Agent": UA,
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise Unavailable("Redirect omitted its destination")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise Unavailable(f"HTTP {response.status}")
            encoding = response.getheader("Content-Encoding", "identity").lower()
            if encoding not in ("", "identity", "gzip"):
                raise Unavailable("Unsupported content encoding")
            mime = response.headers.get_content_type()
            if not (
                mime.startswith("text/")
                or "json" in mime
                or mime in ("application/xhtml+xml", "application/xml")
            ):
                raise Unavailable("Unsupported content type: " + mime)
            if int(response.getheader("Content-Length") or 0) > MAX_BYTES:
                raise Unavailable("Source exceeds size limit")
            body = bytearray()
            while len(body) <= MAX_BYTES:
                if time.monotonic() > deadline:
                    raise TimeoutError("Source request timed out")
                chunk = response.read1(min(MAX_BYTES + 1 - len(body), 65536))
                if not chunk:
                    break
                body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise Unavailable("Source exceeds size limit")
            if encoding == "gzip":
                inflater = zlib.decompressobj(zlib.MAX_WBITS | 16)
                body = inflater.decompress(body, MAX_BYTES + 1)
                if not inflater.eof or len(body) > MAX_BYTES:
                    raise Unavailable("Compressed source exceeds limit or is truncated")
            return url, bytes(body), response.headers.get_content_charset() or "utf-8"
        finally:
            conn.close()
    raise Unavailable("Redirect limit reached")


def _tidy(text):
    return " ".join(text.split())


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def nodes(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.nodes()

    def content(self, raw=False):
        if not raw and (
            self.tag in SKIP
            or "hidden" in self.attrs
            or self.attrs.get("aria-hidden") == "true"
        ):
            return ""
        parts = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                value = child.content(raw)
                parts.append(
                    (" " + value + " ")
                    if child.tag in BLOCK or child.tag == "br"
                    else value
                )
        return "".join(parts)


class Page(HTMLParser):
    def __init__(self, body):
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.stack = [self.root]
        self.feed(body)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID:
            if len(self.stack) > 170:
                raise Unavailable("HTML nesting limit reached")
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _url_links(links, base):
    result = []
    for value in links:
        if not isinstance(value, str) or not value.strip() or value.startswith("#"):
            continue
        try:
            href = urljoin(base, unescape(value))
            parsed = urlsplit(href)
            if (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and parsed.username is None
                and len(href) <= 3000
                and href not in result
            ):
                result.append(href)
        except ValueError:
            continue
    return result


def _focus(text, needle):
    text = _tidy(text)
    if len(text) <= MAX_TEXT:
        return text
    pos = text.casefold().find(_tidy(needle).casefold()) if needle else -1
    if pos >= MAX_TEXT // 2:
        start = max(0, pos - 3600)
        return text[:700] + "\n[…]\n" + text[start : start + MAX_TEXT - 750]
    return text[:MAX_TEXT]


def _segments(nodes, host):
    rows = []
    if host == "lexfridman.com":
        for node in nodes:
            if "ts-segment" not in (node.attrs.get("class") or "").split():
                continue
            fields = {}
            link = ""
            for field_node in node.nodes():
                for key in ("ts-text", "ts-name"):
                    if key in (field_node.attrs.get("class") or "").split():
                        fields[key] = _tidy(field_node.content())
                if field_node.tag == "a":
                    link = field_node.attrs.get("href") or ""
            time_value = parse_qs(urlsplit(link).query).get("t", [""])[0].rstrip("s")
            if time_value.isdigit() and fields.get("ts-text"):
                rows.append(
                    dict(
                        seconds=int(time_value),
                        speaker=fields.get("ts-name", ""),
                        text=fields["ts-text"],
                        video=link,
                    )
                )
    if host == "elonmuskarchive.org":
        for node in nodes:
            if node.tag != "script":
                continue
            data = node.content(raw=True).strip()
            if not (data.startswith("self.__next_f.push(") and "dialogue" in data):
                continue
            try:
                payload = json.JSONDecoder().raw_decode(
                    data[len("self.__next_f.push(") :]
                )[0][1]
                mark = '"dialogue":'
                start = payload.index(mark) + len(mark)
                dialogue = json.JSONDecoder().raw_decode(payload[start:])[0]
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            for turn in dialogue:
                for para in turn.get("paras", []):
                    words = para.get("words", [])
                    if isinstance(para.get("t"), (int, float)) and isinstance(
                        para.get("text"), str
                    ):
                        rows.append(
                            dict(
                                seconds=para["t"],
                                speaker=turn.get("speaker", ""),
                                text=para["text"],
                                words=[
                                    (w.get("w", ""), w.get("s"))
                                    for w in words
                                    if isinstance(w.get("s"), (int, float))
                                ],
                            )
                        )
    # Some Lex records omit the name on uninterrupted continuation paragraphs.
    last = ""
    for row in rows:
        row["speaker"] = row["speaker"] or last
        last = row["speaker"]
    return rows


def _select_segments(rows, needle, seconds):
    if not rows:
        return []
    needle = _tidy(needle).casefold()
    matches = [
        i
        for i, row in enumerate(rows)
        if needle and needle in _tidy(row["text"]).casefold()
    ]
    if matches:
        center = (
            min(matches, key=lambda i: abs(rows[i]["seconds"] - seconds))
            if seconds is not None
            else matches[0]
        )
    elif seconds is not None:
        center = min(range(len(rows)), key=lambda i: abs(rows[i]["seconds"] - seconds))
    else:
        center = 2
    result = []
    for row in rows[max(0, center - 2) : center + 4]:
        seg = {k: v for k, v in row.items() if k != "words"}
        # Word-level source timestamps can locate an excerpt inside a longer answer.
        if needle and row.get("words"):
            words = row["words"]
            normalized = _tidy(" ".join(w for w, t in words)).casefold()
            n = normalized.find(needle)
            if n >= 0:
                index = len(normalized[:n].split())
                if index < len(words):
                    seg["excerptSeconds"] = words[index][1]
        result.append(seg)
    return result


def _html(body, url, needle, seconds):
    doc = Page(body)
    nodes = list(doc.root.nodes())
    meta = {
        n.attrs.get("property") or n.attrs.get("name"): n.attrs.get("content", "")
        for n in nodes
        if n.tag == "meta"
    }

    def first(tag):
        return next((n for n in nodes if n.tag == tag), None)

    title_node = first("title")
    title = meta.get("og:title") or (_tidy(title_node.content()) if title_node else "")
    if not any(n.tag in ("article", "body", "main", "p") for n in nodes):
        raise Unavailable("Expected readable HTML page")
    article = first("article") or first("main") or first("body") or doc.root
    content = _tidy(article.content())
    wall = re.search(
        r"just a moment|attention required|access denied|verify (?:you are|you.re) human|blocked by network security",
        title,
        re.I,
    )
    if wall or len(content) < 24:
        raise Unavailable("Source returned an access screen or no readable article")
    host = urlsplit(url).hostname.removeprefix("www.")
    segments = _select_segments(_segments(nodes, host), needle, seconds)
    date_node = next(
        (
            n
            for n in article.nodes()
            if n.tag == "time" and (n.attrs.get("datetime") or _tidy(n.content()))
        ),
        None,
    )
    published = (
        (date_node.attrs.get("datetime") or _tidy(date_node.content()))
        if date_node
        else meta.get("article:published_time", "")
    )
    if not published:
        stamp = next(
            (
                n.attrs.get("data-unix-time")
                for n in nodes
                if "posthaven-formatted-date" in (n.attrs.get("class") or "").split()
            ),
            None,
        )
        if stamp and re.fullmatch(r"\d{10}", stamp):
            published = datetime.fromtimestamp(int(stamp), timezone.utc).isoformat()
    links = _url_links(
        (n.attrs.get("href") for n in article.nodes() if n.tag == "a"), url
    )
    header = [title, meta.get("author") or meta.get("article:author", ""), published]
    snippet = _focus(content, needle)
    if segments:
        snippet = "\n".join(
            f"[{r['seconds']}s] {r['speaker']}: {r['text']}" for r in segments
        )
    return dict(
        title=title,
        author=header[1],
        publishedAt=published,
        text="\n".join(filter(None, header + [snippet]))[:MAX_TEXT],
        links=links[:120],
        segments=segments,
        locator="timestamped transcript" if segments else "article text",
        intermediary=host
        in {
            "elonmuskarchive.org",
            "fxtwitter.com",
            "api.fxtwitter.com",
            "fixupx.com",
            "vxtwitter.com",
        },
    )


THREAD_HOSTS = {"threads.net", "threads.com"}
# Prefer link targets over shortened display text. Bare domain mentions reveal only
# a homepage; they do not identify a particular interview or article.
SOCIAL_TEXT_URL = re.compile(r"""https?://[^\s<>"'…]+""", re.I | re.ASCII)
BARE_DOMAIN = re.compile(
    r"(?<![a-z0-9/@_.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:ai|com|org|net|edu|io|gov)(?![a-z0-9_.-])",
    re.I | re.ASCII,
)


def _post_links(hrefs, body, base):
    result = list(hrefs)
    result.extend(m.group().rstrip(".,:;!?)]}") for m in SOCIAL_TEXT_URL.finditer(body))
    # Any manually written ASCII hostname is a lead only. Preserve sender's text.
    result.extend(
        "https://" + m.group().lower() + "/" for m in BARE_DOMAIN.finditer(body)
    )
    cleaned = []
    for link in _url_links(result, base):
        parsed = urlsplit(link)
        if parsed.hostname in {
            "l.threads.net",
            "l.threads.com",
            "l.instagram.com",
            "l.facebook.com",
        }:
            destination = parse_qs(parsed.query).get("u", [""])[0]
            if urlsplit(destination).scheme in ("https", "http"):
                link = destination
        cleaned.append(link)
    return _url_links(cleaned, base)


def _has_class(node, name):
    return name in (node.attrs.get("class") or "").split()


def _thread_identity(url):
    parts = urlsplit(url)
    if (parts.hostname or "").removeprefix("www.") in THREAD_HOSTS:
        return re.fullmatch(r"/@([A-Za-z0-9_.]+)/post/([A-Za-z0-9_-]+)/?", parts.path)
    return None


def _thread_embed(raw, url, post_id):
    page = Page(raw)
    nodes = list(page.root.nodes())
    author_node = next(
        (n for n in nodes if n.tag == "a" and _has_class(n, "HeaderLink")), None
    )
    identity = next(
        (
            m
            for n in nodes
            if n.tag == "a"
            and (m := _thread_identity(n.attrs.get("href") or ""))
            and m[2] == post_id
        ),
        None,
    )
    if (
        not identity
        or not author_node
        or _tidy(author_node.content()).lstrip("@").casefold() != identity[1].casefold()
    ):
        raise Unavailable("Threads embed returned no matching author and post")
    body_node = next((n for n in nodes if _has_class(n, "BodyTextContainer")), None)
    if not body_node or not (body := _tidy(body_node.content())):
        raise Unavailable("No attributed caption in Threads embed")
    stamp = next((_tidy(n.content()) for n in nodes if _has_class(n, "Timestamp")), "")
    # The English public embed supplies a calendar day without a time zone.
    # Do not invent an offset or promote the display time to UTC.
    date = ""
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            date = (
                datetime.strptime(stamp.rsplit("·", 1)[-1].strip(), fmt)
                .date()
                .isoformat()
            )
            break
        except ValueError:
            pass
    author = "@" + identity[1]
    title = "Threads post by " + author
    links = [n.attrs.get("href") for n in body_node.nodes() if n.tag == "a"]
    return dict(
        title=title,
        author=author,
        publishedAt=date,
        text="\n".join(filter(None, [title, date, body]))[:MAX_TEXT],
        links=_post_links(links, body, url),
        segments=[],
        locator="Threads official embed " + post_id,
        intermediary=False,
    )


def _continuation_links(nodes, author, post_id):
    """Expose same-author replies as discovery leads without folding their prose into the quote."""
    found = []
    for node in nodes:
        if node.tag != "script" or node.attrs.get("type") != "application/json":
            continue
        raw = node.content(raw=True)
        if '"thread_items"' not in raw or post_id not in raw:
            continue
        try:
            stack = [json.loads(raw)]
        except (ValueError, RecursionError):
            continue
        while stack:
            current = stack.pop()
            if isinstance(current, list):
                stack.extend(current)
            elif isinstance(current, dict):
                stack.extend(current.values())
                items = current.get("thread_items")
                if not isinstance(items, list) or not items:
                    continue
                posts = [
                    (item.get("post") or {}) for item in items if isinstance(item, dict)
                ]
                if not posts or posts[0].get("code") != post_id:
                    continue
                for post in posts[:20]:
                    if (post.get("user") or {}).get(
                        "username", ""
                    ).casefold() != author.casefold():
                        continue
                    code = post.get("code") or ""
                    if not re.fullmatch(r"[a-zA-Z0-9_-]+", code):
                        continue
                    permalink = f"https://www.threads.com/@{author}/post/{code}"
                    app = post.get("text_post_app_info") or {}
                    preview = app.get("link_preview_attachment") or {}
                    caption = (post.get("caption") or {}).get("text", "")
                    targets = _post_links([preview.get("url")], caption, permalink)
                    if targets:
                        found.extend([permalink, *targets])
    return found


def _threads(raw, url, post_id):
    page = Page(raw)
    nodes = list(page.root.nodes())
    meta = {
        n.attrs.get("property") or n.attrs.get("name"): n.attrs.get("content", "")
        for n in nodes
        if n.tag == "meta"
    }
    canonical = meta.get("og:url") or next(
        (
            n.attrs.get("href")
            for n in nodes
            if n.tag == "link" and n.attrs.get("rel") == "canonical"
        ),
        "",
    )
    match = _thread_identity(canonical)
    if not match or match[2] != post_id:
        raise Unavailable("Threads returned a different post or a login page")
    description = meta.get("og:description", "")
    # Match the actual post before consulting article links or <time>. A reply
    # rendered first in the DOM can belong to someone else.
    article = next(
        (
            n
            for n in nodes
            if n.tag == "article"
            and any(
                anchor.tag == "a"
                and (
                    identity := _thread_identity(
                        urljoin(canonical, anchor.attrs.get("href") or "")
                    )
                )
                and identity.groups() == match.groups()
                and anchor.attrs.get("href")
                for anchor in n.nodes()
            )
        ),
        None,
    )
    text = description or (_tidy(article.content()) if article else "")
    if not text or text.lower().startswith(
        ("log in to", "join threads", "see photos and videos")
    ):
        raise Unavailable("No public Threads post content")
    author = "@" + match[1]
    date = meta.get("article:published_time") or next(
        (
            n.attrs.get("datetime")
            for n in (article.nodes() if article else ())
            if n.tag == "time" and n.attrs.get("datetime")
        ),
        "",
    )
    # Keep official post links scoped to the selected article. Navigation and
    # unrelated timeline posts must never become an asserted primary source.
    scoped = (
        [n.attrs.get("href") for n in article.nodes() if n.tag == "a"]
        if article
        else []
    )
    links = _post_links([canonical, *scoped], text, url)
    links += _continuation_links(nodes, match[1], post_id)
    title = meta.get("og:title") or "Threads post by " + author
    return dict(
        title=title,
        author=author,
        publishedAt=date,
        text="\n".join(filter(None, [title, author, date, text]))[:MAX_TEXT],
        links=links[:120],
        segments=[],
        locator="Threads post " + post_id,
        intermediary=False,
    )


def _parse_json(raw):
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise Unavailable("Invalid structured document")
    return obj


def _x(raw, status_id):
    item = _parse_json(raw)
    if item.get("id_str") != status_id or not item.get("user", {}).get("screen_name"):
        raise Unavailable("X returned no matching post")
    user = item["user"]
    note = item.get("note_tweet") or {}
    body = unescape(note.get("text") or item.get("text", ""))
    author = f"{user.get('name', '')} (@{user['screen_name']})"
    article = item.get("article") or {}
    title = article.get("title", "") or "X post by " + author
    if article.get("preview_text"):
        body += "\nArticle preview: " + unescape(article["preview_text"])
    dates = item.get("created_at", "")
    links = [
        e.get("expanded_url") for e in (item.get("entities") or {}).get("urls", [])
    ]
    if note:
        links.extend(
            x.get("expanded_url") for x in (note.get("entities") or {}).get("urls", [])
        )
    entities = item.get("entities") or {}
    media_links = [entry.get("expanded_url") for entry in entities.get("media", [])]
    links.extend(media_links)
    if item.get("video"):
        body += "\n[This post includes attached video.]"
    for field in ("quoted_tweet", "parent"):
        linked_post = item.get(field) or {}
        linked_id = linked_post.get("id_str", "")
        handle = (linked_post.get("user") or {}).get("screen_name", "")
        if (
            isinstance(linked_id, str)
            and linked_id.isdigit()
            and re.fullmatch(r"[A-Za-z0-9_]+", handle)
        ):
            links.append(f"https://x.com/{handle}/status/{linked_id}")
    # t.co URLs in the caption may point back to the same media. Retain the
    # platform's expanded addresses in preference to presentation shortcuts.
    short_urls = {
        entry.get("url")
        for entries in (
            entities.get("urls", []),
            entities.get("media", []),
            (note.get("entities") or {}).get("urls", []),
        )
        for entry in entries
        if entry.get("expanded_url")
    }
    links = [
        link
        for link in _post_links(
            links, body, f"https://x.com/{user['screen_name']}/status/{status_id}"
        )
        if link not in short_urls
    ]
    result = dict(
        title=title,
        author=author,
        publishedAt=dates,
        text="\n".join([title, author, dates, body]),
        links=links,
        locator="X status " + status_id,
        segments=[],
        intermediary=False,
    )

    if (
        note.get("id")
        and not note.get("text")
        and re.fullmatch(r"[A-Za-z0-9_]+", user["screen_name"])
    ):
        # Syndication can expose the note ID with only the short reply preview.
        preview = (
            re.sub(r"^(?:@[A-Za-z0-9_]+\s+)+", "", unescape(item.get("text", "")))
            .rstrip("…")
            .strip()
        )
        if len(preview) >= 40:
            result["_longNote"] = (user["screen_name"], status_id, preview)
    return result


def _owned_x_nodes(article):
    """Skip quoted cards, nested articles, navigation and accessibility duplicates."""
    for child in article.children:
        if not isinstance(child, Node):
            continue
        if (
            child.tag in SKIP
            or child.tag in ("article", "blockquote")
            or child.attrs.get("data-testid") == "quoteTweet"
            or child.attrs.get("role") == "link"
            and child.tag != "a"
            or "hidden" in child.attrs
            or child.attrs.get("aria-hidden") == "true"
        ):
            continue
        yield child
        yield from _owned_x_nodes(child)


def _x_long_note(permalink, handle, status_id, preview, needle):
    final, raw, charset = _get(permalink)
    expected_path = f"/{handle}/status/{status_id}".casefold()

    def same_post(href):
        p = urlsplit(urljoin(permalink, href))
        return (
            p.scheme == "https"
            and p.hostname in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}
            and p.path.rstrip("/").casefold() == expected_path
        )

    if not same_post(final):
        raise Unavailable("X permalink redirected away from the requested note")
    page = Page(raw.decode(charset, errors="replace"))
    nodes = list(page.root.nodes())
    meta = {
        n.attrs.get("property") or n.attrs.get("name"): n.attrs.get("content", "")
        for n in nodes
        if n.tag == "meta"
    }
    if (
        not meta.get("og:url")
        or not same_post(meta["og:url"])
        or meta.get("twitter:creator", "").casefold() != "@" + handle.casefold()
    ):
        raise Unavailable("X permalink does not identify the matching note and author")
    bodies = []
    for article in (n for n in nodes if n.tag == "article"):
        owned = list(_owned_x_nodes(article))
        links = [n for n in owned if n.tag == "a" and n.attrs.get("href")]
        if not any(same_post(n.attrs["href"]) for n in links):
            continue
        if not any(
            n.content().strip().casefold() == "@" + handle.casefold()
            and urlsplit(urljoin(permalink, n.attrs["href"]))
            .path.rstrip("/")
            .casefold()
            == "/" + handle.casefold()
            for n in links
        ):
            continue
        for n in owned:
            if not (
                n.attrs.get("data-testid") == "tweetText"
                or (
                    n.attrs.get("dir") == "auto"
                    and n.attrs.get("lang")
                    and _has_class(n, "whitespace-pre-wrap")
                )
            ):
                continue
            # A plain tweet-text container may contain inline links but never another post's card.
            if any(
                desc.tag in ("article", "blockquote")
                or desc.attrs.get("data-testid") == "quoteTweet"
                or desc.attrs.get("role") == "link"
                and desc.tag != "a"
                for desc in n.nodes()
            ):
                continue
            value = n.content().strip()
            prefix = _tidy(preview)
            if _tidy(value).startswith(prefix) and len(_tidy(value)) > len(prefix):
                bodies.append((value, n))
    if len(bodies) != 1:
        raise Unavailable("X page contains no unique matching full post text")
    text, node = bodies[0]
    links = _post_links(
        [n.attrs.get("href") for n in node.nodes() if n.tag == "a"], text, permalink
    )
    return final, raw, text if len(text) <= MAX_TEXT else _focus(text, needle), links


def _oembed(raw, url, provider):
    item = _parse_json(raw)
    if not item.get("html") or not item.get("author_name"):
        raise Unavailable("Embed returned no attributable record")
    author = item["author_name"]
    nodes = list(Page(item["html"]).root.nodes())
    body = next((n for n in nodes if n.tag == "blockquote"), None)
    text = _tidy(body.content()) if body else ""
    links = _url_links((n.attrs.get("href") for n in nodes if n.tag == "a"), url)
    date = ""
    if provider == "X":
        # X resolves a post by ID even when the submitted handle is wrong.
        # Bind its returned profile to the canonical status, never the input name.
        profile = r"https://(?:www\.)?(?:x|twitter)\.com/([a-zA-Z0-9_]{1,15})"
        account = re.fullmatch(profile + r"/?", item.get("author_url") or "")
        post = re.fullmatch(profile + r"/status/([0-9]+)/?", item.get("url") or "")
        requested = re.search(r"/status/([0-9]+)(?:/|$)", urlsplit(url).path)
        if (not account or not post or not requested or post[2] != requested[1]
                or account[1].casefold() != post[1].casefold()):
            raise Unavailable("X embed profile or post ID mismatch")
        author = f"{author} (@{account[1]})"
        for n in nodes:
            if n.tag == "a" and re.fullmatch(
                r"[A-Za-z]+ \d{1,2}, \d{4}", _tidy(n.content())
            ):
                date = (
                    datetime.strptime(_tidy(n.content()), "%B %d, %Y")
                    .date()
                    .isoformat()
                )
    return dict(
        title=unescape(item.get("title", "") or ""),
        author=author,
        text=text,
        publishedAt=date,
        links=links,
        locator=provider + " official embed",
        segments=[],
        intermediary=False,
    )


def _reddit_embed(raw, post_id):
    page = Page(raw)
    nodes = list(page.root.nodes())
    title_node = next((n for n in nodes if n.attrs.get("id") == "embed-title"), None)
    if title_node is None or f"/comments/{post_id}/" not in (
        title_node.attrs.get("href") or ""
    ):
        raise Unavailable("Reddit embed has no matching submission")
    title = _tidy(title_node.content())
    author = next(
        (
            _tidy(n.content())
            for n in nodes
            if n.tag == "a" and "/user/" in (n.attrs.get("href") or "")
        ),
        "",
    )
    date = next(
        (
            n.attrs["ts"]
            for n in nodes
            if n.tag == "faceplate-timeago" and n.attrs.get("ts")
        ),
        "",
    )
    links = [n.attrs.get("href") for n in nodes if n.tag == "a"]
    target = ""
    for node in nodes:
        encoded = node.attrs.get("data-faceplate-tracking-context")
        if encoded:
            post = json.loads(encoded).get("post", {})
            if post.get("id") == "t3_" + post_id:
                target = post.get("url") or ""
                break
    base = "https://www.reddit.com"
    return dict(
        title=title,
        author=author,
        publishedAt=date,
        links=_url_links([target, *links], base),
        text="\n".join(
            filter(
                None, [title, author, date, target, _tidy(page.root.content())[:5500]]
            )
        ),
        locator="Reddit embedded submission " + post_id,
        segments=[],
        intermediary=False,
    )


def _reddit_json(raw, post_id):
    parsed = json.loads(raw)
    item = parsed[0]["data"]["children"][0]["data"]
    if item.get("id") != post_id:
        raise Unavailable("Reddit returned a different post")
    date = datetime.fromtimestamp(item["created_utc"], timezone.utc).isoformat()
    return dict(
        title=item["title"],
        author=item.get("author", ""),
        publishedAt=date,
        text="\n".join([item["title"], date, item.get("selftext", "")]),
        links=[
            item.get("url"),
            *(re.findall(r"https?://[^\s<>\])]+", item.get("selftext", ""))),
        ],
        locator="Reddit submission " + post_id,
        segments=[],
        intermediary=False,
    )


def _hn(raw, post_id):
    item = _parse_json(raw)
    if str(item.get("id")) != post_id or item.get("deleted") or item.get("dead"):
        raise Unavailable("HN returned no active matching item")
    body = Page(item.get("text", "")).root
    date = datetime.fromtimestamp(item["time"], timezone.utc).isoformat()
    links = [
        item.get("url"),
        *(n.attrs.get("href") for n in body.nodes() if n.tag == "a"),
    ]
    return dict(
        title=item.get("title", ""),
        author=item.get("by", ""),
        publishedAt=date,
        text="\n".join(
            filter(None, [item.get("title"), date, body.content(), item.get("url")])
        ),
        links=links,
        locator="Hacker News item " + post_id,
        segments=[],
        intermediary=False,
    )


def _youtube_watch(raw, video_id):
    # Restrict evidence to the video head and its own channel, never viewer comments.
    head = raw.partition("</head>")[0]
    nodes = list(Page(head).root.nodes())
    meta = {
        (
            n.attrs.get("property") or n.attrs.get("itemprop") or n.attrs.get("name")
        ): n.attrs.get("content", "")
        for n in nodes
        if n.tag == "meta"
    }
    canonical = next(
        (
            n.attrs.get("href", "")
            for n in nodes
            if n.tag == "link" and n.attrs.get("rel") == "canonical"
        ),
        "",
    )
    if (
        parse_qs(urlsplit(canonical).query).get("v") != [video_id]
        or not meta.get("og:title")
        or not meta.get("datePublished")
    ):
        raise Unavailable("Watch page has no matching published video metadata")
    match = re.search(r'"ownerChannelName":("(?:[^"\\]|\\.)*")', raw)
    author = json.loads(match[1]) if match else ""
    date = meta["datePublished"]
    title = meta["og:title"]
    return dict(
        title=title,
        author=author,
        publishedAt=date,
        text="\n".join(filter(None, [title, author, "Video published: " + date])),
        links=[canonical],
        locator="YouTube video metadata; no transcript or timestamp verification",
        segments=[],
        intermediary=False,
    )


def _youtube(raw):
    item = _parse_json(raw)
    if item.get("type") != "video" or not item.get("title"):
        raise Unavailable("YouTube returned no video")
    return dict(
        title=item["title"],
        author=item.get("author_name", ""),
        publishedAt="",
        text=item["title"] + "\nVideo channel: " + item.get("author_name", ""),
        links=[item.get("author_url")],
        locator="YouTube metadata only; no verified timestamp or transcript",
        segments=[],
        intermediary=False,
    )


def _requests(url, needle, seconds):
    p = urlsplit(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    if host in ("x.com", "twitter.com", "mobile.twitter.com") and (
        m := re.fullmatch(r"/[A-Za-z0-9_]+/status/(\d+)(?:/.*)?", p.path)
    ):
        id = m[1]
        yield (
            "https://cdn.syndication.twimg.com/tweet-result?"
            + urlencode(dict(id=id, token=1, lang="en")),
            "X syndication",
            lambda s, u: _x(s, id),
        )
        yield (
            "https://publish.twitter.com/oembed?" + urlencode({"url": url}),
            "X oEmbed",
            lambda s, u: _oembed(s, url, "X"),
        )
        return
    if (
        host == "news.ycombinator.com"
        and p.path == "/item"
        and (id := parse_qs(p.query).get("id", [""])[0]).isdigit()
    ):
        yield (
            "https://hacker-news.firebaseio.com/v0/item/" + id + ".json",
            "HN Firebase",
            lambda s, u: _hn(s, id),
        )
        return
    if host in THREAD_HOSTS and (
        m := re.fullmatch(r"/(?:@[^/]+/post|t)/([a-zA-Z0-9_-]+)/?", p.path)
    ):
        post_id = m[1]
        yield url, "Threads post", lambda s, u: _threads(s, u, post_id)
        embed = urlunsplit(
            ("https", "www.threads.com", p.path.rstrip("/") + "/embed", "", "")
        )
        yield embed, "Threads official embed", lambda s, u: _thread_embed(s, u, post_id)
        return
    if host == "reddit.com" and (
        m := re.search(r"/comments/([a-z0-9]+)(?:/|$)", p.path)
    ):
        id = m[1]
        yield (
            "https://www.reddit.com/comments/" + id + ".json?limit=1&raw_json=1",
            "Reddit JSON",
            lambda s, u: _reddit_json(s, id),
        )
        yield (
            "https://embed.reddit.com" + p.path,
            "Reddit embedded post",
            lambda s, u: _reddit_embed(s, id),
        )
        yield (
            "https://www.reddit.com/oembed?" + urlencode({"url": url}),
            "Reddit oEmbed",
            lambda s, u: _oembed(s, url, "Reddit"),
        )
        return
    if host in ("youtube.com", "youtu.be", "m.youtube.com"):
        video = (
            p.path.strip("/")
            if host == "youtu.be"
            else parse_qs(p.query).get("v", [""])[0]
        )
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
            yield (
                "https://www.youtube.com/watch?" + urlencode({"v": video}),
                "YouTube watch metadata",
                lambda s, u: _youtube_watch(s, video),
            )
        yield (
            "https://www.youtube.com/oembed?"
            + urlencode({"url": url, "format": "json"}),
            "YouTube oEmbed",
            lambda s, u: _youtube(s),
        )
        return
    yield url, "HTML", lambda s, u: _html(s, u, needle, seconds)


def fetch_source(url, *, needle="", seconds=None):
    """Return textual evidence separately from access outcomes; never synthesize source text."""
    result = dict(
        url=url,
        retrievedUrl="",
        via="",
        status="inaccessible",
        reason="",
        title="",
        author="",
        publishedAt="",
        text="",
        links=[],
        segments=[],
        sha256="",
        fetchedAt=datetime.now(timezone.utc).isoformat(),
        intermediary=False,
        locator="",
    )
    errors = []
    first_post = None
    try:
        _destination(url)
        for target, via, parse in _requests(url, needle, seconds):
            result.update(via=via, retrievedUrl=target)
            try:
                final, body, charset = _get(target)
                parsed = parse(body.decode(charset, errors="replace"), final)
                if note := parsed.pop("_longNote", None):
                    handle, status_id, preview = note
                    permalink = f"https://x.com/{handle}/status/{status_id}"
                    try:
                        page_url, page_bytes, text, links = _x_long_note(
                            permalink, handle, status_id, preview, needle
                        )
                    except (
                        ValueError,
                        LookupError,
                        OSError,
                        http.client.HTTPException,
                        zlib.error,
                    ):
                        pass  # The original official preview remains independently valid.
                    else:
                        final, body = page_url, page_bytes
                        parsed.update(
                            text=text,
                            links=parsed["links"] + links,
                            locator="X full note " + status_id,
                        )
                        result["via"] = "X syndication + official permalink"
                parsed["links"] = _url_links(parsed["links"], url)[:120]
                if not parsed["text"].strip():
                    raise Unavailable("Empty source text")
                result.update(
                    parsed,
                    retrievedUrl=final,
                    status="ok",
                    reason="",
                    sha256=hashlib.sha256(body).hexdigest(),
                )
                if via == "Threads post" and not result["publishedAt"]:
                    # The full post may expose only OpenGraph text. The separate
                    # official embed supplies its date; retain scope-bound links.
                    first_post = dict(result)
                    continue
                if (
                    via == "Threads official embed"
                    and first_post
                    and result["author"].casefold() == first_post["author"].casefold()
                ):
                    result["links"] = _url_links(
                        result["links"] + first_post["links"], url
                    )[:120]
                return result
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                OSError,
                http.client.HTTPException,
                LookupError,
                zlib.error,
            ) as err:
                errors.append(via + ": " + str(err)[:200])
    except (ValueError, OSError, TypeError) as err:
        errors.append(str(err)[:200])
    if first_post:
        return first_post
    result["reason"] = "; ".join(errors) or "Unavailable source"
    return result
