"""Place verified quotations under a selected edition using independent source-bound roles."""

from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .analysis import InsufficientEvidence, flat, locate, source_passages
from .editorial import ROOT, SPECS, checkpoint, run_agent, validate_schema
from .induction import episode, verified_members
from .publish import SLUG, digest, save
from .sources import fetch_source

CLASSIFY = "placement-classify"
REVIEW = "placement-review"
PAIRED = "placement-paired"
SCHEMAS = {
    role: json.loads((SPECS / (role + ".schema.json")).read_text())
    for role in (CLASSIFY, REVIEW, PAIRED)
}
KOREAN = re.compile("[가-힣]")


def method_version():
    return digest(
        [
            "1",
            *[
                [role, (SPECS / (role + ".md")).read_text(), SCHEMAS[role]]
                for role in (CLASSIFY, REVIEW)
            ],
        ]
    )


def paired_version():
    return digest(
        [
            method_version(),
            "paired-evidence-1",
            PAIRED,
            (SPECS / (PAIRED + ".md")).read_text(),
            SCHEMAS[PAIRED],
        ]
    )


def record_method(record):
    return (
        paired_version()
        if any("also" in a for a in record["axes"].values())
        else method_version()
    )


def _axis_ids(edition):
    ids = [axis["id"] for axis in edition["axes"]]
    if ids not in (["axis1"], ["axis1", "axis2"]):
        raise ValueError("Invalid edition dimensions")
    return ids


def _family(quote, edition, catalog):
    clusters, snapshot = edition["clusters"], edition["snapshot"]
    if snapshot.get(quote["id"]) == digest(quote):
        return clusters[quote["id"]]
    key = episode(quote)
    for identifier, other in sorted(catalog.items()):
        if (
            episode(other) == key
            and identifier in clusters
            and snapshot.get(identifier) == digest(other)
        ):
            return clusters[identifier]
    return "family-" + digest(key)[:16]


def _binding(qid, qhash, ehash, edition_hash, family, axes, comparison, anchors):
    return digest(
        {
            "quoteId": qid,
            "quoteDigest": qhash,
            "evidenceDigest": ehash,
            "editionDigest": edition_hash,
            "familyId": family,
            "axes": axes,
            "comparison": comparison,
            "anchors": anchors,
        }
    )


def placement_current(record, edition, quote, evidence, catalog):
    """Check cached result, independent verdict, and both ends of its comparison."""
    if (
        not record
        or not evidence
        or quote["id"] not in verified_members([quote], {quote["id"]: evidence})
    ):
        return False
    try:
        if (
            record["quoteId"] != quote["id"]
            or record["quoteDigest"] != digest(quote)
            or record["editionId"] != edition["id"]
            or record["editionDigest"] != edition["editionDigest"]
            or record["evidenceDigest"] != digest(evidence)
            or record["methodVersion"] != record_method(record)
            or record["familyId"] != _family(quote, edition, catalog)
            or record["placementDigest"]
            != digest({k: v for k, v in record.items() if k != "placementDigest"})
        ):
            return False
        scores = {
            axis: "unknown" if row["score"] is None else str(row["score"])
            for axis, row in record["axes"].items()
        }
        verdict = record["stages"]["review"]
        binding = _binding(
            quote["id"],
            record["quoteDigest"],
            record["evidenceDigest"],
            record["editionDigest"],
            record["familyId"],
            record["axes"],
            record["comparison"],
            record["source"]["anchors"],
        )
        if (
            set(scores) != set(_axis_ids(edition))
            or verdict["decision"] != "approved"
            or verdict["outputHash"]
            != digest(
                {
                    "quoteId": quote["id"],
                    "decision": "approved",
                    "scores": scores,
                    "reason": verdict["reason"],
                    "binding": binding,
                }
            )
        ):
            return False
        ref = record["comparison"]
        if not ref["quoteId"]:
            return (
                not ref["quoteDigest"]
                and not ref["reason"]
                and not any(
                    _family(q, edition, catalog) != record["familyId"]
                    for q in catalog.values()
                )
            )
        other = catalog.get(ref["quoteId"])
        return bool(
            other
            and ref["quoteDigest"] == digest(other)
            and ref["reason"]
            and _family(other, edition, catalog) != record["familyId"]
        )
    except (KeyError, ValueError, TypeError):
        return False


def _reason(value, limit):
    if not KOREAN.search(value) or len(value) > limit:
        raise InsufficientEvidence(
            "판정과 비교 근거는 분량에 맞게 한국어로 작성해야 합니다."
        )
    return value


def _capture(quote, fetch):
    doc = fetch(quote["url"], needle=quote["en"], seconds=quote.get("seconds"))
    if doc.get("status") == "inaccessible":
        # A temporary CDN or transport failure should not strand an otherwise verifiable item.
        doc = fetch(quote["url"], needle=quote["en"], seconds=quote.get("seconds"))
    passages = source_passages(quote, doc)
    return {
        "passages": passages,
        "sha256": doc["sha256"],
        "fetchedUrl": doc["retrievedUrl"],
        "checkedAt": doc["fetchedAt"],
    }


def _anchor(key, phrase, passage_id, quote, evidence):
    passage = evidence["passages"].get(passage_id)
    span = locate(phrase, passage["text"]) if passage else None
    if not span or not re.search("[a-zA-Z]", phrase):
        raise InsufficientEvidence(
            f"{key} 영문 근거가 지정한 화자의 연속 구절과 다릅니다."
        )
    in_quote = locate(phrase, flat(quote["en"]), allow_typography=True)
    return {
        "axis": key,
        "kind": "quote" if in_quote else "context",
        "locator": evidence["passages"]["quote"]["locator"]
        if in_quote
        else passage["locator"],
        "excerptHash": digest(phrase),
        "offset": (in_quote or span)[0],
        "speakerId": quote["person"],
        "checkedAt": evidence["checkedAt"],
    }


def _overlap(first, second, passages):
    if first in second or second in first:
        return True
    for passage in passages.values():
        a, b = locate(first, passage["text"]), locate(second, passage["text"])
        if a and b and max(a[0], b[0]) < min(a[1], b[1]):
            return True
    return False


def _inspect(draft, quote, evidence, families, catalog, axis_ids, pair_request=None):
    axes, anchors, excerpts = {}, [], set()
    _reason(draft["reason"], 650)
    paired = False
    for key in axis_ids:
        raw = draft["axes"][key]
        note = _reason(raw["rationale"], 220)
        phrase, passage_id = raw["excerpt"], raw["passageId"]
        score = None if raw["score"] == "unknown" else int(raw["score"])
        also = raw.get("also", {"excerpt": "", "passageId": ""})
        location = ""
        if score is None:
            if phrase or passage_id or any(also.values()):
                raise InsufficientEvidence(
                    "근거 부족인 축에는 인용 구간이 없어야 합니다."
                )
        else:
            primary = _anchor(key, phrase, passage_id, quote, evidence)
            anchors.append(primary)
            excerpts.add(phrase)
            location = primary["locator"]
        axes[key] = {
            "score": score,
            "rationale": note,
            "excerpt": phrase,
            "sourceUrl": quote["url"] if score is not None else "",
            "locator": location,
        }
        if any(also.values()):
            if not pair_request or _overlap(
                phrase, also["excerpt"], evidence["passages"]
            ):
                raise InsufficientEvidence(
                    "두 번째 근거는 독립 감수자가 요청한 별개의 발췌여야 합니다."
                )
            other = _anchor(key, also["excerpt"], also["passageId"], quote, evidence)
            anchors.append({**other, "part": "also"})
            excerpts.add(also["excerpt"])
            axes[key]["also"] = {
                "excerpt": also["excerpt"],
                "locator": other["locator"],
                "sourceUrl": quote["url"],
            }
            paired = True
    if pair_request:
        requested = draft.get("requestedByReview", "")
        if (
            not paired
            or len(requested.strip()) < 5
            or requested not in pair_request["reason"]
        ):
            raise InsufficientEvidence(
                "별도 발췌가 필요하다는 앞선 독립 감수 의견을 확인할 수 없습니다."
            )
    if sum(len(s.split()) for s in excerpts) > 25:
        raise InsufficientEvidence("축별 영문 발췌의 합계가 25단어를 넘습니다.")
    ref = draft["comparison"]
    other = ref["quoteId"]
    if other:
        if other not in catalog or families[other] == families[quote["id"]]:
            raise InsufficientEvidence(
                "비교 대상은 서로 다른 출처 묶음에서 골라야 합니다."
            )
        _reason(ref["reason"], 320)
    elif ref["reason"] or len(set(families.values())) > 1:
        raise InsufficientEvidence("비교 가능한 다른 발언과 이유가 필요합니다.")
    return (
        axes,
        anchors,
        {
            "quoteId": other,
            "quoteDigest": digest(catalog[other]) if other else "",
            "reason": ref["reason"],
        },
    )


def _stage(role, payload, axis_ids, workdir, agent, version):
    schema = deepcopy(SCHEMAS[role])
    prop = "scores" if role == REVIEW else "axes"
    axes = schema["properties"]["items"]["items"]["properties"][prop]
    axes["properties"] = {k: axes["properties"][k] for k in axis_ids}
    axes["required"] = axis_ids
    request = {"role": role, "methodVersion": version, "payload": payload}
    input_hash = digest(request)
    # Retain exact requests in the private work directory. Public records carry only
    # the hash, so a reviewer can audit the actual source capture without publishing it.
    checkpoint(workdir / "requests" / (input_hash + ".json"), request)
    path = workdir / (input_hash + ".json")
    output = (
        json.loads(path.read_text())
        if path.is_file()
        else agent(role, payload, schema=schema)
    )
    validate_schema(output, schema)
    items = {i["quoteId"]: i for i in output["items"]}
    if sorted(items) != sorted(i["quoteId"] for i in payload["targets"]) or len(
        items
    ) != len(output["items"]):
        raise ValueError(f"{role} did not return every target exactly once")
    if not path.is_file():
        checkpoint(path, output)
    return items, input_hash


def _proof(item, input_hash, decision):
    return {
        "inputHash": input_hash,
        "outputHash": digest(item),
        "decision": decision,
        "reason": item["reason"],
    }


def _held(reason):
    return {"status": "held", "reason": reason, "record": None}


def _held_feedback(ids, edition, catalog, workdir, version):
    """Carry a previous real review into a later repair of the same source and edition."""
    held = set()
    for qid in ids:
        path = workdir / "outcomes" / (qid + ".json")
        if path.is_file() and json.loads(path.read_text()).get("status") == "held":
            held.add(qid)
    feedback = {}
    if not held:
        return feedback
    paths = sorted(
        (workdir / "requests").glob("*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for path in paths:
        request = json.loads(path.read_text())
        response = workdir / path.name
        if (
            request["role"] != REVIEW
            or request["methodVersion"] != version
            or request["payload"]["editionDigest"] != edition["editionDigest"]
            or not response.is_file()
        ):
            continue
        reviews = {
            item["quoteId"]: item for item in json.loads(response.read_text())["items"]
        }
        for target in request["payload"]["targets"]:
            qid = target["quoteId"]
            if qid not in held or target["claim"] != catalog[qid]["en"]:
                continue
            review = reviews[qid]
            feedback[qid] = {
                "previousDraft": target["proposal"],
                "decision": review["decision"],
                "reviewInputHash": path.stem,
                "reviewOutputHash": digest(review),
                "scores": review["scores"],
                "reason": target["evidenceCheck"] or review["reason"],
            }
            held.remove(qid)
        if not held:
            break
    return feedback


def _batch(
    ids,
    edition,
    catalog,
    receipts,
    families,
    workdir,
    agent,
    fetch,
    version,
    feedback,
    *,
    paired=False,
):
    pair_requests = dict(feedback) if paired else {}
    axis_ids = _axis_ids(edition)
    common = {
        "axes": edition["axes"],
        "editionDigest": edition["editionDigest"],
        "catalog": [
            {"quoteId": qid, "familyId": families[qid], "claim": q["en"]}
            for qid, q in sorted(catalog.items())
        ],
    }
    pending, outcomes = list(ids), {}
    if paired:
        common["placementRules"] = (SPECS / (CLASSIFY + ".md")).read_text()
        common["evidenceFormat"] = (
            "Two separately displayed, nonoverlapping verbatim excerpts may support the same scored axis, "
            "only when an earlier independent review requested distinct evidence for that specific relationship. "
            "Read both and inspect the earlier request. Hold if the pairing is arbitrary or unsupported."
        )
    for attempt in range(3):
        captures, targets = {}, []
        for qid in pending:
            try:
                captures[qid] = _capture(catalog[qid], fetch)
            except InsufficientEvidence as ex:
                outcomes[qid] = _held(str(ex))
                continue
            target = {
                "quoteId": qid,
                "claim": catalog[qid]["en"],
                "familyId": families[qid],
                "passages": captures[qid]["passages"],
                "responseDigest": captures[qid]["sha256"],
            }
            if qid in feedback:
                target["previousReview"] = feedback[qid]
            if paired:
                target["requestForPairedEvidence"] = pair_requests[qid]
            elif qid in feedback:
                target["revisionConstraint"] = (
                    "One continuous source span per axis, up to 25 words total. "
                    "If the prior review requested two noncontiguous quotations, do not join them. "
                    "You can extend a contiguous excerpt on either side of the registered claim and "
                    "narrow the rationale to what that one excerpt shows. Reassess independently "
                    "and use unknown when a directional or boundary reading lacks evidence."
                )
            targets.append(target)
        if not targets:
            break
        drafts, analyst_hash = _stage(
            PAIRED if paired else CLASSIFY,
            dict(**common, targets=targets),
            axis_ids,
            workdir,
            agent,
            version,
        )
        reviewed_sources, review_targets, inspected = {}, [], {}
        for target in targets:
            qid = target["quoteId"]
            try:
                current = _capture(catalog[qid], fetch)
            except InsufficientEvidence as ex:
                outcomes[qid] = _held(str(ex))
                continue
            reviewed_sources[qid] = current
            problem = binding = ""
            try:
                _inspect(
                    drafts[qid],
                    catalog[qid],
                    captures[qid],
                    families,
                    catalog,
                    axis_ids,
                    pair_requests.get(qid),
                )
                inspected[qid] = _inspect(
                    drafts[qid],
                    catalog[qid],
                    current,
                    families,
                    catalog,
                    axis_ids,
                    pair_requests.get(qid),
                )
                axes, anchors, comparison = inspected[qid]
                binding = _binding(
                    qid,
                    digest(catalog[qid]),
                    digest(receipts[qid]),
                    edition["editionDigest"],
                    families[qid],
                    axes,
                    comparison,
                    anchors,
                )
            except InsufficientEvidence as ex:
                problem = str(ex)
            review_targets.append(
                {
                    "quoteId": qid,
                    "claim": catalog[qid]["en"],
                    "familyId": families[qid],
                    "passages": current["passages"],
                    "responseDigest": current["sha256"],
                    "proposal": drafts[qid],
                    "evidenceCheck": problem,
                    "reviewBinding": binding,
                    **(
                        {"requestForPairedEvidence": pair_requests[qid]}
                        if paired
                        else {}
                    ),
                }
            )
        if not review_targets:
            break
        reviews, reviewer_hash = _stage(
            REVIEW,
            dict(**common, targets=review_targets),
            axis_ids,
            workdir,
            agent,
            version,
        )
        pending = []
        for target in review_targets:
            qid = target["quoteId"]
            q, review, draft = catalog[qid], reviews[qid], drafts[qid]
            _reason(review["reason"], 650)
            scores = {key: a["score"] for key, a in draft["axes"].items()}
            binding_error = review["binding"] != target["reviewBinding"]
            if (
                review["decision"] != "approved"
                or review["scores"] != scores
                or target["evidenceCheck"]
                or binding_error
            ):
                reason = target["evidenceCheck"] or (
                    "검토한 근거의 서명이 다릅니다."
                    if binding_error
                    else review["reason"]
                )
                feedback[qid] = {
                    "previousDraft": draft,
                    "decision": review["decision"],
                    "reviewInputHash": reviewer_hash,
                    "reviewOutputHash": digest(review),
                    "scores": review["scores"],
                    "reason": reason,
                }
                if review["decision"] == "hold" or attempt == 2:
                    outcomes[qid] = _held(reason)
                else:
                    pending.append(qid)
                continue
            current = reviewed_sources[qid]
            axes, anchors, comp = inspected[qid]
            record = {
                "quoteId": qid,
                "quoteDigest": digest(q),
                "evidenceDigest": digest(receipts[qid]),
                "editionId": edition["id"],
                "editionDigest": edition["editionDigest"],
                "methodVersion": version,
                "analyzedAt": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 (macOS system Python)
                "familyId": families[qid],
                "axes": axes,
                "comparison": comp,
                "source": {
                    "url": q["url"],
                    "fetchedUrl": current["fetchedUrl"],
                    "checkedAt": current["checkedAt"],
                    "sha256": captures[qid]["sha256"],
                    "reviewHash": current["sha256"],
                    "anchors": anchors,
                },
                "stages": {
                    "placement": _proof(draft, analyst_hash, "proposed"),
                    "review": _proof(review, reviewer_hash, "approved"),
                },
            }
            record["placementDigest"] = digest(record)
            outcomes[qid] = {
                "status": "approved",
                "reason": review["reason"],
                "record": record,
            }
        if not pending:
            break
    return outcomes


def _pair_requested(feedback):
    if not feedback or feedback.get("decision") != "revise":
        return False
    reason = feedback["reason"]
    return bool(
        re.search("두 |둘|양쪽|각각|함께|모두|합쳐|추가", reason)
        and re.search("근거|인용|발췌|구절", reason)
    )


def _place_batch(
    ids, edition, catalog, receipts, families, workdir, agent, fetch, version
):
    feedback = _held_feedback(ids, edition, catalog, workdir, version)
    single = [qid for qid in ids if not _pair_requested(feedback.get(qid))]
    args = (edition, catalog, receipts, families, workdir, agent, fetch)
    results = _batch(single, *args, version, feedback) if single else {}
    repairs = [
        qid
        for qid in ids
        if (qid not in results or results[qid]["status"] == "held")
        and _pair_requested(feedback.get(qid))
        and (qid not in results or results[qid]["reason"] == feedback[qid]["reason"])
    ]
    if repairs:
        results.update(
            _batch(
                repairs,
                *args,
                paired_version(),
                {qid: feedback[qid] for qid in repairs},
                paired=True,
            )
        )
    return results


def place_quotes(
    edition,
    quotes,
    evidence,
    workdir,
    *,
    target_ids=None,
    existing=None,
    workers=3,
    batch_size=4,
    perspective=False,
    agent=run_agent,
    fetch=fetch_source,
):
    """Incrementally review selected ids against the complete eligible comparison corpus."""
    if edition["editionDigest"] != digest(
        {k: v for k, v in edition.items() if k != "editionDigest"}
    ):
        raise ValueError("Edition digest mismatch")
    _axis_ids(edition)
    if not 1 <= workers <= 7 or not 1 <= batch_size <= 12:
        raise ValueError("Unsupported worker or batch count")
    workdir = Path(workdir)
    members = verified_members(quotes, evidence)
    catalog = {q["id"]: q for q in quotes if q["id"] in members}
    if any(not SLUG.fullmatch(key) for key in catalog):
        raise ValueError("Invalid quote ID")
    ids = sorted(catalog if target_ids is None else set(target_ids))
    existing = existing or {}
    families = {qid: _family(q, edition, catalog) for qid, q in catalog.items()}
    version = method_version()
    outcomes, pending = {}, []
    for qid in ids:
        if qid not in catalog:
            outcomes[qid] = _held(
                "공개 중인 발언과 현재 검증 기록을 확인할 수 없습니다."
            )
        elif placement_current(
            existing.get(qid), edition, catalog[qid], evidence[qid], catalog
        ):
            outcomes[qid] = {
                "status": "approved",
                "record": existing[qid],
                "reason": "",
                "reused": True,
            }
        else:
            pending.append(qid)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks = [
            pool.submit(
                _place_batch,
                pending[i : i + batch_size],
                edition,
                catalog,
                evidence,
                families,
                workdir,
                agent,
                fetch,
                version,
            )
            for i in range(0, len(pending), batch_size)
        ]
        for done in as_completed(tasks):
            result = done.result()
            outcomes.update(result)
            for qid, item in result.items():
                if perspective and item["status"] == "approved":
                    from .perspective import classify
                    data, reason = classify(catalog[qid], workdir, agent)
                    if data is None:
                        item = outcomes[qid] = _held(reason)
                    else:
                        record = item["record"]
                        record["perspective"] = data
                        record.pop("placementDigest")
                        record["placementDigest"] = digest(record)
                checkpoint(workdir / "outcomes" / (qid + ".json"), item)
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--edition", type=Path, default=ROOT / "editorial/editions/current.json"
    )
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--quote", action="append")
    args = parser.parse_args()
    edition = json.loads(args.edition.read_text())
    quotes = json.loads((ROOT / "src/data/quotes.json").read_text())
    evidence = {
        q["id"]: json.loads(p.read_text())
        for q in quotes
        if (p := ROOT / "editorial/evidence" / (q["id"] + ".json")).is_file()
    }
    folder = ROOT / "editorial/placements"
    existing = {p.stem: json.loads(p.read_text()) for p in folder.glob("*.json")}
    # Resume completed batches from an interrupted bootstrap without recomputing approved outputs.
    for p in (args.workdir / "outcomes").glob("*.json"):
        previous = json.loads(p.read_text()).get("record")
        if previous and p.stem not in existing:
            existing[p.stem] = previous
    result = place_quotes(
        edition,
        quotes,
        evidence,
        args.workdir,
        target_ids=args.quote,
        existing=existing,
        workers=args.workers,
        batch_size=args.batch_size,
    )
    if (
        json.loads(args.edition.read_text()) != edition
        or json.loads((ROOT / "src/data/quotes.json").read_text()) != quotes
    ):
        raise RuntimeError("Edition or catalog changed during placement")
    for qid, item in result.items():
        if (
            item["status"] == "approved"
            and json.loads((ROOT / "editorial/evidence" / (qid + ".json")).read_text())
            != evidence[qid]
        ):
            raise RuntimeError("Evidence changed for " + qid)
    for qid, item in sorted(result.items()):
        path = folder / (qid + ".json")
        if item["status"] == "approved" and (
            not path.is_file() or json.loads(path.read_text()) != item["record"]
        ):
            save(path, item["record"])
        print(
            qid,
            item["status"],
            item["reason"] if item["status"] != "approved" else "",
            flush=True,
        )
    if any(row["status"] != "approved" for row in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
