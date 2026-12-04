import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const evidenceDir = "editorial/evidence/";
const quoteFile = "src/data/quotes.json";
const digestPattern = /^[a-f0-9]{64}$/;
const slugPattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const checks = ["speaker", "wording", "date", "sharing", "timestamp"];
const siteKeys = new Set(["id", "person", "date", "dateKind", "topic", "ko", "en", "context",
  "source", "url", "sharedUrl", "sharedDate", "sharedLabel", "video", "seconds",
  "status", "reviewNote", "reviewUrl"]);
const hash = (text) => createHash("sha256").update(text).digest("hex");
const read = (file) => JSON.parse(readFileSync(file, "utf8"));
const git = (...args) => execFileSync("git", args, { encoding: "utf8", maxBuffer: 8_000_000 });
const status = (q) => q.status ?? "published";
const normalized = (s) => s.normalize("NFKC").replace(/[’‘]/g, "'")
  .replace(/[“”]/g, '"').replace(/\s+/g, " ").trim().toLowerCase();
const stable = (v) => Array.isArray(v) ? v.map(stable) :
  (v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map(k => [k, stable(v[k])])) : v);
const digest = (q) => hash(JSON.stringify(stable(q)));

function https(url) {
  const u = new URL(url);
  assert(u.protocol === "https:" && !u.username && !u.password, "HTTPS source URL required");
}
function short(s, message, limit = 2000) {
  assert(typeof s === "string" && s.trim().length > 0 && s.length <= limit, message);
}
function evidenceFor(q, before, evidence) {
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

export function validateBundle(base, next, records) {
  const before = new Map(base.map(q => [q.id, q]));
  const after = new Map(next.map(q => [q.id, q]));
  assert.equal(after.size, next.length, "Duplicate quote ID");
  assert(records.length > 0 && records.length <= 32, "Empty or oversized editorial batch");
  const changed = new Set();
  for (const e of records) {
    assert(!changed.has(e.quoteId), "Duplicate evidence ID");
    changed.add(e.quoteId);
    assert(after.has(e.quoteId), "Evidence has no quote");
    evidenceFor(after.get(e.quoteId), before.get(e.quoteId), e);
  }
  for (const old of base) assert(after.has(old.id), "Existing quote URL must be retained");
  for (const q of next) {
    if (!changed.has(q.id)) assert.deepEqual(q, before.get(q.id), "Content changed without evidence");
  }
  assert.deepEqual(next.filter(q => before.has(q.id)).map(q => q.id), base.map(q => q.id), "Existing records reordered");
  const seen = new Set();
  for (const q of next) {
    if (status(q) === "withdrawn") continue;
    const key = q.person + "\0" + normalized(q.en);
    assert(!seen.has(key), "Duplicate speaker and wording");
    seen.add(key);
  }
}

function diffPaths(base, head) {
  const paths = git("diff", "--no-renames", "--name-only", "-z", base, head, "--").split("\0").filter(Boolean);
  assert(paths.length && paths.every(path => path === quoteFile || /^editorial\/evidence\/[a-z0-9-]+\.json$/.test(path)), "Editorial PR may modify only quote data and evidence");
  const evidence = paths.filter(p => p.startsWith(evidenceDir));
  assert(evidence.length, "Missing evidence change");
  for (const path of paths)
    assert(git("ls-tree", head, "--", path).startsWith("100644 blob "), "Expected regular file " + path);
  return evidence;
}

function checkRendered(q, html) {
  const decode = (s) => s.replace(/&(?:lt|gt|amp|quot|#39);/g, (entity) =>
    ({"&lt;": "<", "&gt;": ">", "&amp;": "&", "&quot;": '"', "&#39;": "'"})[entity]);
  const nodeText = (tag) => decode(html.match(new RegExp("<"+tag+"(?:\\s[^>]*)?>([\\s\\S]*?)</"+tag+">"))?.[1] ?? "").trim();
  const meta = (name) => {
    const tag = (html.match(/<meta\b[^>]*>/g) || []).find(tag => tag.includes('property="' + name + '"'));
    return decode(tag?.match(/content="([^"]*)"/)?.[1] || "");
  };
  assert(html.includes('data-status="' + status(q) + '"'), "Public status mismatch: " + q.id);
  const canonical = "https://taehyeonglim.github.io/ai-quote/quotes/" + q.id + "/";
  assert.equal(meta("og:url"), canonical);
  const title = nodeText("title");
  const h1 = nodeText("h1");
  if (status(q) === "withdrawn") {
    assert.equal(h1, "발언 정정 안내");
    assert(!title.includes(q.ko) && !meta("og:title").includes(q.ko) && !nodeText("blockquote"), "Withdrawn quote exposed");
  } else {
    assert.equal(h1, q.ko);
    assert.equal(nodeText("blockquote"), q.en);
    assert(title.includes(q.ko) && meta("og:title").includes(q.ko), "Quote missing from sharing metadata");
  }
  if (status(q) !== "published") assert(decode(html).includes(q.reviewNote), "Missing public notice");
}

// These two pre-harness records stayed public pending resolution of the first
// audit. The exception belongs to the exact original text, not to its slug.
export function checkReleaseRecord(record, evidence, pending) {
  if (evidence) {
    evidenceFor(record, record, evidence);
    return;
  }
  assert.equal(
    pending[record.id]?.digest,
    digest(record),
    "Missing verification receipt for this revision: " + record.id,
  );
}

function run() {
  const [mode, baseSha, headSha] = process.argv.slice(2);
  if (mode === "--bundle") {
    const data = JSON.parse(readFileSync(0, "utf8"));
    validateBundle(data.before, data.after, data.evidence);
  } else if (mode === "--pr" || mode === "--paths") {
    assert(/^[a-f0-9]{40}$/.test(baseSha) && /^[a-f0-9]{40}$/.test(headSha));
    const paths = diffPaths(baseSha, headSha);
    if (mode === "--paths") return;
    const before = JSON.parse(git("show", baseSha + ":" + quoteFile));
    const after = JSON.parse(git("show", headSha + ":" + quoteFile));
    const evidence = paths.map(p => {
      const record = JSON.parse(git("show", headSha + ":" + p));
      assert.equal(p, evidenceDir + record.quoteId + ".json");
      return record;
    });
    validateBundle(before, after, evidence);
    for (const {quoteId} of evidence) {
      const q = after.find(q => q.id === quoteId);
      checkRendered(q, readFileSync("dist/quotes/" + quoteId + "/index.html", "utf8"));
    }
  } else if (mode === "--release") {
    const commit = process.env.GITHUB_SHA;
    assert(/^[a-f0-9]{40}$/.test(commit), "Missing release commit");
    const quotes = {};
    const pending = read("editorial/pending-at-migration.json");
    for (const q of read(quoteFile)) {
      const file = evidenceDir + q.id + ".json";
      checkReleaseRecord(q, existsSync(file) ? read(file) : null, pending);
      const html = readFileSync("dist/quotes/" + q.id + "/index.html");
      checkRendered(q, html.toString("utf8"));
      quotes[q.id] = {record: digest(q), html: hash(html)};
    }
    writeFileSync("dist/editorial-release.json", JSON.stringify({commit, quotes}));
  } else {
    throw Error("Use --bundle, --paths BASE HEAD, --pr BASE HEAD, or --release");
  }
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) run();
