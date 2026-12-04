import assert from "node:assert/strict";
import { createHash } from "node:crypto";

const digestPattern = /^[a-f0-9]{64}$/;
const slugPattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const checks = ["speaker", "wording", "date", "sharing", "timestamp"];
const siteKeys = new Set(["id", "person", "date", "dateKind", "topic", "ko", "en", "context",
  "source", "url", "sharedUrl", "sharedDate", "sharedLabel", "video", "seconds",
  "status", "reviewNote", "reviewUrl"]);
const hash = (text) => createHash("sha256").update(text).digest("hex");
export const status = (q) => q.status ?? "published";
export const normalized = (s) => s.normalize("NFKC").replace(/[’‘]/g, "'")
  .replace(/[“”]/g, '"').replace(/\s+/g, " ").trim().toLowerCase();
const stable = (v) => Array.isArray(v) ? v.map(stable) :
  (v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map(k => [k, stable(v[k])])) : v);
export const digest = (q) => hash(JSON.stringify(stable(q)));

function https(url) {
  const u = new URL(url);
  assert(u.protocol === "https:" && !u.username && !u.password, "HTTPS source URL required");
}
function short(s, message, limit = 2000) {
  assert(typeof s === "string" && s.trim().length > 0 && s.length <= limit, message);
}
function originKey(link) {
  const url = new URL(link);
  url.hostname = url.hostname.toLowerCase().replace(/^www\./, "");
  url.pathname = url.pathname.replace(/\/+$/, "");
  url.hash = "";
  for (const key of [...url.searchParams.keys()]) {
    if (key.startsWith("utm_") || ["fbclid", "ref_src"].includes(key)) url.searchParams.delete(key);
  }
  url.searchParams.sort();
  return url.href;
}

function postKey(link) {
  const url = new URL(link);
  const host = url.hostname.toLowerCase().replace(/^www\./, "");
  const path = url.pathname;
  let match;
  if (["x.com", "twitter.com", "mobile.twitter.com"].includes(host) && (match = path.match(/\/status\/(\d+)(?:\/|$)/))) return "x:" + match[1];
  if (host === "redd.it" && (match = path.match(/^\/([a-z0-9]+)\/?$/))) return "reddit:" + match[1];
  if (["reddit.com", "old.reddit.com"].includes(host) && (match = path.match(/\/comments\/([a-z0-9]+)(?:\/|$)/))) return "reddit:" + match[1];
  if (["threads.com", "threads.net"].includes(host) && (match = path.match(/\/(?:t|post)\/([A-Za-z0-9_-]+)(?:\/|$)/))) return "threads:" + match[1];
  if (host === "news.ycombinator.com" && path === "/item" && /^\d+$/.test(url.searchParams.get("id") ?? "")) return "hn:" + url.searchParams.get("id");
  if (host === "bsky.app" && /^\/profile\/[^/]+\/post\/[^/]+\/?$/.test(path)) return originKey(link);
  throw new Error("Missing distinct social post identifier");
}

function additionalSharesFor(canonical, routes) {
  assert(Array.isArray(routes), "Invalid additional sharing receipts");
  if (!routes.length) return;
  const seen = new Set([postKey(canonical.sharedUrl)]);
  for (const {quote, evidence} of routes) {
    assert(quote && evidence && !("additionalShares" in evidence), "Missing independent share receipt");
    assert(evidence.decision === "verified" && status(quote) === "published", "Additional share must pass independent verification");
    assert.equal(quote.person, canonical.person);
    assert.equal(normalized(quote.en), normalized(canonical.en), "Additional share refers to different wording");
    assert.equal(originKey(quote.url), originKey(canonical.url), "Additional share refers to a different event");
    assert.equal(quote.date, canonical.date);
    assert.equal(quote.dateKind, canonical.dateKind);
    assert(/^\d{4}-\d{2}-\d{2}$/.test(quote.sharedDate) && new Date(quote.sharedDate).toISOString().slice(0,10) === quote.sharedDate, "Invalid secondary share date");
    const key = postKey(quote.sharedUrl);
    assert(!seen.has(key), "Duplicate social post");
    seen.add(key);
    evidenceFor(quote, null, evidence);
  }
}

export function evidenceFor(q, before, evidence) {
  if (evidence.additionalShares !== undefined) additionalSharesFor(q, evidence.additionalShares);
  assert.equal(evidence.quoteId, q.id);
  assert.equal(evidence.quoteDigest, digest(q), "Evidence belongs to a different quote revision");
  assert.equal(evidence.decision, { published: "verified", rechecking: "rechecking", withdrawn: "withdrawn" }[status(q)]);
  assert(Number.isFinite(Date.parse(evidence.checkedAt)), "Missing evidence timestamp");
  short(evidence.reason, "Missing editorial reason");
  assert(Array.isArray(evidence.sources) && evidence.sources.length > 0, "Missing sources");
  const keys = new Set(Object.keys(q));
  assert([...keys].every(k => siteKeys.has(k)), "Unexpected quote field");
  for (const k of ["id","person","date","dateKind","topic","ko","en","context","source","url","sharedUrl","sharedDate","sharedLabel"])
    short(q[k], "Missing field " + k);
  assert(slugPattern.test(q.id));
  https(q.url); https(q.sharedUrl); if (q.video) https(q.video);
  const sources = evidence.sources;
  for (const s of sources) {
    https(s.url);
    if (s.fetchedUrl) https(s.fetchedUrl);
    assert(["ok", "unavailable"].includes(s.status), "Invalid source status");
    assert(Number.isFinite(Date.parse(s.checkedAt)), "Missing source capture time");
    if (s.status === "ok") {
      assert(digestPattern.test(s.sha256), "Missing source capture hash");
      short(s.locator, "Missing source locator");
    }
    if (s.excerpt) short(s.excerpt, "Evidence excerpt is too long", 2200);
  }
  const stages = evidence.stages;
  assert(stages && typeof stages === "object" && Object.keys(stages).length, "Missing stage receipts");
  for (const s of Object.values(stages)) {
    short(s.reason, "Stage has no reason");
    assert(digestPattern.test(s.inputHash) && digestPattern.test(s.outputHash), "Missing stage hashes");
  }
  if (evidence.decision === "verified") {
    assert.equal(stages.research?.decision, "found");
    assert.equal(stages.verify?.decision, "pass");
    assert.equal(stages.edit?.decision, "draft");
    assert.equal(stages.review?.decision, "pass");
    for (const check of checks) {
      const verdict = stages.verify.checks?.[check];
      assert(verdict === "pass" || (check === "timestamp" && q.seconds === undefined && verdict === "not_applicable"), "Fact check failed: " + check);
    }
    assert(sources.some(s => s.status === "ok" && !s.intermediary && s.url === q.url && normalized(s.excerpt || "").includes(normalized(q.en))), "Primary source does not contain the approved excerpt");
    assert(sources.some(s => s.status === "ok" && !s.intermediary && s.url === q.sharedUrl && s.excerpt?.trim()), "Missing sharing evidence");
    return;
  }
  assert(before, "Unverified new candidates cannot enter the archive");
  const content = ({status, reviewNote, reviewUrl, ...rest}) => rest;
  assert.deepEqual(content(before), content(q), "Status notice may not replace quote content");
  short(q.reviewNote, "Status notice must explain its evidence");
  https(q.reviewUrl);
  assert(sources.some(s => s.url === q.reviewUrl || s.fetchedUrl === q.reviewUrl), "Notice URL is missing from evidence");
  if (evidence.decision === "rechecking") {
    const accessIssue = sources.some(s => [q.url, q.sharedUrl, q.video].includes(s.url)
      && (s.status === "unavailable" || s.intermediary));
    assert(accessIssue || stages.verify?.decision === "access_limited", "Missing access-failure evidence");
  } else {
    assert.equal(stages.research?.decision, "misquoted");
    assert.equal(stages.verify?.decision, "conflict");
    assert(["speaker", "wording", "date"].some(c => stages.verify.checks?.[c] === "fail"));
    assert(sources.some(s => s.status === "ok" && !s.intermediary && s.excerpt?.trim()), "Missing positive contradiction evidence");
  }
}
