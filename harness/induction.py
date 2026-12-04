"""Discover an edition's questions from the current verified corpus in blinded sessions."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import difflib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .analysis import InsufficientEvidence, source_passages
from .editorial import PEOPLE, SPECS, checkpoint, run_agent, validate_schema
from .publish import digest
from .sources import fetch_source

VERSION = "1"
ROLES = ["induction-code", "induction-synthesize", "induction-critic"]
PRIVATE_REF = re.compile(
    r"(?<![a-z0-9_])(?:u\d{3,}|g\d{2,})(?![a-z0-9])", re.IGNORECASE
)


class InductionError(ValueError):
    pass


def verified_members(quotes, evidence_by_id):
    return {
        q["id"]: digest(q)
        for q in quotes
        if q.get("status", "published") == "published"
        and (e := evidence_by_id.get(q["id"], {})).get("decision") == "verified"
        and e.get("quoteId") == q["id"]
        and e.get("quoteDigest") == digest(q)
    }


def corpus_digest(quotes, evidence_by_id):
    return _corpus_digest(verified_members(quotes, evidence_by_id))


def _corpus_digest(members):
    return digest(
        [{"quoteId": k, "quoteDigest": v} for k, v in sorted(members.items())]
    )


# Explicit redaction of personal, source and product names in the initial collection.
# Capitalized/intercapped unknown proper words are also blanked for subsequent editions.
_NAMES = {
    n
    for p in PEOPLE
    for n in (p["english"], p["name"], *p["aliases"], *p["english"].split())
}
_NAMES.update(
    (
        "OpenAI",
        "Anthropic",
        "Claude",
        "xAI",
        "Grok",
        "Google",
        "DeepMind",
        "Gemini",
        "Gemma",
        "MedGemma",
        "NVIDIA",
        "OpenClaw",
        "ChatGPT",
        "GPT",
        "OpenAI",
        "AlphaFold",
        "AlphaGo",
        "Veo",
        "Plus",
        "Dots",
        "FAIR",
        "GeForce",
        "Blackwell",
        "Microsoft",
        "Copilot",
        "Meta",
        "Apple",
        "Tesla",
        "Amazon",
        "Twitter",
        "Facebook",
        "LinkedIn",
        "Instagram",
        "Lex Fridman",
        "Scientist AI",
        "KarenBench",
        "Karen",
        "WordNet",
        "EU",
        "LawZero",
        "OpenAI",
        "CodeX",
        "Stanford",
        "ImageNet",
        "Nobel",
        "MILA",
        "Llama",
        "GPT-4",
        "TED",
        "DARPA",
    )
)
_NAMES.discard("")
MASK = re.compile(
    r"(?<![\w])(?:"
    + "|".join(re.escape(n) for n in sorted(_NAMES, key=len, reverse=True))
    + r")(?:[ -]?\d+(?:\.\d+)*)?(?![\w])",
    re.IGNORECASE,
)
CAPS = {
    "AI",
    "AIs",
    "AGI",
    "SI",
    "LLM",
    "LLMs",
    "3D",
    "2D",
    "ML",
    "GPU",
    "GPUs",
    "CPU",
    "CPUs",
    "DNA",
    "RNA",
    "API",
    "APIs",
    "I",
}
FUNCTION_WORDS = set(
    "A An And As At Because But By Can Could Do Does Every For From Given How However If In Is It Its Many Most My No Not One Once Only Our Over People So Some Suppose That The Their Then There These They This Those To Today We What When Where Which While With Without Yes You Your".split()
)


def anonymous_text(text):
    text = re.sub(r"https?://\S+|(?<!\w)@[\w.]+|#[\w]+", "[…]", text)
    text = MASK.sub("[…]", text)

    def maybe(match):
        w = match[0]
        if w in CAPS or w in FUNCTION_WORDS:
            return w
        # Ordinary sentence-initial capitalization is ambiguous. Common proper-name
        # inventories and mid-sentence proper words take precedence.
        prefix = text[: match.start()].rstrip()
        if w[1:].islower() and (not prefix or prefix[-1] in ".?!"):
            return w
        return "[…]"

    text = re.sub(r"\b[A-Z][A-Za-z0-9-]*\b", maybe, text)
    return " ".join(text.split())


def episode(q):
    # Threads from the same author in the same day are treated as one event.
    host = (urlsplit(q["url"]).hostname or "").lower().removeprefix("www.")
    if host in {"x.com", "twitter.com", "threads.net", "threads.com"}:
        return ("social", q["person"], q["date"])
    return (
        "event",
        host,
        urlsplit(q["url"]).path.rstrip("/"),
        urlsplit(q["url"]).query,
    )


def dependency_groups(items):
    """Transitive same-event and close same-author paraphrase groups, never shown as identities."""
    parent = list(range(len(items)))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def merge(x, y):
        x, y = root(x), root(y)
        parent[max(x, y)] = min(x, y)

    seen = {}
    tokens = []
    for index, q in enumerate(items):
        keys = [episode(q), ("original", q["url"])]
        if q.get("video"):
            # Strip chapter time from producer videos that are otherwise identical.
            video = re.sub(r"([?&])t=[^&#]+(&|$)", r"\1", q["video"]).rstrip("?&")
            keys.append(("recording", video))
        if q.get("sharedUrl"):
            keys.append(("sharedPost", q["sharedUrl"]))
        for key in keys:
            if key in seen:
                merge(index, seen[key])
            else:
                seen[key] = index
        words = re.findall(r"[a-z0-9]+", q["en"].casefold())
        for earlier, other in enumerate(tokens):
            if q["person"] != items[earlier]["person"]:
                continue
            if words == other or (
                min(len(words), len(other)) >= 8
                and difflib.SequenceMatcher(None, words, other, autojunk=False).ratio()
                >= 0.82
            ):
                merge(index, earlier)
        tokens.append(words)
    labels = {}
    return [
        labels.setdefault(root(i), "g" + str(len(labels) + 1).zfill(2))
        for i in range(len(items))
    ]


def capture_corpus(quotes, evidence_by_id, workdir, fetch=fetch_source):
    members = verified_members(quotes, evidence_by_id)
    corpus_key = _corpus_digest(members)
    items = sorted(
        (q for q in quotes if q["id"] in members),
        key=lambda q: digest([corpus_key, q["id"]]),
    )
    if len(items) < 6:
        raise InductionError("검증된 독립 발언이 부족합니다.")

    def prepare(q):
        doc = fetch(q["url"], needle=q["en"], seconds=q.get("seconds"))
        try:
            passages = source_passages(q, doc)
        except InsufficientEvidence:
            # A current verified receipt binds the literal claim. Never expand missing context.
            passages = {"quote": {"text": q["en"]}}
        qtext = passages["quote"]["text"]
        ctx = passages.get("turn") or passages.get("author")
        nearby = ctx["text"] if ctx and ctx["text"] != qtext else ""
        return {"text": anonymous_text(qtext), "nearby": anonymous_text(nearby)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        captures = list(pool.map(prepare, items))
    clusters = dependency_groups(items)
    blind = []
    internal = {}
    for index, (q, capture) in enumerate(zip(items, captures)):
        group = clusters[index]
        opaque = "u" + str(index + 1).zfill(3)
        blind.append(dict(ref=opaque, cluster=group, **capture))
        internal[opaque] = q["id"]
    return members, blind, internal


def schema(role):
    return json.loads((SPECS / (role + ".schema.json")).read_text())


def algorithm_digest():
    return digest(
        [
            VERSION,
            *[
                (role, (SPECS / (role + ".md")).read_text(), schema(role))
                for role in ROLES
            ],
        ]
    )


def stage(workdir, role, label, payload, agent):
    contract = schema(role)
    if role == ROLES[1]:
        # Public prose stays Korean; the representative arrays may only cite
        # references in this particular blind sample, never prose or guessed IDs.
        enum = sorted(r["ref"] for r in payload["records"])
        fields = contract["properties"]["axes"]["items"]["properties"][
            "representatives"
        ]["properties"]
        for array in fields.values():
            array["items"] = {"type": "string", "enum": enum}
    hashed = digest(
        {
            "role": role,
            "algorithmDigest": algorithm_digest(),
            "data": payload,
            **({"contract": contract} if role == ROLES[1] else {}),
        }
    )
    destination = Path(workdir) / (label + ".json")
    saved = json.loads(destination.read_text()) if destination.exists() else {}
    if saved.get("inputHash") == hashed:
        output = saved["output"]
    else:
        output = agent(role, payload, schema=contract)
        validate_schema(output, contract)
        checkpoint(destination, {"inputHash": hashed, "output": output})
    validate_schema(output, contract)
    default = {
        "induction-code": "coded",
        "induction-synthesize": "proposed",
        "induction-critic": "approved",
    }
    return output, {
        "inputHash": hashed,
        "outputHash": digest(output),
        "decision": output.get("decision", default[role]),
    }


def open_code(blind, workdir, agent=run_agent):
    def code(label):
        ordered = sorted(blind, key=lambda item: digest([label, item["ref"]]))
        return stage(workdir, ROLES[0], label, {"records": ordered}, agent)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(code, ["coderA", "coderB"]))


def check_notes(notes, universe):
    refs = [r["ref"] for r in notes["notes"]]
    if len(refs) != len(universe) or set(refs) != universe:
        raise InductionError("Every blind record needs one individual open code.")
    if not notes["groups"] or not notes["coverage"].strip():
        raise InductionError("Open coding did not supply group comparisons.")
    for n in notes["notes"]:
        if not n["claim"].strip() or not n["code"].strip():
            raise InductionError("Uncoded observation in field notes.")
    for g in notes["groups"]:
        if not g["refs"] or not set(g["refs"]) <= universe:
            raise InductionError("Invalid evidence reference in an inductive group.")


def axis_problem(axes, groups):
    if len(axes) > 2:
        return "두 개 이하의 질문이 필요합니다."
    for axis in axes:
        for name in (
            "title",
            "question",
            "low",
            "high",
            "lowRule",
            "highRule",
            "boundary",
            "exclusions",
        ):
            value = axis[name]
            if not re.search("[가-힣]", value) or PRIVATE_REF.search(value):
                return f"공개 {name}에는 식별자가 아닌 한국어 설명이 필요합니다."
        if axis["low"] == axis["high"]:
            return "두 극의 설명이 동일합니다."
        seen = set()
        for key, refs in axis["representatives"].items():
            if (
                not refs
                or len(set(refs)) != len(refs)
                or set(refs) - groups.keys()
                or set(refs) & seen
            ):
                return f"{axis['title']}의 {key} 사례는 중복되지 않는 입력의 ref 문자열이어야 합니다. 한국어 설명을 이 배열에 넣지 마세요."
            if key in {"low", "high"} and len({groups[ref] for ref in refs}) < 2:
                return f"{axis['title']}의 {key} 극에 독립된 둘 이상의 출처 묶음이 필요합니다."
            seen.update(refs)
    return ""


def has_private_refs(critique):
    return bool(PRIVATE_REF.search(critique["reason"] + " " + critique["rivalReading"]))


def build_edition(members, blind, internal, workdir, *, agent=run_agent, previous=None):
    workdir = Path(workdir)
    coded = open_code(blind, workdir, agent)
    groups = {statement["ref"]: statement["cluster"] for statement in blind}
    for notes, _ in coded:
        check_notes(notes, set(groups))
    stages = {"coderA": coded[0][1], "coderB": coded[1][1]}
    base = {"records": blind, "fieldNotes": [notes for notes, _ in coded]}
    history = []
    feedback = None
    draft = None
    for attempt in range(4):
        prompt = (
            base
            if not feedback
            else {**base, "previousDraft": draft, "feedback": feedback}
        )
        draft, synthesis = stage(
            workdir, ROLES[1], f"synthesis-{attempt}", prompt, agent
        )
        problem = axis_problem(draft["axes"], groups)
        if PRIVATE_REF.search(draft["overview"]):
            problem = (
                "공개 개요에서는 사례 식별자를 감추고 해당 발언의 뜻을 기술하세요."
            )
        critic_input = {
            "records": blind,
            "proposal": draft,
            "structuralEvidenceCheck": problem,
        }
        critique, critic = stage(
            workdir, ROLES[2], f"critique-{attempt}", critic_input, agent
        )
        if (
            not problem
            and critique["decision"] == "approved"
            and has_private_refs(critique)
        ):
            critique, critic = stage(
                workdir,
                ROLES[2],
                f"critique-{attempt}-public",
                {
                    **critic_input,
                    "publicWritingRequirement": "Independently assess this exact proposal. Return the decision you reach. Your reason and rivalReading appear publicly in Korean. Use only ordinary words to identify the meaning of each example, without writing ANY internal ref or cluster ID anywhere. Readers will have clickable links via a separate list. Give at most three short Korean sentences per field.",
                },
                agent,
            )
            if has_private_refs(critique):
                problem = "승인될 공개 심사 문장에서는 사례 식별자를 제외하고 판단 이유를 기술하세요."
        if critique["decision"] == "approved" and not problem:
            if not draft["axes"]:
                raise InductionError(
                    "독립 심사에서 지지되는 질문이 없었습니다. " + critique["reason"]
                )
            stages.update(synthesis=synthesis, critique=critic)
            break
        if critique["decision"] == "reject" and not problem:
            raise InductionError("독립 심사 보류: " + critique["reason"])
        history.append({"synthesis": synthesis, "critique": critic})
        feedback = {"structuralCheck": problem, "editorialReview": critique}
    else:
        raise InductionError(
            "자료에 대한 독립 심사가 합의에 이르지 못했습니다. " + critique["reason"]
        )
    axes = []
    for i, axis in enumerate(draft["axes"], 1):
        refs = {k: [internal[r] for r in v] for k, v in axis["representatives"].items()}
        axes.append({**axis, "id": "axis" + str(i), "representatives": refs})
    corpus = _corpus_digest(members)
    if previous:
        prior = previous["snapshot"]
        changed = sum(v != prior.get(k) for k, v in members.items()) + len(
            prior.keys() - members.keys()
        )
        earlier = " · ".join(a["title"] for a in previous["axes"])
        selected = " · ".join(a["title"] for a in axes)
        change = f"이전 판과 비교해 발언 {changed}건이 바뀌었습니다. 이전 질문({earlier})을 가린 재분석에서 이번 질문({selected})을 선정했습니다."
    else:
        change = f"검증된 발언 {len(members)}건으로 구성한 첫 판입니다."
    method = {
        "version": VERSION,
        "algorithmDigest": algorithm_digest(),
        "dependenceGroups": len(set(groups.values())),
        "stages": stages,
        "history": history,
        "summary": draft["overview"],
        "changeSummary": change,
        "limitations": critique["reason"],
        "rivalReading": critique["rivalReading"],
    }
    edition = {
        "id": "corpus-"
        + digest({"corpusDigest": corpus, "axes": axes, "method": method})[:12],
        "createdAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "corpusDigest": corpus,
        "quoteCount": len(members),
        "snapshot": members,
        "clusters": {internal[ref]: cluster for ref, cluster in groups.items()},
        "axes": axes,
        "method": method,
    }
    edition["editionDigest"] = digest(edition)
    return edition


def discover_edition(
    quotes,
    evidence_by_id,
    workdir,
    *,
    agent=run_agent,
    fetch=fetch_source,
    previous=None,
):
    """Create an independently reviewed edition; keep raw evidence and notes only in the local workdir."""
    workdir = Path(workdir)
    members = verified_members(quotes, evidence_by_id)
    key = digest([_corpus_digest(members), algorithm_digest()])
    saved = workdir / "corpus.json"
    cached = json.loads(saved.read_text()) if saved.exists() else {}
    if cached.get("key") == key and cached.get("members") == members:
        blind, internal = cached["records"], cached["mapping"]
    else:
        members, blind, internal = capture_corpus(
            quotes, evidence_by_id, workdir, fetch
        )
        checkpoint(
            saved,
            {"key": key, "members": members, "records": blind, "mapping": internal},
        )
    return build_edition(
        members, blind, internal, workdir, agent=agent, previous=previous
    )
