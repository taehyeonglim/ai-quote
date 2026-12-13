import {validatePerspective} from "./perspectives.mjs";
import assert from "node:assert/strict";
import { isCardEligible } from "./card.mjs";
import { digest, normalized } from "./editorial-evidence.mjs";

const sha = /^[a-f0-9]{64}$/;
const object = (v) => v && typeof v === "object" && !Array.isArray(v);
function fields(value, keys, label) {
  assert(object(value), "Missing " + label);
  assert.deepEqual(Object.keys(value).sort(), [...keys].sort(), "Unexpected fields in " + label);
}
function bounded(value, limit, label) {
  assert(typeof value === "string" && value.trim() && value.length <= limit, "Invalid " + label);
}
function timestamp(value) {
  assert(typeof value === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)
    && Number.isFinite(Date.parse(value)), "Invalid analysis timestamp");
  const day = value.slice(0, 10);
  const instant = Date.parse(value);
  assert.equal(new Date(day).toISOString().slice(0, 10), day, "Invalid calendar date");
  assert(instant <= Date.now() + 300_000, "Analysis timestamp is in the future");
  return instant;
}
function web(url) {
  bounded(url, 3000, "source link");
  const u = new URL(url);
  assert(u.protocol === "https:" && !u.username && !u.password, "Expected public HTTPS source link");
}

function validateStage(stage, decision) {
  fields(stage, ["decision", "reason", "inputHash", "outputHash"], decision + " stage");
  assert.equal(stage.decision, decision, "Missing independent analysis decision");
  bounded(stage.reason, 1800, "stage reason");
  assert(sha.test(stage.inputHash) && sha.test(stage.outputHash), "Invalid role receipt hash");
}

const slug = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const referenceKinds = ["low", "high", "boundary", "counterexample"];
const axisFields = ["id", "title", "question", "low", "high", "lowRule", "highRule", "boundary", "exclusions", "representatives"];

export function snapshotDigest(snapshot) {
  return digest(Object.keys(snapshot).sort().map(quoteId => ({quoteId, quoteDigest: snapshot[quoteId]})));
}
function korean(value, label, limit = 2200) {
  bounded(value, limit, label);
  assert(/[가-힣]/u.test(value), label + " must have Korean text");
}
function publicDefinitionText(value, name) {
  korean(value, name);
  // Initial readers use anonymized case/family codes. Those codes have no
  // meaning to site visitors and may not substitute for a public example.
  assert(!/(?<![a-z0-9_])(?:u\d{3,}|g\d{2,})(?![a-z0-9_])/i.test(value), name + " contains a private coding identifier");
}
function inductionStage(stage, decision) {
  fields(stage, ["inputHash", "outputHash", "decision"], "induction stage");
  assert(sha.test(stage.inputHash) && sha.test(stage.outputHash) && stage.decision === decision, "Invalid induction stage");
}

export function validateEdition(edition) {
  fields(edition, ["id","createdAt","corpusDigest","quoteCount","snapshot","clusters","axes","method","editionDigest"], "edition");
  const {editionDigest, ...approved} = edition;
  assert.equal(editionDigest, digest(approved), "Edition changed after review");
  timestamp(edition.createdAt);
  const {snapshot, clusters, axes, method, corpusDigest} = edition;
  assert(object(snapshot) && Object.keys(snapshot).length >= 4, "Missing corpus");
  const ids = Object.keys(snapshot);
  assert.equal(edition.quoteCount, ids.length);
  assert(ids.every(id => slug.test(id) && sha.test(snapshot[id])), "Invalid snapshot member");
  assert.equal(corpusDigest, snapshotDigest(snapshot), "Corpus digest mismatch");
  fields(clusters, ids, "corpus families");
  assert(Object.values(clusters).every(id => typeof id === "string" && slug.test(id)), "Invalid family ID");
  assert(Array.isArray(axes) && axes.length >= 1 && axes.length <= 2, "One or two supported dimensions required");
  for (const [index, axis] of axes.entries()) {
    fields(axis, axisFields, "dimension");
    assert.equal(axis.id, "axis" + (index + 1));
    for (const key of axisFields.filter(k => !["id","representatives"].includes(k))) publicDefinitionText(axis[key], key);
    assert.notEqual(axis.low, axis.high);
    fields(axis.representatives, referenceKinds, "dimension examples");
    const nominated = new Set();
    for (const type of referenceKinds) {
      const refs = axis.representatives[type];
      assert(Array.isArray(refs) && refs.length && new Set(refs).size === refs.length &&
        refs.every(id => Object.hasOwn(snapshot, id)), "Invalid example references for " + type);
      assert(refs.every(id => !nominated.has(id)), "A nomination has multiple roles");
      refs.forEach(id => nominated.add(id));
      if (["low","high"].includes(type))
        assert(new Set(refs.map(id => clusters[id])).size >= 2, "A pole depends on a single episode");
    }
  }
  fields(method, ["version","algorithmDigest","dependenceGroups","stages","history","summary","changeSummary","limitations","rivalReading"], "edition method");
  assert.equal(method.dependenceGroups, new Set(Object.values(clusters)).size);
  bounded(method.version, 32, "method version");
  assert(sha.test(method.algorithmDigest), "Missing derivation version");
  for (const key of ["summary","changeSummary","limitations","rivalReading"]) publicDefinitionText(method[key], key);
  fields(method.stages, ["coderA","coderB","synthesis","critique"], "induction stages");
  for (const [role, decision] of Object.entries({coderA:"coded", coderB:"coded", synthesis:"proposed", critique:"approved"}))
    inductionStage(method.stages[role], decision);
  // Rebuild the original blind drafts from the public record. A changed
  // axis, case nomination or critique cannot reuse the prior approval.
  const blindOrder = ids.map(id => [digest([corpusDigest,id]), id]).sort();
  const refs = new Map(blindOrder.map(([,id],i) => [id, "u" + String(i+1).padStart(3,"0")]));
  const originalAxes = axes.map(({id,representatives,...axis}) => ({...axis,
    representatives:Object.fromEntries(referenceKinds.map(key => [key,representatives[key].map(ref => refs.get(ref))]))}));
  assert.equal(method.stages.synthesis.outputHash, digest({axes:originalAxes,overview:method.summary}), "Reviewed induction draft differs from the published dimensions");
  assert.equal(method.stages.critique.outputHash, digest({decision:"approved",reason:method.limitations,rivalReading:method.rivalReading}), "Wrong critique verdict");
  assert.notEqual(method.stages.coderA.inputHash, method.stages.coderB.inputHash, "Coders must work independently");
  assert(Array.isArray(method.history) && method.history.length <= 4, "Unexpected revision history");
  for (const previous of method.history) {
    fields(previous, ["synthesis","critique"], "revision");
    inductionStage(previous.synthesis, "proposed");
    assert(["approved","revise","reject"].includes(previous.critique.decision));
    inductionStage(previous.critique, previous.critique.decision);
  }
  assert.equal(edition.id, "corpus-" + digest({corpusDigest, axes, method}).slice(0,12), "Edition ID mismatch");
}

export function currentPlacement(q, evidence, record, edition) {
  return !!q && !!record && !!edition && isCardEligible(q, evidence) && record.quoteId === q.id
    && record.quoteDigest === digest(q) && record.evidenceDigest === digest(evidence)
    && record.editionId === edition.id && record.editionDigest === edition.editionDigest;
}

export function validatePlacement(q, evidence, record, edition) {
  assert(currentPlacement(q, evidence, record, edition), "Placement belongs to an ineligible quote or an older revision");
  fields(record, ["quoteId","quoteDigest","evidenceDigest","editionId","editionDigest","methodVersion","familyId","analyzedAt","axes","comparison","stages","source","placementDigest", ...(Object.hasOwn(record,"perspective") ? ["perspective"] : [])], "placement");
  if (Object.hasOwn(record,"perspective")) {
    const p = record.perspective;
    fields(p, ["x","y","reason","quoteDigest","proposal","review","verdict","binding"], "perspective");
    fields(p.verdict, ["decision","reason"], "perspective verdict");
    validatePerspective(p);
    const {binding, ...data} = p;
    assert.equal(binding, digest(data), "Changed perspective");
    assert.equal(p.quoteDigest, digest(q));
    assert.equal(p.verdict.decision, "approved");
    korean(p.verdict.reason,"perspective review");
    assert(sha.test(p.proposal) && sha.test(p.review) && p.proposal!==p.review);
  }
  const {placementDigest, ...payload} = record;
  assert.equal(placementDigest, digest(payload), "Placement changed after review");
  assert(sha.test(record.methodVersion), "Missing placement method version");
  assert(slug.test(record.familyId), "Malformed family ID");
  if (edition.snapshot[q.id] === record.quoteDigest) assert.equal(record.familyId, edition.clusters[q.id], "Wrong snapshot family");
  const {comparison, source, stages} = record;
  fields(comparison, ["quoteId","quoteDigest","reason"], "comparison");
  if (comparison.quoteId) {
    assert(slug.test(comparison.quoteId) && comparison.quoteId !== q.id && sha.test(comparison.quoteDigest), "Invalid comparison record");
    korean(comparison.reason, "comparison reason", 320);
  } else {
    assert.equal(comparison.quoteDigest, "");
    assert.equal(comparison.reason, "");
  }
  const axes = edition.axes.map(axis => axis.id);
  const end = timestamp(record.analyzedAt);
  fields(stages, ["placement", "review"], "placement stages");
  validateStage(stages.placement, "proposed");
  validateStage(stages.review, "approved");
  assert(stages.placement.inputHash !== stages.review.inputHash && stages.placement.outputHash !== stages.review.outputHash, "Independent review receipt required");
  fields(source, ["url", "fetchedUrl", "checkedAt", "sha256", "reviewHash", "anchors"], "source receipt");
  assert(source.url === q.url, "Analysis cites a different primary source");
  web(source.url);
  web(source.fetchedUrl);
  assert(sha.test(source.sha256) && sha.test(source.reviewHash), "Missing independent source captures");
  assert(timestamp(source.checkedAt) <= end, "Source capture occurred after analysis");
  assert(Array.isArray(source.anchors) && source.anchors.length <= 2 * axes.length, "Invalid source anchors");
  fields(record.axes, axes, "analysis axes");
  const anchors = new Map();
  for (const anchor of source.anchors) {
    const extra = Object.hasOwn(anchor,"part");
    const keys = ["axis","kind","locator","excerptHash","checkedAt","offset","speakerId"];
    fields(anchor, extra ? [...keys,"part"] : keys, "source anchor");
    if (extra) assert.equal(anchor.part,"also","Unexpected anchor role");
    const key = anchor.axis + (extra ? ":also" : "");
    assert(axes.includes(anchor.axis) && !anchors.has(key), "Unexpected or duplicate axis anchor");
    assert.equal(anchor.speakerId, q.person, "Source passage attributed to a different person");
    assert(["context","quote"].includes(anchor.kind) && Number.isSafeInteger(anchor.offset) && anchor.offset >= 0, "Invalid source position");
    assert.equal(timestamp(anchor.checkedAt), timestamp(source.checkedAt), "Anchor belongs to a different source capture");
    anchors.set(key,anchor);
  }
  const excerpts = new Set();
  const quoteChars = Array.from(q.en.trim().replace(/\s+/gu, " "));
  for (const name of axes) {
    const axis = record.axes[name];
    const extra = Object.hasOwn(axis,"also");
    const keys = ["score","rationale","excerpt","sourceUrl","locator"];
    fields(axis, extra ? [...keys,"also"] : keys, name);
    korean(axis.rationale, name + " rationale", 220);
    const first = anchors.get(name);
    const second = anchors.get(name + ":also");
    assert.equal(extra, !!second, "Paired passage requires its own anchor");
    if (axis.score === null) {
      assert(!first && !extra, "An unscored axis cannot cite passages");
      for (const key of ["excerpt","sourceUrl","locator"]) assert.equal(axis[key],"");
      continue;
    }
    assert(Number.isInteger(axis.score) && Math.abs(axis.score) <= 2, "Axis score out of range");
    const parts = [[axis,first]];
    if (extra) {
      fields(axis.also, ["excerpt","locator","sourceUrl"], "second source passage");
      parts.push([axis.also,second]);
    }
    for (const [part,anchor] of parts) {
      assert.equal(part.sourceUrl, source.url, "Axis source differs from its receipt");
      bounded(part.locator,800,"passage locator");
      bounded(part.excerpt,550,"evidence excerpt");
      assert(/[a-z]/i.test(part.excerpt), "Expected a short English excerpt");
      assert(anchor && anchor.locator === part.locator && anchor.excerptHash === digest(part.excerpt), "Missing matching passage anchor");
      excerpts.add(part.excerpt);
      if (anchor.kind === "quote") {
        const length = Array.from(part.excerpt).length;
        const atOffset = quoteChars.slice(anchor.offset, anchor.offset + length).join("");
        assert.equal(normalized(atOffset), normalized(part.excerpt), "Excerpt does not match the reviewed quotation at its offset");
      }
    }
    if (extra) {
      assert.notEqual(normalized(axis.excerpt),normalized(axis.also.excerpt), "Paired excerpts must be distinct");
      if (first.kind === second.kind && (first.kind === "quote" || first.locator === second.locator)) {
        const firstEnd = first.offset + Array.from(axis.excerpt).length;
        const secondEnd = second.offset + Array.from(axis.also.excerpt).length;
        assert(firstEnd <= second.offset || secondEnd <= first.offset, "Paired source spans must not overlap");
      }
    }
  }
  assert([...excerpts].reduce((total, snippet) => total + snippet.trim().split(/\s+/u).length, 0) <= 25, "Combined source excerpts exceed 25 words");
  // Recreate the reviewer's public verdict independently of the mutable axes.
  // A changed score cannot reuse the prior role output and its receipt.
  const scores = Object.fromEntries(axes.map(name => [name, String(record.axes[name].score ?? "unknown")]));
  const binding = digest({quoteId:q.id, quoteDigest:record.quoteDigest, evidenceDigest:record.evidenceDigest,
    editionDigest:edition.editionDigest, familyId:record.familyId, axes:record.axes,
    comparison:record.comparison, anchors:source.anchors});
  assert.equal(stages.review.outputHash, digest({quoteId:q.id, decision:"approved", scores, reason:stages.review.reason, binding}),
    "Reviewer approved a different placement or comparison");
}

export function completeEdition(edition, placements) {
  return Object.keys(edition.snapshot).every(id =>
    placements[id]?.editionId === edition.id && placements[id]?.editionDigest === edition.editionDigest);
}

// Definitions are immutable. The public view resolves provenance references on
// every build, so a later withdrawal also removes appearances outside its row.
export function projectAnalysis(quotes, evidence, definition, placements) {
  const eligible = quotes.filter(q => isCardEligible(q, evidence[q.id]));
  const unpublished = {edition:null, analysisRecords:[], pendingQuotes:eligible};
  if (!definition) return unpublished;
  validateEdition(definition);
  if (!completeEdition(definition, placements)) return unpublished;
  const approved = new Map();
  for (const q of eligible) {
    const row = placements[q.id];
    if (!currentPlacement(q, evidence[q.id], row, definition)) continue;
    validatePlacement(q, evidence[q.id], row, definition);
    approved.set(q.id, row);
  }
  const liveExample = id => approved.has(id) && approved.get(id).quoteDigest === definition.snapshot[id];
  const publicAxes = definition.axes.map(axis => ({...axis, representatives:Object.fromEntries(
    referenceKinds.map(kind => [kind, axis.representatives[kind].filter(id => {
      if (!liveExample(id)) return false;
      const score = approved.get(id).axes[axis.id].score;
      return kind === "low" ? score < 0 : kind === "high" ? score > 0 : true;
    })]))}));
  const {version,dependenceGroups,summary,changeSummary,limitations,rivalReading} = definition.method;
  const edition = {id:definition.id, createdAt:definition.createdAt, quoteCount:definition.quoteCount,
    corpusDigest:definition.corpusDigest, editionDigest:definition.editionDigest, axes:publicAxes,
    method:{version,dependenceGroups,summary,changeSummary,limitations,rivalReading}};
  const analysisRecords = eligible.filter(q => approved.has(q.id)).map(quote => {
    const {quoteId, analyzedAt, axes, familyId, editionId, comparison, perspective} = approved.get(quote.id);
    const compared = approved.get(comparison.quoteId);
    const liveComparison = compared && compared.quoteDigest === comparison.quoteDigest && compared.familyId !== familyId;
    return {quote, analysis:{quoteId, analyzedAt, axes, familyId, editionId, ...(perspective ? {perspective} : {}), comparison:liveComparison ? comparison : null}};
  });
  return {edition, analysisRecords, pendingQuotes:eligible.filter(q => !approved.has(q.id))};
}
