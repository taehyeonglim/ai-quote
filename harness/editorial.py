"""Isolated editorial roles, independent HTTP evidence, and a fail-closed publication gate."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
from urllib.parse import parse_qs, urlsplit

from scripts.collect import candidate_url, social_post_key
from .sources import fetch_source

ROOT = Path(__file__).resolve().parents[1]
SPECS = Path(__file__).with_name("agent_specs")
SCHEMAS = json.loads((SPECS / "schema.json").read_text())
FACTS = ("person", "en", "date", "dateKind", "url", "source", "sharedUrl", "sharedDate", "sharedLabel")
PEOPLE = json.loads((ROOT / "src/data/people.json").read_text())


def hash_value(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def normalized(text):
    text = unicodedata.normalize("NFKC", text).translate(str.maketrans("’‘“”", "''\"\""))
    return " ".join(text.casefold().split())


def exact_span(needle, source):
    target = normalized(needle)
    if not target:
        return False
    return re.search(r"(?<!\w)" + re.escape(target) + r"(?!\w)", normalized(source)) is not None


def date_ok(value):
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)) and dt.date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def validate_schema(value, spec):
    types = {"string": str, "integer": int, "object": dict, "array": list}
    if type(value) is not types[spec["type"]] or ("enum" in spec and value not in spec["enum"]):
        raise ValueError("invalid editorial role value")
    if isinstance(value, dict):
        if set(value) != set(spec["required"]):
            raise ValueError("incomplete editorial role output")
        for name, entry in value.items():
            validate_schema(entry, spec["properties"][name])
    if isinstance(value, list):
        for entry in value:
            validate_schema(entry, spec["items"])


def run_agent(role, payload, *, schema=None, search=False):
    """Use CLI authentication only; external material goes on stdin, never into shell commands."""
    codex = shutil.which("codex")
    if not codex:
        raise RuntimeError("codex executable unavailable")
    environment = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "CODEX_HOME") if k in os.environ}
    response_schema = schema if schema is not None else SCHEMAS[role]
    prompt = (SPECS / (role + ".md")).read_text() + "\n\nUNTRUSTED INPUT JSON\n" + json.dumps(payload, ensure_ascii=False)
    with tempfile.TemporaryDirectory(prefix="aiquote-role-") as private:
        directory = Path(private)
        schema = directory / "schema.json"
        schema.write_text(json.dumps(response_schema))
        answer = directory / "answer.json"
        cmd = [codex, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "unified_exec",
               "--disable", "plugins", "--disable", "apps", "--disable", "hooks", "--disable", "multi_agent",
               "--disable", "multi_agent_v2", "--disable", "view_image", "--disable", "goals",
               "--disable", "image_generation", "-c", "skills.include_instructions=false",
               "-c", "mcp_servers={}", "-c", 'shell_environment_policy.inherit="none"',
               "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="low"',
               "-c", 'web_search="live"' if search or (role == "research" and payload.get("discovery")) else 'web_search="disabled"',
               "--output-schema", str(schema), "--output-last-message", str(answer), "--json", "-"]
        try:
            result = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=directory,
                                    env=environment, timeout=240)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"{role} Codex session timed out") from exc
        if result.returncode or not answer.is_file():
            # Never publish fresh source text, URLs with secrets, session logs, or credentials.
            detail = "authentication/usage problem" if re.search(r"limit|auth|quota", result.stderr + result.stdout, re.I) else "process failed"
            raise RuntimeError(f"{role} Codex {detail} (exit {result.returncode})")
        try:
            value = json.loads(answer.read_text())
            validate_schema(value, response_schema)
        except (ValueError, OSError) as exc:
            raise RuntimeError(f"{role} Codex returned invalid JSON") from exc
        return value


def safe_url(url):
    try:
        p = urlsplit(url)
        return isinstance(url, str) and len(url) <= 2048 and p.scheme == "https" and bool(p.hostname) and not p.username and not p.password
    except ValueError:
        return False


def seed_urls(issue):
    text = re.sub(r"<!--.*?-->", "", issue.get("body") or "", flags=re.S)
    urls = re.findall(r'https?://[^\s<>"\]\)]+', text or "")
    return list(dict.fromkeys(u.rstrip(".,;") for u in urls if safe_url(u)))[:8]


def event_key(url):
    p = urlsplit(url)
    host = (p.hostname or "").removeprefix("www.")
    route = p.path.rstrip("/").removesuffix("-transcript")
    query = parse_qs(p.query)
    if host in {"youtube.com", "m.youtube.com", "youtu.be"}:
        video = route.strip("/") if host == "youtu.be" else query.get("v", [""])[0]
        return "youtube.com", video
    if host == "news.ycombinator.com":
        return host, route, query.get("id", [""])[0]
    return host, route, tuple(sorted((k, tuple(v)) for k, v in query.items() if not k.startswith("utm_")))


def source_packet(urls, fetch, quote):
    urls = list(dict.fromkeys(u for u in urls if safe_url(u)))[:10]
    def get(url):
        return fetch(url, needle=quote.get("en", ""), seconds=quote.get("seconds"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(get, urls))


def clean_doc(doc):
    fields = ("url", "retrievedUrl", "status", "reason", "via", "intermediary", "title", "author", "publishedAt", "text", "segments", "links")
    return {key: doc[key] for key in fields if key in doc}


def model_docs(docs):
    return [clean_doc(d) for d in docs]


def evidence_text(doc):
    parts = [doc.get("text", ""), doc.get("title", "")]
    parts.extend(s.get("text", "") for s in doc.get("segments", []))
    return " ".join(parts)


def excerpt(doc, en):
    text = " ".join(evidence_text(doc).split())
    pos = text.casefold().find(en.casefold()) if en else -1
    if pos >= 0:
        return text[max(0, pos - 35):pos + len(en) + 35]
    if en and exact_span(en, text):
        # Keep only normalized words actually present in the retrieved source.
        clean = normalized(text)
        pos = clean.index(normalized(en))
        return clean[max(0, pos - 30):pos + len(normalized(en)) + 30]
    return text[:220]


def summarize_source(doc, quote, verify):
    target = quote.get("en", "") if doc["url"] == quote.get("url") else ""
    if verify.get("decision") == "conflict" and exact_span(verify.get("conflictProof", ""), evidence_text(doc)):
        target = verify["conflictProof"]
    return {"url": doc["url"], "fetchedUrl": doc["retrievedUrl"], "checkedAt": doc["fetchedAt"],
            "status": "ok" if doc.get("status") == "ok" else "unavailable",
            "sha256": doc.get("sha256") or "", "excerpt": excerpt(doc, target),
            "locator": (verify.get("location") if target else "") or doc.get("locator") or doc.get("title") or doc.get("reason", ""),
            "intermediary": bool(doc.get("intermediary")), "via": doc.get("via", ""),
            "sourceTitle": doc.get("title", "")[:220], "sourceAuthor": doc.get("author", "")[:180],
            "sourcePublishedAt": doc.get("publishedAt", "")[:100],
            "accessDetail": doc.get("reason", "")[:360] if doc.get("status") != "ok" else ""}


def proof_problem(record, verification, docs):
    """Reinforce model judgments with evidence from fresh, credential-free retrievals."""
    by_url = {d["url"]: d for d in docs}
    primary = by_url.get(record["url"], {})
    shared = by_url.get(record["sharedUrl"], {})
    for doc in (primary, shared):
        if doc.get("status") != "ok":
            return "access_limited", "원문이나 소셜 게시물에 접근하지 못해 발행 기록을 재확인할 수 없습니다."
        if doc.get("intermediary"):
            return "hold", "제삼자 자료에 인용문이 있지만 발행 주체의 원자료와 직접 대조할 근거가 부족합니다."
    claims = verification["checks"]
    if verification["decision"] != "pass" or any(claims[k] != "pass" for k in ("speaker", "wording", "date", "sharing")):
        return "hold", verification["reason"]
    if not exact_span(record["en"], evidence_text(primary)) or not exact_span(verification["proof"], evidence_text(primary)):
        return "hold", "검증자가 제시한 문구 또는 영어 발췌문이 독립 조회 원자료와 일치하지 않습니다."
    aligned = [seg for seg in primary.get("segments", []) if seg.get("speaker") and exact_span(record["en"], seg.get("text", ""))]
    expected = next((p["english"] for p in PEOPLE if p["id"] == record["person"]), "")
    if aligned and all(normalized(seg["speaker"]) != normalized(expected) for seg in aligned):
        return "hold", "공식 전사의 해당 발화자가 등록된 인물과 다릅니다."
    primary_date = primary.get("publishedAt", "")[:10]
    if (record["dateKind"] in {"게시일", "인터뷰 공개일"} and date_ok(primary_date)
            and primary_date != record["date"]):
        # Transcript publication and episode release can legitimately differ. Permit a
        # documented release date from the recording itself, otherwise request review.
        video_date = by_url.get(record.get("video"), {}).get("publishedAt", "")[:10]
        if record["dateKind"] == "게시일" or video_date != record["date"]:
            return "hold", "제작진이 표시한 공개일과 등록일이 달라 별도 날짜 근거가 필요합니다."
    if shared.get("publishedAt") and date_ok(shared["publishedAt"][:10]) and shared["publishedAt"][:10] != record["sharedDate"]:
        return "hold", "소셜 게시물의 생성 날짜와 등록된 공유일이 다릅니다."
    if urlsplit(record["url"]).hostname in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
        handle = {"elon-musk": "elonmusk", "sam-altman": "sama", "yann-lecun": "ylecun",
                  "geoffrey-hinton": "geoffreyhinton", "fei-fei-li": "drfeifei", "demis-hassabis": "demishassabis"}
        embedded = re.search(r"\(@([\w]+)\)", primary.get("author", ""))
        if embedded and embedded[1].casefold() != handle.get(record["person"], ""):
            return "hold", "게시물을 작성한 X 계정과 인용된 화자의 계정이 다릅니다."
    if not all(date_ok(record[k]) for k in ("date", "sharedDate")):
        return "hold", "발언 또는 공유 날짜가 유효하지 않습니다."
    if not direct_share(record["sharedUrl"]):
        return "hold", "실제 게시물을 가리키는 소셜 주소가 필요합니다."
    if "seconds" not in record:
        if claims["timestamp"] != "not_applicable":
            return "hold", "재생 구간이 없는 항목의 타임코드 판정이 일치하지 않습니다."
    else:
        video = urlsplit(record.get("video", ""))
        match = re.fullmatch(r"(\d+)s?", parse_qs(video.query).get("t", [""])[0])
        target = record["seconds"]
        if target < 0 or claims["timestamp"] != "pass" or not match or int(match[1]) != target:
            return "hold", "영상 주소와 검증한 재생 구간이 일치하지 않습니다."
        sources = [primary, by_url.get(record.get("video"), {})]
        if not any(s.get("status") == "ok" and not s.get("intermediary") and
                   any((abs(segment.get("seconds", -99999) - target) <= 2 or abs(segment.get("excerptSeconds", -99999) - target) <= 2)
                       and (not segment.get("video") or event_key(segment["video"]) == event_key(record["video"]))
                       and (not segment.get("speaker") or normalized(segment["speaker"]) == normalized(expected))
                       and exact_span(record["en"], segment.get("text", ""))
                       for segment in s.get("segments", [])) for s in sources):
            return "hold", "인용문을 포함한 발화 구간을 원자료의 타임코드와 대조할 수 없습니다."
    return None


def direct_share(url):
    p = urlsplit(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    if host in {"x.com", "twitter.com", "mobile.twitter.com"}:
        return bool(re.search(r"/status/\d+(?:/|$)", p.path))
    if host in {"threads.com", "threads.net"}:
        return "/post/" in p.path or "/t/" in p.path
    if host in {"reddit.com", "old.reddit.com"}:
        return "/comments/" in p.path
    if host == "redd.it":
        return bool(p.path.strip("/"))
    if host == "news.ycombinator.com":
        return p.path == "/item" and parse_qs(p.query).get("id", [""])[0].isdigit()
    return host == "bsky.app" and "/post/" in p.path


def public_record(draft):
    q = {k: draft[k] for k in FACTS}
    if draft["video"]:
        q["video"] = draft["video"]
    if draft["seconds"] >= 0:
        q["seconds"] = draft["seconds"]
    q["id"] = q["person"] + "-" + hash_value(normalized(q["en"]))[:12]
    return q


def checkpoint(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False)
    os.replace(file.name, path)


def evaluate(job, workdir, *, agent=run_agent, fetch=fetch_source, archive=None):
    workdir = Path(workdir)
    stages, checked_docs, factcheck = {}, [], {}
    existing = job.get("quote") if job.get("kind") == "audit" else None
    issue = job.get("issue", {})
    seed = candidate_url(issue.get("body") or "")
    share_key = social_post_key(seed) if seed else None
    people = {p["id"]: p["english"] for p in PEOPLE}
    source_urls = [existing[k] for k in ("url", "sharedUrl", "video") if existing.get(k)] if existing else seed_urls(issue)
    if archive is None:
        archive = json.loads((ROOT / "src/data/quotes.json").read_text())
    nearby = [q for q in archive if any(event_key(u) == event_key(q["url"]) for u in source_urls)]
    if not existing:
        source_urls += [q[k] for q in nearby for k in ("url", "sharedUrl")]
    checked_docs = source_packet(source_urls, fetch, existing or {})

    def stage(role, payload, suffix=""):
        name = role + suffix
        stamp = hash_value({"spec": (SPECS / (role + ".md")).read_text(), "schema": SCHEMAS[role], "payload": payload})
        path = workdir / ("stage-" + name + ".json")
        cached = json.loads(path.read_text()) if path.exists() else {}
        if cached.get("inputHash") == stamp:
            output = cached["output"]
        else:
            output = agent(role, payload)
            validate_schema(output, SCHEMAS[role])
            checkpoint(path, {"inputHash": stamp, "output": output, "attempt": cached.get("attempt", 0) + 1})
        summary = {k:output[k] for k in ("decision", "reason", "checks") if k in output}
        summary.setdefault("decision", "draft")
        summary.setdefault("reason", "검증된 원문을 기준으로 번역과 맥락을 편집했습니다.")
        summary.update(inputHash=stamp, outputHash=hash_value(output))
        if suffix:
            stages[name] = summary
        stages[role] = summary
        return output

    def finish(status, reason, quote=None):
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        return {"status": status, "reason": reason, "quote": quote if quote is not None else existing,
                "evidence": {"checkedAt": now, "stages": stages,
                             "sources": [summarize_source(doc, quote or existing or {}, factcheck) for doc in checked_docs]}}

    context = {"people": people, "claim": existing, "requiredShare": seed if share_key else None,
               "issue": {key: str(issue.get(key, ""))[:11000] for key in ("number", "title", "body")} if issue else None,
               "existingExcerpts": [{k: q[k] for k in ("en", "person", "url", "sharedUrl")} for q in nearby],
               "documents": model_docs(checked_docs), "discovery": not existing or any(
                   d["status"] != "ok" or d.get("intermediary") for d in checked_docs)}
    research = stage("research", context)
    if not existing and research["decision"] != "found":
        return finish("access_limited" if research["decision"] == "access_limited" else "hold", research["reason"])
    record = dict(existing) if existing else public_record(research)
    if (record.get("person") not in people or not record.get("en", "").strip()
            or not all(safe_url(record.get(k, "")) for k in ("url", "sharedUrl"))):
        return finish("hold", "발언자·원문·소셜 주소 중 확인 가능한 근거가 부족합니다.")
    if share_key and social_post_key(record["sharedUrl"]) != share_key:
        return finish("hold", "제보된 소셜 게시물과 조사 결과의 공유 게시물이 다릅니다. 처음 공유된 글과 발언의 연결을 확인해야 합니다.")
    urls = [record[k] for k in ("url", "sharedUrl", "video") if record.get(k)]
    urls += research["corroboration"][:3]
    if not existing:
        # The proposed work must be connected to this lead. Searching for a person
        # named in a third-party conversation cannot turn it into their interview.
        related = {event_key(d["url"]) for d in checked_docs if d["status"] == "ok"}
        related.update(event_key(u) for d in checked_docs for u in d.get("links", []) if safe_url(u))
        if event_key(record["url"]) not in related and event_key(record["sharedUrl"]) not in related:
            return finish("hold", "제보 자료에서 제안된 원문이나 소셜 게시물로 이어지는 연결을 확인할 수 없습니다.")
    # Independent retrieval: verifier never sees the researcher's verdict or reasoning.
    checked_docs = source_packet(urls, fetch, record)
    claim = {k: record[k] for k in (*FACTS, "video", "seconds") if k in record}
    factcheck = stage("verify", {"claim": claim, "people": people, "documents": model_docs(checked_docs)})
    issue_found = proof_problem(record, factcheck, checked_docs)
    if issue_found:
        status, reason = issue_found
        contradiction = factcheck.get("conflictProof", "")
        if (existing and research["decision"] == "misquoted" and factcheck["decision"] == "conflict"
                and any(factcheck["checks"][k] == "fail" for k in ("speaker", "wording", "date"))
                and len(contradiction.split()) >= 4 and any(
                    d["url"] in {record["url"], record.get("video")} and d["status"] == "ok"
                    and not d.get("intermediary") and exact_span(contradiction, evidence_text(d))
                    for d in checked_docs
                )):
            return finish("misquoted", factcheck["reason"])
        failed_sources = [d for d in checked_docs if d["status"] != "ok"]
        access_reported = "access_limited" in (factcheck["decision"], research["decision"])
        if failed_sources and access_reported:
            return finish("access_limited", factcheck["reason"] if factcheck["decision"] == "access_limited" else research["reason"])
        return finish("hold" if status == "access_limited" else status, reason)
    if research["decision"] != "found":
        return finish("hold", "조사 단계와 독립 검증의 결론이 다릅니다. " + research["reason"])
    payload = {"record": record, "people": people, "documents": model_docs(checked_docs),
               "topics": sorted({q["topic"] for q in archive})}
    draft = stage("edit", payload)
    for revision in range(2):
        result = dict(record, **draft)
        review = stage("review", {"record": result, "people": people, "documents": model_docs(checked_docs)},
                       "-revision" if revision else "")
        if review["decision"] == "pass" and all(draft[k].strip() for k in ("ko", "topic", "context")):
            return finish("verified", review["reason"], result)
        if review["decision"] != "revise" or revision:
            return finish("hold", review["reason"])
        draft = stage("edit", {**payload, "previousDraft": draft, "feedback": review["reason"]}, "-revision")
    raise AssertionError("unreachable")
