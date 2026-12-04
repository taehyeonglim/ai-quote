import assert from "node:assert/strict";
import { isCardEligible } from "./card.mjs";
import { digest, normalized } from "./editorial-evidence.mjs";

// Shared with harness.analysis.rubric_version. A change to either role's
// instructions, schema, or the deterministic gate invalidates previous scores.
export const rubricFiles = [
  "quote-analysis-rubric.md", "quote-analysis.md", "quote-analysis-review.md",
  "quote-analysis.schema.json", "quote-analysis-review.schema.json",
];
export function rubricVersion(read) {
  return digest(["1", ...rubricFiles.map(file => file.endsWith(".json") ? JSON.parse(read(file)) : read(file))]);
}

export const axes = ["openness", "outlook"];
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

export function currentAnalysis(q, evidence, record, rubric) {
  return !!q && !!record && isCardEligible(q, evidence) && record.quoteDigest === digest(q)
    && record.rubricVersion === rubric && record.quoteId === q.id;
}

export function validateAnalysis(q, evidence, record, rubric) {
  assert(currentAnalysis(q, evidence, record, rubric), "Analysis belongs to an ineligible quote or an older revision");
  fields(record, ["quoteId","quoteDigest","rubricVersion","analyzedAt","axes","stages","source","analysisDigest"], "analysis record");
  const {analysisDigest, ...payload} = record;
  assert.equal(analysisDigest, digest(payload), "Analysis content changed after review");
  const end = timestamp(record.analyzedAt);
  const {source, stages} = record;
  if (stages?.firstAnalysis || stages?.firstReview) {
    fields(stages, ["firstAnalysis", "firstReview", "analysis", "review"], "role receipts");
    validateStage(stages.firstAnalysis, "proposed");
    assert(["approved", "revise"].includes(stages.firstReview.decision), "Invalid revision history");
    validateStage(stages.firstReview, stages.firstReview.decision);
  } else {
    fields(stages, ["analysis", "review"], "role receipts");
  }
  validateStage(stages.analysis, "proposed");
  validateStage(stages.review, "approved");
  assert(stages.analysis.inputHash !== stages.review.inputHash && stages.analysis.outputHash !== stages.review.outputHash, "Independent review receipt required");
  fields(source, ["url", "fetchedUrl", "checkedAt", "sha256", "reviewHash", "anchors"], "source receipt");
  assert(source.url === q.url, "Analysis cites a different primary source");
  web(source.url);
  web(source.fetchedUrl);
  assert(sha.test(source.sha256) && sha.test(source.reviewHash), "Missing independent source captures");
  assert(timestamp(source.checkedAt) <= end, "Source capture occurred after analysis");
  assert(Array.isArray(source.anchors) && source.anchors.length <= axes.length, "Invalid source anchors");
  fields(record.axes, axes, "analysis axes");
  const anchors = new Map();
  for (const anchor of source.anchors) {
    fields(anchor, ["axis","kind","locator","excerptHash","checkedAt","offset","speakerId"], "source anchor");
    assert(axes.includes(anchor.axis) && !anchors.has(anchor.axis), "Unexpected or duplicate axis anchor");
    assert.equal(anchor.speakerId, q.person, "Source passage attributed to a different person");
    assert(["context","quote"].includes(anchor.kind) && Number.isSafeInteger(anchor.offset) && anchor.offset >= 0, "Invalid source position");
    assert.equal(timestamp(anchor.checkedAt), timestamp(source.checkedAt), "Anchor belongs to a different source capture");
    anchors.set(anchor.axis, anchor);
  }
  const excerpts = new Set();
  for (const name of axes) {
    const axis = record.axes[name];
    fields(axis, ["score", "rationale", "excerpt", "sourceUrl", "locator"], name);
    bounded(axis.rationale, 220, name + " rationale");
    assert(/[가-힣]/u.test(axis.rationale), "Korean explanation required");
    assert(typeof axis.locator === "string" && axis.locator.length <= 800, "Invalid axis locator");
    const anchor = anchors.get(name);
    if (axis.score === null) {
      assert.equal(axis.excerpt, "", "Unscored axis cannot cite an excerpt");
      assert(!anchor, "Unscored axis has a scored anchor");
      assert.equal(axis.sourceUrl, "", "Unscored axis has a source link");
      assert.equal(axis.locator, "", "Unscored axis has a source locator");
      continue;
    }
    assert(Number.isInteger(axis.score) && Math.abs(axis.score) <= 2, "Axis score out of range");
    assert.equal(axis.sourceUrl, source.url, "Axis source differs from its receipt");
    bounded(axis.excerpt, 550, "evidence excerpt");
    assert(axis.excerpt.trim().split(/\s+/u).length <= 25 && /[a-z]/i.test(axis.excerpt), "Expected a short English excerpt");
    assert(axis.locator.trim() && anchor?.locator === axis.locator && anchor.excerptHash === digest(axis.excerpt), "Missing matching axis anchor");
    excerpts.add(axis.excerpt);
    if (anchor.kind === "quote") {
      // Python records Unicode character offsets in the whitespace-flattened
      // transcript. JS string offsets count UTF-16 units instead.
      const chars = Array.from(q.en.trim().replace(/\s+/gu, " "));
      const length = Array.from(axis.excerpt).length;
      const atOffset = chars.slice(anchor.offset, anchor.offset + length).join("");
      assert.equal(normalized(atOffset), normalized(axis.excerpt), "Excerpt does not match the reviewed quotation at its offset");
    }
  }
  // Recreate the reviewer's public verdict independently of the mutable axes.
  // A changed score cannot reuse the prior role output and its receipt.
  const scores = Object.fromEntries(axes.map(name => [name, String(record.axes[name].score ?? "unknown")]));
  assert.equal(stages.review.outputHash, digest({decision: "approved", scores, reason: stages.review.reason}), "Reviewer approved different scores");
  assert([...excerpts].reduce((total, snippet) => total + snippet.trim().split(/\s+/u).length, 0) <= 25, "Combined source excerpts exceed 25 words");
}

// Only this projection is consumed by Astro. Model output, stage receipts and
// raw retrieval diagnostics never enter the rendered page or client data.
export function publicAnalysis(record) {
  return { quoteId: record.quoteId, analyzedAt: record.analyzedAt, axes: record.axes };
}
