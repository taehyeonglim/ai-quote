"""Attach independently reviewed distribution records to their canonical quote."""
from html.parser import HTMLParser
from urllib.parse import urlsplit, parse_qs

from scripts.collect import normalized
from .publish import bind, digest, PublishRejected


def post_id(url):
    target = urlsplit(normalized(url))
    host = target.hostname
    parts = target.path.strip("/").split("/")
    if host in ("threads.com", "threads.net") and len(parts) >= 2 and parts[-2] in ("post", "t"):
        return "threads:" + parts[-1]
    if host == "redd.it":
        return "reddit:" + parts[0]
    if host in ("reddit.com", "old.reddit.com") and "comments" in parts:
        return "reddit:" + parts[parts.index("comments") + 1]
    if host == "news.ycombinator.com" and target.path == "/item":
        return "hn:" + parse_qs(target.query).get("id", [""])[0]
    return target.geturl()


def attach_prior(record, previous):
    """Retain the existing routes on a fresh audit and bind its observed sidecar."""
    result = {**record, "baseEvidenceDigest": digest(previous)}
    if previous and previous.get("additionalShares"):
        result["evidence"] = {**record["evidence"], "additionalShares": previous["additionalShares"]}
    return result


def new_share(record, previous):
    """None means that the canonical URL already records this exact post."""
    original, candidate = record["duplicateOf"], record["quote"]
    if (not previous or previous.get("decision") != "verified"
            or previous.get("quoteDigest") != digest(original)):
        raise PublishRejected("기존 발언의 현재 판정과 일치하는 검증 기록을 먼저 확인해야 합니다.")
    if (original["person"] != candidate["person"]
            or normalized(original["url"]) != normalized(candidate["url"])
            or original["date"] != candidate["date"]):
        raise PublishRejected("두 인용이 같은 날짜의 같은 원자료에 속하는지 확인해야 합니다.")
    existing = previous.get("additionalShares", [])
    seen = {post_id(original["sharedUrl"])} | {post_id(route["quote"]["sharedUrl"]) for route in existing}
    if post_id(candidate["sharedUrl"]) in seen:
        return None
    # Preserve precisely what was inspected, including the publication date of this post.
    receipt, = bind([record])
    extra = {"quote": receipt["quote"], "evidence": receipt["evidence"]}
    return {"quote": original, "baseQuote": original, "baseEvidenceDigest": digest(previous),
            "addedShare": candidate["sharedUrl"],
            "evidence": {**previous, "additionalShares": [*existing, extra]}}

def page_has_shares(html, expected_urls):
    """Confirm the specific verified links are present in the public social section."""
    if not expected_urls:
        return True

    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = 0
            self.urls = set()

        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if tag == "div":
                if self.depth or "shareinfo" in attributes.get("class", "").split():
                    self.depth += 1
            if self.depth and tag == "a" and attributes.get("href"):
                self.urls.add(post_id(attributes["href"]))

        def handle_endtag(self, tag):
            if self.depth and tag == "div":
                self.depth -= 1

    page = Page()
    page.feed(html.decode("utf-8") if isinstance(html, bytes) else html)
    return all(post_id(url) in page.urls for url in expected_urls)
