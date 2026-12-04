import { checkAnalysisRelease } from "./check-analysis.mjs";
import { checkCard, checkCardInventory, checkQuotePreview, checkArchivePreviews } from "./check-card.mjs";
import { digest, evidenceFor, normalized, status } from "../src/data/editorial-evidence.mjs";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const evidenceDir = "editorial/evidence/";
const quoteFile = "src/data/quotes.json";
const read = (file) => JSON.parse(readFileSync(file, "utf8"));
const hash = (text) => createHash("sha256").update(text).digest("hex");
const git = (...args) => execFileSync("git", args, { encoding: "utf8", maxBuffer: 8_000_000 });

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
    const people = read("src/data/people.json");
    for (const item of evidence) {
      const quoteId = item.quoteId;
      const q = after.find(q => q.id === quoteId);
      const person = people.find(p => p.id === q.person);
      const png = checkCard(q, item, person);
      const html = readFileSync("dist/quotes/" + quoteId + "/index.html", "utf8");
      checkQuotePreview(q, png, person, html);
      checkRendered(q, html);
    }
  } else if (mode === "--release") {
    const commit = process.env.GITHUB_SHA;
    assert(/^[a-f0-9]{40}$/.test(commit), "Missing release commit");
    const quotes = {};
    const pending = read("editorial/pending-at-migration.json");
    const people = read("src/data/people.json");
    for (const q of read(quoteFile)) {
      const file = evidenceDir + q.id + ".json";
      const evidence = existsSync(file) ? read(file) : null;
      checkReleaseRecord(q, evidence, pending);
      const html = readFileSync("dist/quotes/" + q.id + "/index.html");
      checkRendered(q, html.toString("utf8"));
      const person = people.find(p => p.id === q.person);
      const png = checkCard(q, evidence, person);
      const preview = checkQuotePreview(q, png, person, html.toString("utf8"));
      quotes[q.id] = {record: digest(q), html: hash(html), png, preview};
    }
    checkCardInventory(quotes);
    checkArchivePreviews(quotes);
    writeFileSync("dist/editorial-release.json", JSON.stringify({commit, quotes, ...checkAnalysisRelease()}));
  } else {
    throw Error("Use --bundle, --paths BASE HEAD, --pr BASE HEAD, or --release");
  }
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) run();
