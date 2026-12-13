"""Incremental placement and atomic corpus-edition publication, outside the quote queue."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess

from .publish import PublishPending, SHA, SLUG, canonical, digest, get_public, save

ROOT = Path(__file__).resolve().parents[1]
EDITION = "editorial/editions/current.json"
PLACEMENTS = "editorial/placements"
EVIDENCE = "editorial/evidence"
EDITION_THRESHOLD = 12


def validate_bundle(quotes, evidence, edition, placements, new_edition):
    bundle = {"quotes": list(quotes.values()), "evidence": evidence, "edition": edition,
              "placements": placements, "newEdition": new_edition}
    proc = subprocess.run(["node", str(ROOT / "scripts/check-analysis.mjs"), "--bundle"],
                          input=canonical(bundle), capture_output=True, text=True, timeout=90)
    if proc.returncode:
        raise ValueError("Edition or placement evidence gate: " + proc.stderr[-1500:])


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


class Snapshot:
    """Read JSON only from the working tree or a pinned commit in the private checkout."""

    def __init__(self, directory, revision=None):
        self.directory = Path(directory)
        self.revision = revision
        self.quotes = {q["id"]: q for q in self.read("src/data/quotes.json")}
        if any(not SLUG.fullmatch(key) for key in self.quotes):
            raise ValueError("Invalid quote identifier")
        self.edition = self.read(EDITION)

    def read(self, path):
        if self.revision is None:
            return read_json(self.directory / path)
        result = subprocess.run(["git", "-C", str(self.directory), "show", self.revision + ":" + path],
                                capture_output=True, env={**os.environ, "LC_ALL": "C"})
        if result.returncode:
            if b"does not exist" in result.stderr or b"exists on disk, but not in" in result.stderr:
                return None
            raise RuntimeError("Cannot read pinned analysis inputs: " + path)
        return json.loads(result.stdout)

    def eligible(self):
        quotes, evidence = {}, {}
        for key, quote in self.quotes.items():
            if quote.get("status", "published") != "published":
                continue
            receipt = self.read(f"{EVIDENCE}/{key}.json")
            if (isinstance(receipt, dict) and receipt.get("decision") == "verified"
                    and receipt.get("quoteId") == key and receipt.get("quoteDigest") == digest(quote)):
                quotes[key], evidence[key] = quote, receipt
        return quotes, evidence


def membership(quotes):
    return {key: digest(q) for key, q in quotes.items()}


def changed_members(current, edition):
    baseline = edition["snapshot"] if edition else {}
    return sorted(key for key, fingerprint in current.items() if baseline.get(key) != fingerprint)


def checked_on_pages(quote, release):
    if release is None:
        return True
    page = release.get("quotes", {}).get(quote["id"], {})
    return page.get("record") == digest(quote) and bool(re.fullmatch(r"[a-f0-9]{64}", page.get("png") or ""))


def cooling(receipt, retry):
    return bool(receipt and not retry and receipt["status"] == "held"
                and datetime.now(timezone.utc) - datetime.fromisoformat(receipt["checkedAt"]) < timedelta(days=1))


def stamp():
    return datetime.now(timezone.utc).isoformat()


def propose(previous, quotes, evidence, state, retry):
    from .induction import algorithm_digest, discover_edition, InductionError
    key = digest({"base": (previous or {}).get("editionDigest"), "method": algorithm_digest(), "snapshot": membership(quotes),
                  "evidence": {key: digest(value) for key, value in evidence.items()}})
    folder = state / "induction" / key
    cached = read_json(folder / "result.json", {})
    if cached.get("status") == "approved":
        return cached
    if cooling(cached, retry):
        return cached
    attempt = cached.get("attempt", 0) + 1
    work = folder / f"attempt-{attempt}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        edition = discover_edition(list(quotes.values()), evidence, work, previous=previous)
        if edition["snapshot"] != membership(quotes):
            raise ValueError("Induced edition refers to a different verified corpus")
        result = {"status": "approved", "edition": edition}
    except InductionError as error:
        result = {"status": "held", "reason": str(error)}
    result.update(attempt=attempt, checkedAt=stamp(), cacheKey=key)
    save(folder / "result.json", result)
    return result


def placements_for(snapshot, quotes, evidence, edition, targets, state, workers, retry):
    from .placement import method_version, paired_version, placement_current, place_quotes
    review_methods = [method_version(), paired_version()]
    targets = list(targets)
    existing = {key: snapshot.read(f"{PLACEMENTS}/{key}.json") for key in targets}
    outcomes, approved, fresh, held = {}, {}, [], {}
    folder = state / "placement" / edition["editionDigest"]
    # The role runner also binds its checkpoints to each selected comparative source.
    for key in targets:
        q, ev = quotes[key], evidence[key]
        old = existing[key]
        if old and placement_current(old, edition, q, ev, quotes):
            outcomes[key] = {"state": "current"}
            approved[key] = old
            continue
        job = folder / key / digest([digest(q), digest(ev), digest(old)])
        cached = read_json(job / "result.json", {})
        if cached.get("record") and placement_current(cached["record"], edition, q, ev, quotes):
            outcomes[key] = {"state": "approved"}
            approved[key] = cached["record"]
        elif cooling(cached, retry) and cached.get("reviewMethods") == review_methods:
            outcomes[key] = {"state": "held", "reason": cached["reason"]}
        else:
            held[key] = (job, cached.get("attempt", 0) + 1)
            fresh.append(key)
    if fresh:
        # Changing the retry generation discards a completed negative model decision.
        # A transport failure does not advance attempts and resumes the same stage cache.
        attempts = {key: held[key][1] for key in fresh}
        groups = {}
        for key, attempt in attempts.items():
            groups.setdefault(attempt, []).append(key)
        for attempt, group in groups.items():
            work = folder / "stages" / f"attempt-{attempt}"
            work.mkdir(parents=True, exist_ok=True)
            try:
                results = place_quotes(edition, list(quotes.values()), evidence, work,
                                       target_ids=sorted(group), existing=existing, workers=workers, batch_size=4, perspective=True)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                outcomes.update({key: {"state": "error", "reason": str(error)[:1200]} for key in group})
                continue
            for key in group:
                if key not in results:
                    outcomes[key] = {"state": "error", "reason": "Placement runner did not return this quote."}
                    continue
                result = results[key]
                q, ev = quotes[key], evidence[key]
                status = result["status"]
                if status == "approved":
                    record = result["record"]
                    try:
                        if not placement_current(record, edition, q, ev, quotes):
                            raise ValueError("Placement result belongs to different inputs: " + key)
                        validate_bundle(quotes, evidence, edition, [record], False)
                        approved[key] = record
                    except ValueError as error:
                        status = "held"
                        result = {"status": status, "record": None, "reason": str(error)[:1200]}
                elif status != "held":
                    raise RuntimeError("Unexpected placement status for " + key)
                cached = dict(result, checkedAt=stamp(), attempt=attempt, reviewMethods=review_methods)
                save(held[key][0] / "result.json", cached)
                outcomes[key] = {"state": status, "reason": result.get("reason", "")}
    items = [{"placement": approved[key], "baseDigest": digest(existing[key]), "evidenceDigest": digest(evidence[key])}
             for key in sorted(approved) if approved[key] != existing[key]]
    return outcomes, items


def plan(snapshot, state, *, workers, target=None, live=None, retry_held=False):
    quotes, evidence = snapshot.eligible()
    if target and target not in snapshot.quotes:
        raise ValueError("Unknown quote: " + target)
    current = snapshot.edition
    changed = changed_members(membership(quotes), current)
    visible = {key for key, q in quotes.items() if checked_on_pages(q, live)}
    outcomes = {key: {"state": "ineligible"} for key in snapshot.quotes if key not in quotes}
    outcomes.update({key: {"state": "awaiting-pages"} for key in quotes if key not in visible})
    status = {"updatedAt": stamp(), "edition": (current or {}).get("id"), "threshold": EDITION_THRESHOLD,
              "changed": changed, "eligible": len(quotes), "quotes": outcomes}
    # A complete induction snapshot includes every eligible quote. Wait for the
    # newest quote deployment before launching a proposal from that snapshot.
    if not target and len(changed) >= EDITION_THRESHOLD and len(visible) == len(quotes):
        try:
            proposal = propose(current, quotes, evidence, state, retry_held)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            proposal = {"status": "error", "reason": str(error)[:1200]}
        if proposal["status"] == "approved":
            next_edition = proposal["edition"]
            statuses, items = placements_for(snapshot, quotes, evidence, next_edition, quotes.keys(),
                                             state, workers, retry_held)
            missing = {key: value for key, value in statuses.items() if value["state"] not in {"current", "approved"}}
            if missing:
                status.update(candidateEdition=next_edition["id"], transition="held", heldPlacements=missing)
            else:
                try:
                    validate_bundle(quotes, evidence, next_edition, [row["placement"] for row in items], True)
                except ValueError as error:
                    # An axis without grounded placements on both sides is not a publishable edition.
                    # Retry induction, not the same rejected definition, after the daily cooldown.
                    reason = str(error)[:1200]
                    rejected = {"status": "held", "reason": reason, "attempt": proposal["attempt"],
                                "checkedAt": stamp(), "cacheKey": proposal["cacheKey"]}
                    save(state / "induction" / proposal["cacheKey"] / "result.json", rejected)
                    status.update(candidateEdition=next_edition["id"], transition="held", reason=reason)
                else:
                    outcomes.update(statuses)
                    status.update(candidateEdition=next_edition["id"], transition="ready",
                                  changeSummary=next_edition["method"]["changeSummary"])
                    batch = {"format": 2, "newEdition": True, "edition": next_edition,
                             "baseEditionDigest": digest(current), "items": items}
                    return status, [batch]
            if current is None:
                outcomes.update(statuses)
        else:
            status.update(transition=proposal["status"], reason=proposal["reason"])
    if current is None:
        status.setdefault("transition", "awaiting-corpus")
        return status, []
    targets = sorted(visible.intersection([target])) if target else sorted(visible)
    placed, items = placements_for(snapshot, quotes, evidence, current, targets, state, workers, retry_held)
    outcomes.update(placed)
    return status, [{"format": 2, "newEdition": False, "edition": current,
                     "baseEditionDigest": digest(current), "items": items[offset:offset + 64]}
                    for offset in range(0, len(items), 64)]


class InputsChanged(RuntimeError):
    """The reviewed inputs changed. Plan again from main without touching the previous edition."""


def expected_files(snapshot, batch, *, resume_local=False):
    from .placement import placement_current
    new_edition, edition, items = batch["newEdition"], batch["edition"], batch["items"]
    if digest(snapshot.edition) != batch["baseEditionDigest"] and not (resume_local and snapshot.edition == edition):
        raise InputsChanged("The active edition changed during review")
    if not new_edition and snapshot.edition != edition:
        raise InputsChanged("Incremental placements must use the active edition")
    quotes, evidence = snapshot.eligible()
    if new_edition:
        corpus = membership(quotes)
        if edition["snapshot"] != corpus:
            raise InputsChanged("The verified induction corpus changed during review")
        if not (resume_local and snapshot.edition == edition) and len(changed_members(corpus, snapshot.edition)) < EDITION_THRESHOLD:
            raise ValueError("The edition revision threshold has not been reached")
    ids = [row["placement"]["quoteId"] for row in items]
    if (not ids or len(ids) != len(set(ids)) or any(not SLUG.fullmatch(key) for key in ids)
            or (new_edition and set(ids) != set(quotes))):
        raise ValueError("Incomplete edition transition, empty batch or invalid placement IDs")
    files = {}
    for row, key in zip(items, ids):
        record = row["placement"]
        path = f"{PLACEMENTS}/{key}.json"
        before = snapshot.read(path)
        if (key not in quotes or record["quoteDigest"] != digest(quotes[key])
                or row["evidenceDigest"] != digest(evidence[key])
                or not placement_current(record, edition, quotes[key], evidence[key], quotes)
                or (row["baseDigest"] != digest(before) and not (resume_local and before == record))):
            raise InputsChanged("A reviewed quote, receipt or placement changed: " + key)
        files[path] = record
    validate_bundle(quotes, evidence, edition, list(files.values()), new_edition)
    if new_edition:
        # Write the local current-edition definition last, after its placements have been validated.
        files[EDITION] = edition
    return files


def published_snapshot(state):
    from .cli import checkout, command
    from .induction import algorithm_digest
    from .placement import method_version, paired_version
    archive = checkout(state, refresh=True)
    revision = command(["git", "-C", str(archive), "rev-parse", "origin/main"]).strip()
    release = json.loads(get_public("editorial-release.json", revision))
    if not SHA.fullmatch(revision) or release.get("commit") != revision:
        raise PublishPending("The public Pages commit does not match the fetched main revision")
    snap = Snapshot(archive, revision)
    expected = (snap.edition or {}).get("editionDigest")
    if "analysisEditionDigest" not in release or release["analysisEditionDigest"] != expected:
        raise PublishPending("The latest edition is awaiting its Pages deployment")
    if (release.get("analysisPlacementMethod") != method_version()
            or release.get("analysisPairedPlacementMethod") != paired_version()
            or release.get("analysisInductionMethod") != algorithm_digest()):
        raise RuntimeError("Installed and deployed analysis methods differ. Update with "
                           "python3 -m harness.cli install --analysis-only.")
    return snap, release


def deliver(batch, state, pending, *, local=False):
    from .analysis_publish import publish_analysis
    try:
        if local:
            files = expected_files(Snapshot(ROOT), batch, resume_local=True)
            for path, value in files.items():
                save(ROOT / path, value)
        else:
            receipt = publish_analysis(batch, state)
            save(state / "last-publication.json", dict(receipt, edition=batch["edition"]["id"],
                                                      changeSummary=batch["edition"]["method"]["changeSummary"]))
    except InputsChanged as error:
        save(state / "superseded" / (digest(batch) + ".json"), {"batch": batch, "reason": str(error)})
    pending.unlink()


def run(args):
    from .cli import lock
    state = args.state_dir.expanduser().resolve() / "analysis"
    with lock(state):
        pending = state / ("local-pending.json" if args.local else "pending.json")
        queued = read_json(pending)
        if isinstance(queued, list):
            # Preserve the old fixed-rubric journal, whose workflow no longer accepts those paths.
            save(state / "superseded" / (digest(queued) + ".json"), {"legacy": queued, "reason": "edition migration"})
            pending.unlink()
        elif queued:
            deliver(queued, state, pending, local=args.local)
        try:
            snapshot, release = (Snapshot(ROOT), None) if args.local else published_snapshot(state)
        except PublishPending as error:
            previous = read_json(state / "status.json", {})
            save(state / "status.json", dict(previous, updatedAt=stamp(), transition="awaiting-pages", reason=str(error)))
            raise
        status, batches = plan(snapshot, state, workers=args.workers, target=args.quote, live=release,
                               retry_held=args.retry_held)
        save(state / "status.json", status)
        print("Edition", status["edition"] or "-", "changed quotes", len(status["changed"]),
              "transition", status.get("transition", "-"), flush=True)
        for batch in batches:
            save(pending, batch)
            deliver(batch, state, pending, local=args.local)
        if status.get("transition") == "error" or any(row["state"] == "error" for row in status["quotes"].values()):
            raise RuntimeError("Analysis stages encountered an error; see " + str(state / "status.json"))
