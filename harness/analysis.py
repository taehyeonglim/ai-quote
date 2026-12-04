"""Score the positions expressed in a specific, verified passage; independently review each draft."""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .editorial import (
    PEOPLE,
    ROOT,
    SPECS,
    checkpoint,
    run_agent,
    safe_url,
    validate_schema,
)
from .publish import digest
from .sources import fetch_source

GATE_VERSION = "1"
AXES = ("openness", "outlook")
ANALYST = "quote-analysis"
REVIEWER = "quote-analysis-review"
SCHEMAS = {
    name: json.loads((SPECS / (name + ".schema.json")).read_text())
    for name in (ANALYST, REVIEWER)
}
RUBRIC = (SPECS / "quote-analysis-rubric.md").read_text()
PEOPLE_BY_ID = {p["id"]: p["english"] for p in PEOPLE}
X_HANDLES = {
    "elon-musk": "elonmusk",
    "yann-lecun": "ylecun",
    "geoffrey-hinton": "geoffreyhinton",
    "sam-altman": "sama",
    "fei-fei-li": "drfeifei",
    "demis-hassabis": "demishassabis",
}
SIGNED_ESSAYS = {
    "ia.samaltman.com": "sam-altman",
    "blog.samaltman.com": "sam-altman",
    "drfeifei.substack.com": "fei-fei-li",
}
MARKS = str.maketrans("’‘“”", "''\"\"")
DIGEST = re.compile(r"^[a-f0-9]{64}$")


def rubric_version():
    return digest(
        [
            GATE_VERSION,
            RUBRIC,
            (SPECS / (ANALYST + ".md")).read_text(),
            (SPECS / (REVIEWER + ".md")).read_text(),
            SCHEMAS[ANALYST],
            SCHEMAS[REVIEWER],
        ]
    )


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
            if s.get("speaker", "").casefold() == author.casefold()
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
                and segments[adjacent].get("speaker", "").casefold()
                == author.casefold()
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
    if host in {"x.com", "twitter.com"}:
        handle = re.search(r"@([A-Za-z0-9_]+)\)?$", doc.get("author", ""))
        if handle and handle[1].casefold() != X_HANDLES.get(quote["person"]):
            raise InsufficientEvidence(
                "원문 계정과 인용된 화자가 달라 자동 분석을 보류했습니다."
            )
        signed = bool(
            handle
            and doc.get("via") in {"X syndication", "X syndication + official permalink"}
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


def word_count(text):
    return len(text.split())


def score_value(value):
    return None if value == "unknown" else int(value)


def inspect_axes(quote, axes, passages):
    public, anchors, distinct = {}, [], set()
    for key in AXES:
        axis = axes[key]
        score = score_value(axis["score"])
        rationale = axis["rationale"].strip()
        if not re.search(r"[가-힣]", rationale) or len(rationale) > 220:
            raise InsufficientEvidence(
                f"{key}: 점수 근거를 짧은 한국어 문장으로 적어야 합니다."
            )
        excerpt = flat(axis["excerpt"])
        locator = ""
        if score is None:
            if excerpt or axis["passageId"]:
                raise InsufficientEvidence(
                    f"{key}: 판단 근거 부족과 인용 근거가 동시에 지정되었습니다."
                )
        else:
            passage = passages.get(axis["passageId"])
            if (
                not passage
                or not re.search(r"[A-Za-z]", excerpt)
                or not locate(excerpt, passage["text"])
            ):
                raise InsufficientEvidence(
                    f"{key}: 영어 근거가 선택한 화자의 연속 구절과 일치하지 않습니다."
                )
            anchor = locate(excerpt, flat(quote["en"]), allow_typography=True)
            kind = "quote" if anchor else "context"
            if not anchor:
                anchor = locate(excerpt, passage["text"])
            locator = (
                passages["quote"]["locator"] if kind == "quote" else passage["locator"]
            )
            distinct.add(excerpt)
            anchors.append(
                {
                    "axis": key,
                    "kind": kind,
                    "locator": locator,
                    "excerptHash": digest(excerpt),
                    "offset": anchor[0],
                    "speakerId": quote["person"],
                }
            )
        public[key] = {
            "score": score,
            "rationale": rationale,
            "excerpt": excerpt,
            "sourceUrl": quote["url"] if score is not None else "",
            "locator": locator,
        }
    if sum(word_count(excerpt) for excerpt in distinct) > 25:
        raise InsufficientEvidence(
            "두 축의 서로 다른 영어 근거가 합계 25단어를 넘습니다."
        )
    return public, anchors


def role_call(role, payload):
    return run_agent(role, payload, schema=SCHEMAS[role])


def _stage(workdir, role, label, payload, agent, version):
    full = {"rubric": RUBRIC, **payload}
    fingerprint = digest({"role": role, "rubricVersion": version, "payload": full})
    path = Path(workdir) / (label + ".json")
    saved = json.loads(path.read_text()) if path.exists() else {}
    if saved.get("inputHash") == fingerprint:
        output = saved["output"]
    else:
        output = agent(role, full)
        validate_schema(output, SCHEMAS[role])
        checkpoint(path, {"inputHash": fingerprint, "output": output})
    validate_schema(output, SCHEMAS[role])
    return output, {
        "inputHash": fingerprint,
        "outputHash": digest(output),
        "reason": output["reason"],
        "decision": output.get("decision", "proposed"),
    }


def analyze_quote(
    quote, workdir, *, agent=role_call, fetch=fetch_source, evidence=None
):
    """Analyze a verified published record. Held analyses never replace a scored record."""

    def held(reason):
        return {"status": "held", "reason": reason, "analysis": None}

    if (
        quote.get("status", "published") != "published"
        or quote.get("person") not in PEOPLE_BY_ID
    ):
        return held("공개 중인 검증 발언만 분석할 수 있습니다.")
    if evidence is None:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", quote["id"]):
            return held("발언 식별자를 확인할 수 없습니다.")
        receipt = ROOT / "editorial" / "evidence" / (quote["id"] + ".json")
        evidence = json.loads(receipt.read_text()) if receipt.exists() else {}
    quote_digest = digest(quote)
    if (
        evidence.get("decision") != "verified"
        or evidence.get("quoteId") != quote["id"]
        or evidence.get("quoteDigest") != quote_digest
    ):
        return held("현재 발언 내용과 일치하는 원문 검증 기록이 없습니다.")

    def capture():
        doc = fetch(quote["url"], needle=quote["en"], seconds=quote.get("seconds"))
        return doc, source_passages(quote, doc)

    try:
        first, initial = capture()
    except InsufficientEvidence as error:
        return held(str(error))
    version = rubric_version()
    verify_stage = evidence.get("stages", {}).get("verify", {})
    receipt = {
        "quoteId": quote["id"],
        "quoteDigest": quote_digest,
        "decision": evidence["decision"],
        "checkedAt": evidence.get("checkedAt", ""),
        "checks": verify_stage.get("checks", {}),
    }

    def source_capture(doc, passages):
        binding = (
            "The registered quote was located in an explicitly named speaker turn; "
            "any neighboring turns provided here carry the identical speaker label."
            if doc.get("segments")
            else "The registered quote was located in the publisher's body text. "
            "The verification receipt establishes attribution of that quote. Any author "
            "context was separately limited to this speaker's signed text."
        )
        return {
            "registeredUrl": quote["url"],
            "retrievedUrl": doc["retrievedUrl"],
            "fetchedAt": doc["fetchedAt"],
            "responseSha256": doc["sha256"],
            "retrievalMethod": doc.get("via", ""),
            "sourceTitle": doc.get("title", ""),
            "publisherAuthorMetadata": doc.get("author", ""),
            "speaker": PEOPLE_BY_ID[quote["person"]],
            "registeredDate": quote.get("date", ""),
            "speakerBinding": binding,
            "quoteLocator": passages["quote"]["locator"],
            "verifiedReceipt": receipt,
        }

    seed = {
        "claim": quote["en"],
        "passages": initial,
        "sourceCapture": source_capture(first, initial),
    }
    stages = {}
    feedback = None
    draft = None
    for attempt in range(2):
        analysis_input = (
            seed
            if feedback is None
            else {**seed, "previousDraft": draft, "feedback": feedback}
        )
        draft, proposal = _stage(
            workdir, ANALYST, "analysis-" + str(attempt), analysis_input, agent, version
        )
        try:
            current, eligible = capture()
        except InsufficientEvidence as error:
            return held(str(error))
        problem = ""
        try:
            inspect_axes(quote, draft["axes"], initial)
            public, anchors = inspect_axes(quote, draft["axes"], eligible)
        except InsufficientEvidence as error:
            problem = str(error)
        review_input = {
            "claim": quote["en"],
            "passages": eligible,
            "sourceCapture": source_capture(current, eligible),
            "proposed": draft,
            "evidenceCheck": problem,
        }
        reviewed, review = _stage(
            workdir, REVIEWER, "review-" + str(attempt), review_input, agent, version
        )
        if attempt:
            stages["firstAnalysis"], stages["firstReview"] = (
                stages["analysis"],
                stages["review"],
            )
        stages.update(analysis=proposal, review=review)
        same = all(
            reviewed["scores"][axis] == draft["axes"][axis]["score"] for axis in AXES
        )
        if reviewed["decision"] == "approved" and same and not problem:
            for anchor in anchors:
                anchor["checkedAt"] = current["fetchedAt"]
            record = {
                "quoteId": quote["id"],
                "quoteDigest": quote_digest,
                "rubricVersion": version,
                "analyzedAt": dt.datetime.now(dt.timezone.utc).isoformat(),  # noqa: UP017 (macOS system Python)
                "axes": public,
                "source": {
                    "url": quote["url"],
                    "fetchedUrl": current["retrievedUrl"],
                    "checkedAt": current["fetchedAt"],
                    "sha256": first["sha256"],
                    "reviewHash": current["sha256"],
                    "anchors": anchors,
                },
                "stages": stages,
            }
            record["analysisDigest"] = digest(record)
            return {
                "status": "approved",
                "reason": reviewed["reason"],
                "analysis": record,
            }
        feedback = problem or reviewed["reason"]
        if not same and reviewed["decision"] == "approved" and not problem:
            differences = ", ".join(
                f"{axis} {draft['axes'][axis]['score']} → {reviewed['scores'][axis]}"
                for axis in AXES
                if reviewed["scores"][axis] != draft["axes"][axis]["score"]
            )
            feedback = (
                f"두 역할의 점수가 다릅니다 ({differences}). {reviewed['reason']}"
            )
        if reviewed["decision"] == "hold" or attempt:
            return held(feedback or "두 역할의 점수와 원문 판정이 일치하지 않습니다.")
    raise AssertionError("unreachable")
