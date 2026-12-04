import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { completeEdition, projectAnalysis, validateEdition, validatePlacement } from "../src/data/analysis.mjs";
import { isCardEligible } from "../src/data/card.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";

const definitionFile = "editorial/editions/current.json";
const placementDir = "editorial/placements/";
const quoteFile = "src/data/quotes.json";
const pathPattern = /^editorial\/placements\/[a-z0-9]+(?:-[a-z0-9]+)*\.json$/;
const read = file => readFileSync(file, "utf8");
const json = file => JSON.parse(read(file));
const capture = bytes => createHash("sha256").update(bytes).digest("hex");
const git = (...args) => execFileSync("git", args, {encoding:"utf8", maxBuffer:16_000_000});
const evidencePath = id => "editorial/evidence/" + id + ".json";

const spec = file => read(new URL("../harness/agent_specs/" + file, import.meta.url));
function roleDigest(roles) {
  return digest(["1", ...roles.map(role => [role, spec(role + ".md"), JSON.parse(spec(role + ".schema.json"))])]);
}
export function methods() {
  const placement = roleDigest(["placement-classify","placement-review"]);
  const paired = "placement-paired";
  return {induction:roleDigest(["induction-code","induction-synthesize","induction-critic"]), placement,
    paired:digest([placement,"paired-evidence-1",paired,spec(paired+".md"),JSON.parse(spec(paired+".schema.json"))])};
}

function episode(q) {
  const host = new URL(q.url).hostname.toLowerCase().replace(/^www\./, "");
  if (["x.com","twitter.com","threads.net","threads.com"].includes(host)) return ["social", q.person, q.date];
  const route = q.url.replace(/^https?:\/\/[^/?#]*/i, "").split("#")[0];
  const split = route.indexOf("?");
  return ["event", host, (split < 0 ? route : route.slice(0,split)).replace(/\/+$/, ""), split < 0 ? "" : route.slice(split+1)];
}

export function validateBundle({quotes, evidence, edition, placements, newEdition}, activeMethods = methods()) {
  assert.equal(typeof newEdition, "boolean", "Specify whether the edition is being replaced");
  validateEdition(edition);
  assert(Array.isArray(placements) && placements.length > 0, "Empty placement batch");
  const eligible = new Map(quotes.filter(q => isCardEligible(q, evidence[q.id])).map(q => [q.id,q]));
  assert.equal(new Set(quotes.map(q => q.id)).size, quotes.length, "Duplicate quote ID");
  const originals = [...eligible.values()].filter(q => edition.snapshot[q.id] === digest(q));
  const families = new Map();
  for (const q of originals.sort((a,b) => a.id < b.id ? -1 : 1)) {
    const key = digest(episode(q));
    if (!families.has(key)) families.set(key, edition.clusters[q.id]);
  }
  const family = q => {
    if (edition.snapshot[q.id] === digest(q)) return edition.clusters[q.id];
    const key = digest(episode(q));
    return families.get(key) ?? "family-" + key.slice(0,16);
  };
  const seen = new Set();
  for (const row of placements) {
    const q = eligible.get(row.quoteId);
    assert(q && !seen.has(q.id), "Ineligible or repeated placement");
    seen.add(q.id);
    validatePlacement(q, evidence[q.id], row, edition);
    const paired = Object.values(row.axes).some(axis => Object.hasOwn(axis,"also"));
    assert.equal(row.methodVersion, paired ? activeMethods.paired : activeMethods.placement, "Placement used a different installed method");
    assert.equal(row.familyId, family(q), "Wrong dependence family");
    const target = row.comparison.quoteId;
    if (target) {
      const other = eligible.get(target);
      assert(other && digest(other) === row.comparison.quoteDigest && family(other) !== row.familyId, "Comparison must cite another verified family and exact revision");
    } else {
      assert(![...eligible.values()].some(other => family(other) !== row.familyId), "Missing independent comparison");
    }
  }
  if (newEdition) {
    assert.equal(edition.method.algorithmDigest, activeMethods.induction, "Unsupported induction method");
    const snapshot = Object.fromEntries([...eligible].map(([id,q]) => [id,digest(q)]));
    assert.deepEqual(edition.snapshot, snapshot, "Definition must describe the complete verified corpus");
    assert.equal(seen.size, eligible.size, "The edition and its full set of placements must publish together");
    for (const axis of edition.axes) {
      const supports = sign => placements.filter(row => Math.sign(row.axes[axis.id].score ?? 0) === sign);
      assert(supports(-1).length && supports(1).length, "Axis lacks ground truth on both sides: " + axis.id);
      for (const [kind,sign] of [["low",-1],["high",1]]) {
        const grounded = new Set(supports(sign).map(row => row.quoteId));
        const disagreements = axis.representatives[kind].filter(id => !grounded.has(id));
        if (disagreements.length) console.warn("Induction nominees omitted after placement review", axis.id, kind, disagreements.join(", "));
      }
    }
  }
}

function diffPaths(base, head) {
  for (const commit of [base, head]) assert.match(commit ?? "", /^[a-f0-9]{40}$/);
  const files = git("diff","--no-renames","--name-only","-z",base,head,"--").split("\0").filter(Boolean);
  assert(files.length && files.every(file => file === definitionFile || pathPattern.test(file)), "Analysis PR may change only the active definition and placement records");
  for (const file of files) {
    assert(git("ls-tree",head,"--",file).startsWith("100644 blob "), "Analysis artifacts must be regular files");
    const limit = file === definitionFile ? 8_000_000 : 32_768;
    assert(Number(git("cat-file","-s",head + ":" + file)) <= limit, "Oversized analysis artifact");
  }
  return files;
}

const htmlText = s => s.replace(/&(?:lt|gt|amp|quot|#39|#x27);/gi, entity =>
  ({"&lt;":"<","&gt;":">","&amp;":"&","&quot;":'"',"&#39;":"'","&#x27;":"'"})[entity.toLowerCase()]);

export function checkAnalysisHtml(html, {edition, analysisRecords}) {
  const rows = [...html.matchAll(/<details\b[^>]* data-analysis-id="([^"]+)"[^>]*>[\s\S]*?<\/details>/g)];
  assert.deepEqual(rows.map(row => row[1]).sort(), analysisRecords.map(({quote}) => quote.id).sort(), "Stale or missing analysis rows");
  const count = html.match(/<b\b[^>]* data-total(?:="")?(?:\s[^>]*)?>\s*(\d+)\s*<\/b>/);
  assert(count && Number(count[1]) === analysisRecords.length, "Unexpected public placement count");
  const id = html.match(/\bdata-edition="([^"]+)"/)?.[1] ?? null;
  assert.equal(id, edition?.id ?? null, "Wrong edition on analysis page");
  if (!edition) return;
  const decoded = htmlText(html);
  for (const key of ["summary","changeSummary","rivalReading","limitations"])
    assert(decoded.includes(edition.method[key]), "Missing derivation evidence: " + key);
  const criteria = [...html.matchAll(/<details\b[^>]* id="criterion-([^"]+)"[^>]*>[\s\S]*?<\/details>/g)];
  assert.deepEqual(criteria.map(match => match[1]), edition.axes.map(a => a.id), "Wrong public axis definitions");
  for (const [index, axis] of edition.axes.entries()) {
    const criterion = criteria[index][0];
    const content = htmlText(criterion);
    assert([axis.title,axis.question,axis.low,axis.high,axis.lowRule,axis.highRule,axis.exclusions,axis.boundary]
      .every(label => content.includes(label)), "Missing public dimension definition");
    const refs = [...criterion.matchAll(/<div\b[^>]* data-representative-role="([^"]+)"[^>]*>([\s\S]*?)<\/div>/g)];
    const published = Object.fromEntries(refs.map(([,role,body]) => [role,
      [...body.matchAll(/href="#quote-([a-z0-9-]+)"/g)].map(match => match[1])]));
    const expected = Object.fromEntries(Object.entries(axis.representatives).filter(([,ids]) => ids.length));
    assert.deepEqual(published, expected, "Stale or incorrect examples for dimension " + axis.id);
  }
  const byId = new Map(analysisRecords.map(entry => [entry.quote.id, entry]));
  for (const [row, id] of rows) {
    const {quote, analysis} = byId.get(id);
    const text = htmlText(row);
    assert(row.includes('id="quote-' + id + '"') && text.includes(quote.ko) && row.includes('href="/ai-quote/quotes/' + id + '/"'), "Unbound quote detail");
    const parts = [...row.matchAll(/<section\b[^>]* data-axis="([^"]+)"[^>]*>[\s\S]*?<\/section>/g)];
    assert.deepEqual(parts.map(part => part[1]), edition.axes.map(axis => axis.id), "Wrong public dimensions");
    for (const [section, name] of parts) {
      const axis = analysis.axes[name];
      const axisRow = htmlText(section);
      assert(axisRow.includes('data-score="' + (axis.score ?? "unknown") + '"') && axisRow.includes(axis.rationale), "Incorrect public axis score or rationale");
      const passages = [...section.matchAll(/<div\b[^>]* data-evidence-part="([^"]+)"[^>]*>[\s\S]*?<\/div>/g)];
      const expected = axis.score === null ? [] : [["primary",axis],...(axis.also ? [["also",axis.also]] : [])];
      assert.deepEqual(passages.map(match => match[1]), expected.map(([label]) => label), "Wrong number or order of excerpt blocks");
      for (const [index, [,part]] of expected.entries()) {
        const content = htmlText(passages[index][0]);
        assert(content.includes(part.excerpt) && content.includes(part.locator) && content.includes('href="' + part.sourceUrl + '"'), "Missing separate source passage or locator");
      }
    }
    assert.equal(row.match(/\bdata-comparison="([^"]+)"/)?.[1] ?? null, analysis.comparison?.quoteId ?? null, "Wrong comparison");
    if (analysis.comparison) assert(text.includes(analysis.comparison.reason), "Comparison explanation missing");
  }
  for (const match of html.matchAll(/href="#quote-([a-z0-9-]+)"/g)) assert(byId.has(match[1]), "Link to ineligible analysis row");
}

function checkoutData() {
  const quotes = json(quoteFile);
  const evidence = Object.fromEntries(quotes.filter(q => existsSync(evidencePath(q.id))).map(q => [q.id,json(evidencePath(q.id))]));
  const edition = existsSync(definitionFile) ? json(definitionFile) : null;
  const placements = {};
  for (const name of existsSync(placementDir) ? readdirSync(placementDir) : []) {
    assert(pathPattern.test(placementDir + name), "Unexpected placement filename");
    const record = json(placementDir + name);
    assert.equal(name, record.quoteId + ".json", "Filename and placement ID differ");
    placements[record.quoteId] = record;
  }
  return {quotes,evidence,edition,placements};
}

export function checkAnalysisRelease() {
  const {quotes,evidence,edition,placements} = checkoutData();
  // A definition enters Pages only with its original classification pack.
  // Subsequent quote edits invalidate its public presentation independently.
  if (edition) {
    validateEdition(edition);
    assert(completeEdition(edition, placements), "Incomplete edition pack");
  }
  const view = projectAnalysis(quotes, evidence, edition, placements);
  const analyses = Object.fromEntries(view.analysisRecords.map(({quote}) => [quote.id,digest(placements[quote.id])]));
  const html = readFileSync("dist/analysis/index.html");
  checkAnalysisHtml(html.toString("utf8"), view);
  for (const q of quotes) {
    const link = read("dist/quotes/" + q.id + "/index.html").match(/<a\b[^>]*href="\/ai-quote\/analysis\/#quote-[^"]+"[^>]*>/g) ?? [];
    assert.equal(link.length, Object.hasOwn(analyses,q.id) ? 1 : 0, "Incorrect analysis link on " + q.id);
    if (link.length) assert(link[0].includes('#quote-' + q.id + '"') && link[0].includes('data-analysis-edition="' + edition.id + '"'), "Incorrect edition backlink");
  }
  const algorithm = methods();
  return {analyses, analysisHtml:capture(html), analysisEdition:edition?.id ?? null,
    analysisEditionDigest:edition?.editionDigest ?? null, analysisPlacementMethod:algorithm.placement, analysisPairedPlacementMethod:algorithm.paired, analysisInductionMethod:algorithm.induction};
}

function run() {
  const [mode, base, head] = process.argv.slice(2);
  if (mode === "--bundle") return validateBundle(json(0));
  assert(["--paths","--pr"].includes(mode), "Use --bundle, --paths BASE HEAD, or --pr BASE HEAD");
  const files = diffPaths(base,head);
  if (mode === "--paths") return;
  assert.equal(git("rev-parse","HEAD").trim(), head, "CI must build the exact candidate revision");
  const data = checkoutData();
  const changed = files.filter(p => p !== definitionFile).map(p => json(p));
  const newEdition = files.includes(definitionFile);
  if (newEdition) {
    const previous = git("log","--format=%H",base,"--",definitionFile).trim().split(/\s+/).filter(Boolean);
    for (const past of previous) {
      const prior = JSON.parse(git("show",past + ":" + definitionFile));
      if (prior.id === data.edition.id) assert.deepEqual(prior, data.edition, "Cannot redefine an immutable edition ID");
    }
  }
  validateBundle({...data, placements:changed, newEdition});
  const release = checkAnalysisRelease();
  for (const row of changed) assert.equal(release.analyses[row.quoteId], digest(row), "Changed placement missing from deployed view");
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) run();
