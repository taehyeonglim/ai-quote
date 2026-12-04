"""Find the attributed quote and same-speaker context for independent map readings."""

import re
from urllib.parse import urlsplit

from scripts.people import PEOPLE, SIGNED_ESSAYS, personal_author, social_platform, speaker_label

from .editorial import safe_url

PEOPLE_BY_ID = {p["id"]: p["english"] for p in PEOPLE}
MARKS = str.maketrans("’‘“”", "''\"\"")
DIGEST = re.compile(r"^[a-f0-9]{64}$")


class InsufficientEvidence(ValueError):
    pass


def flat(text):
    return " ".join(text.split())


def locate(needle, body, *, allow_typography=False):
    """Find one contiguous range using word boundaries. The published spelling comes from body."""
    if not needle or not body:
        return None
    source, query = body, needle
    flags = 0
    if allow_typography:
        source, query = body.translate(MARKS), needle.translate(MARKS)
        flags = re.IGNORECASE
    left = r"(?<!\w)" if re.match(r"\w", query[0]) else ""
    right = r"(?!\w)" if re.match(r"\w", query[-1]) else ""
    m = re.search(left + re.escape(query) + right, source, flags)
    return m.span() if m else None


def centered(text, span, side=65):
    start, end = span
    before = text[:start].split()
    after = text[end:].split()
    # Select by word boundaries; preserve spaces exactly where the source has them.
    left = 0 if len(before) <= side else text.rfind(" ".join(before[-side:]), 0, start)
    right = (
        len(text)
        if len(after) <= side
        else text.find(" ".join(after[:side]), end) + len(" ".join(after[:side]))
    )
    return text[max(0, left) : right].strip()


def source_passages(quote, doc):
    if (
        doc.get("status") != "ok"
        or doc.get("intermediary")
        or not DIGEST.match(doc.get("sha256", ""))
    ):
        raise InsufficientEvidence("발행 주체의 원문을 다시 읽을 수 없습니다.")
    if doc["url"] != quote["url"] or not safe_url(doc.get("retrievedUrl", "")):
        raise InsufficientEvidence("등록된 출처에 대응하는 원문을 확인할 수 없습니다.")
    author, original = PEOPLE_BY_ID[quote["person"]], flat(quote["en"])
    segments = doc.get("segments", [])
    if segments:
        matches = [
            (i, s)
            for i, s in enumerate(segments)
            if locate(original, flat(s.get("text", "")), allow_typography=True)
        ]
        matches = [
            (i, s)
            for i, s in matches
            if speaker_label(quote["person"], s.get("speaker", ""))
        ]
        if not matches:
            raise InsufficientEvidence(
                "원문 전사에서 같은 화자의 발화 구간을 확인할 수 없습니다."
            )
        idx, segment = min(
            matches,
            key=lambda pair: abs(
                pair[1]["seconds"] - quote.get("seconds", pair[1]["seconds"])
            ),
        )
        text = flat(segment["text"])
        location = f"{author} · {segment['seconds']:g}초 발화"
        span = locate(original, text, allow_typography=True)
        passages = {"quote": {"text": text[slice(*span)], "locator": location}}
        passages["turn"] = {"text": centered(text, span), "locator": location}
        for offset, key in [(-1, "previous"), (1, "next")]:
            adjacent = idx + offset
            if (
                0 <= adjacent < len(segments)
                and speaker_label(quote["person"], segments[adjacent].get("speaker", ""))
            ):
                other = segments[adjacent]
                words = flat(other["text"]).split()
                passages[key] = {
                    "text": " ".join(words[-60:] if offset < 0 else words[:60]),
                    "locator": f"{author} · {other['seconds']:g}초 발화",
                }
        return passages
    metadata = {flat(doc.get(k, "")) for k in ("title", "author", "publishedAt")}
    lines = []
    for line in doc.get("text", "").splitlines():
        line = flat(line)
        if not line or line in metadata or line.startswith("[This post includes "):
            continue
        lines.append(line.removeprefix("Article preview: "))
    text = flat(" ".join(lines))
    span = locate(original, text, allow_typography=True)
    if not span:
        raise InsufficientEvidence(
            "재조회한 원문 본문에서 등록된 영어 발췌를 연속 구절로 찾지 못했습니다."
        )
    location = doc.get("locator") or "원문 발췌 구간"
    passages = {"quote": {"text": text[slice(*span)], "locator": location}}
    host = urlsplit(quote["url"]).hostname.removeprefix("www.")
    signed = SIGNED_ESSAYS.get(host) == quote["person"]
    platform = social_platform(quote["url"])
    if platform:
        if personal_author(platform, doc.get("author", "")) != quote["person"]:
            raise InsufficientEvidence(
                "원문 소셜 계정이 등록된 화자의 개인 계정인지 확인할 수 없습니다."
            )
        signed = bool(
            doc.get("via") in {"X syndication", "X syndication + official permalink", "Threads post", "Threads official embed"}
            and not any(
                "Article preview:" in line for line in doc.get("text", "").splitlines()
            )
        )
    # General news stories and licensed speech reproductions can interleave narration
    # and quotations. Their only eligible passage is the already verified quotation.
    if signed:
        nearby = centered(text, span)
        # Remove hyperlinks and avoid expanding into quotations of other people or
        # introductions to quoted material. The verified quote itself remains eligible.
        if not re.search(
            r'["“”«»]|\b(?:said|says|according to|quot(?:ed|ing))\b', nearby, flags=re.IGNORECASE
        ):
            nearby = re.sub(r"https?://\S+", "", nearby).strip()
            if locate(passages["quote"]["text"], nearby):
                passages["author"] = {
                    "text": nearby,
                    "locator": location + " · 같은 저자의 인접 본문",
                }
    return passages
