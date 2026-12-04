import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { axes, currentAnalysis, rubricVersion, validateAnalysis } from "../src/data/analysis.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";

const dir = "editorial/analysis/";
const quoteFile = "src/data/quotes.json";
const pathPattern = /^editorial\/analysis\/[a-z0-9]+(?:-[a-z0-9]+)*\.json$/;
const read = file => readFileSync(file, "utf8");
const json = file => JSON.parse(read(file));
const version = () => rubricVersion(name => read(new URL("../harness/agent_specs/" + name, import.meta.url)));
const capture = bytes => createHash("sha256").update(bytes).digest("hex");
const git = (...args) => execFileSync("git", args, {encoding: "utf8", maxBuffer: 8_000_000});

export function validateBundle({quotes, evidence, analyses}, rubric = version()) {
  assert(Array.isArray(analyses) && analyses.length && analyses.length <= 64, "Expected an analysis batch");
  const catalog = new Map(quotes.map(q => [q.id, q]));
  assert.equal(catalog.size, quotes.length, "Duplicate quote ID");
  const seen = new Set();
  for (const record of analyses) {
    assert(!seen.has(record.quoteId), "Duplicate analysis ID");
    seen.add(record.quoteId);
    validateAnalysis(catalog.get(record.quoteId), evidence[record.quoteId], record, rubric);
  }
}

function diffPaths(base, head) {
  for (const commit of [base, head]) assert.match(commit ?? "", /^[a-f0-9]{40}$/);
  const files = git("diff", "--no-renames", "--name-only", "-z", base, head, "--").split("\0").filter(Boolean);
  assert(files.length && files.length <= 64 && files.every(file => pathPattern.test(file)), "Analysis PR must contain only analysis records");
  for (const file of files) {
    assert(git("ls-tree", head, "--", file).startsWith("100644 blob "), "Analysis must be a regular file");
    assert(Number(git("cat-file", "-s", head + ":" + file)) <= 32_768, "Oversized analysis record");
  }
  return files;
}

const htmlText = (s) => s.replace(/&(?:lt|gt|amp|quot|#39|#x27);/gi, entity =>
  ({"&lt;":"<","&gt;":">","&amp;":"&","&quot;":'"',"&#39;":"'","&#x27;":"'"})[entity.toLowerCase()]);
function count(html, attribute, expected) {
  const actual = html.match(new RegExp('<b\\b[^>]* ' + attribute + '(?:="")?(?:\\s[^>]*)?>\\s*(\\d+)\\s*</b>'));
  assert(actual && Number(actual[1]) === expected, "Analysis page count disagrees: " + attribute);
}

export function checkAnalysisHtml(html, entries) {
  const rows = [...html.matchAll(/<details\b[^>]* data-analysis-id="([^"]+)"[^>]*>[\s\S]*?<\/details>/g)];
  assert.deepEqual(rows.map(row => row[1]).sort(), entries.map(({quote}) => quote.id).sort(), "Stale or missing analysis rows");
  const byId = new Map(entries.map(entry => [entry.quote.id, entry]));
  let paired = 0, single = 0;
  for (const [row, id] of rows) {
    const {quote, analysis} = byId.get(id);
    const text = htmlText(row);
    assert(row.includes('id="quote-' + id + '"') && text.includes(quote.ko) && row.includes('href="/ai-quote/quotes/' + id + '/"'), "Unbound quote detail");
    let available = 0;
    for (const name of axes) {
      const axis = analysis.axes[name];
      const rawAxis = [...row.matchAll(/<section\b[^>]* data-axis="([^"]+)"[^>]*>[\s\S]*?<\/section>/g)].find(match => match[1] === name)?.[0];
      const axisRow = rawAxis && htmlText(rawAxis);
      assert(axisRow && axisRow.includes('data-score="' + (axis.score ?? "unknown") + '"') && axisRow.includes(axis.rationale), "Incorrect public axis score or rationale");

      if (axis.score === null) continue;
      assert(axisRow.includes(axis.excerpt) && axisRow.includes(axis.locator) && axisRow.includes('href="' + axis.sourceUrl + '"'), "Missing axis source or excerpt");
      available++;
    }
    if (available === 2) paired++;
    if (available === 1) single++;
  }
  count(html, "data-total", entries.length);
  count(html, "data-paired-total", paired);
  count(html, "data-single-count", single);
}

export function checkAnalysisRelease() {
  const files = existsSync(dir) ? readdirSync(dir).filter(name => name.endsWith(".json")) : [];
  const rubric = version();
  const quotes = json(quoteFile);
  const byId = new Map(quotes.map(q => [q.id, q]));
  const entries = [], analyses = {};
  for (const file of files) {
    assert(pathPattern.test(dir + file), "Invalid analysis filename");
    const record = json(dir + file);
    assert.equal(file, record.quoteId + ".json", "Filename and analysis ID differ");
    const q = byId.get(record.quoteId);
    const path = "editorial/evidence/" + record.quoteId + ".json";
    const evidence = existsSync(path) ? json(path) : null;
    if (!currentAnalysis(q, evidence, record, rubric)) continue;
    validateAnalysis(q, evidence, record, rubric);
    entries.push({quote: q, analysis: record});
    analyses[q.id] = digest(record);
  }
  const html = readFileSync("dist/analysis/index.html");
  checkAnalysisHtml(html.toString("utf8"), entries);
  for (const q of quotes) {
    const detail = read("dist/quotes/" + q.id + "/index.html");
    assert.equal(detail.includes('href="/ai-quote/analysis/#quote-' + q.id + '"'), Object.hasOwn(analyses, q.id), "Incorrect analysis link on " + q.id);
  }
  return {analyses, analysisHtml: capture(html), analysisRubric: rubric};
}

function run() {
  const [mode, base, head] = process.argv.slice(2);
  if (mode === "--bundle") {
    validateBundle(json(0));
    return;
  }
  assert(["--paths", "--pr"].includes(mode), "Use --bundle, --paths BASE HEAD, or --pr BASE HEAD");
  const files = diffPaths(base, head);
  if (mode === "--paths") return;
  const load = path => JSON.parse(git("show", head + ":" + path));
  const analyses = files.map(file => {
    const record = load(file);
    assert.equal(file, dir + record.quoteId + ".json", "Filename and analysis ID differ");
    return record;
  });
  const evidence = Object.fromEntries(analyses.map(({quoteId}) => [quoteId, load("editorial/evidence/" + quoteId + ".json")]));
  validateBundle({quotes: load(quoteFile), evidence, analyses});
  const release = checkAnalysisRelease();
  for (const record of analyses) assert.equal(release.analyses[record.quoteId], digest(record), "Proposed analysis missing from rendered page");
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) run();
