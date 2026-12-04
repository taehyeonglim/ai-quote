import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { digest } from "../src/data/editorial-evidence.mjs";
import { currentAnalysis, publicAnalysis, rubricVersion, validateAnalysis } from "../src/data/analysis.mjs";
import { checkAnalysisHtml, validateBundle } from "../scripts/check-analysis.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const rubric = rubricVersion(file => readFileSync(path.join(root, "harness/agent_specs", file), "utf8"));
const q = {id:"analysis-test", person:"yann-lecun", date:"2026-01-01", dateKind:"발언일", topic:"접근",
  en:"Opening access permits more approaches.", ko:"접근을 개방하면 더 많은 접근법이 가능해진다.",
  context:"회귀 검사용 발언", source:"테스트 발언록", url:"https://example.org/interview",
  sharedUrl:"https://example.org/post", sharedLabel:"공유글", sharedDate:"2026-01-01"};
const now = "2026-01-02T00:00:00Z";
const stage = (decision, role) => ({decision, inputHash:digest([role,"inputs"]), outputHash:digest([role,"output"]), reason:"독립 검토"});
const proof = {quoteId:q.id, quoteDigest:digest(q), decision:"verified", checkedAt:now, reason:"발언과 공유 경로의 독립 검증",
  sources:[q.url,q.sharedUrl].map(url => ({url, checkedAt:now, status:"ok", sha256:digest(url), excerpt:q.en, locator:"Paragraph 2"})),
  stages:{research:stage("found","research"), verify:{...stage("pass","verify"),
    checks:{wording:"pass",speaker:"pass",date:"pass",sharing:"pass",timestamp:"not_applicable"}},
    edit:stage("draft","edit"), review:stage("pass","review")}};
function sign(record) {
  const {analysisDigest, ...payload} = record;
  return {...payload, analysisDigest:digest(payload)};
}
function fixture() {
  const reason = "개방성 근거를 독립 확인했다.";
  const excerpt = "Opening access";
  return sign({quoteId:q.id, quoteDigest:digest(q), rubricVersion:rubric, analyzedAt:now,
    axes:{
      openness:{score:1,rationale:"접근 개방을 지지한다.",excerpt,sourceUrl:q.url,locator:"Paragraph 2"},
      outlook:{score:null,rationale:"인간과 사회에 대한 효과는 언급하지 않는다.",excerpt:"",sourceUrl:"",locator:""}},
    source:{url:q.url,fetchedUrl:q.url,checkedAt:now,sha256:digest("body"),reviewHash:digest("body"),anchors:[
      {axis:"openness",kind:"quote",excerptHash:digest(excerpt),offset:0,locator:"Paragraph 2",checkedAt:now,speakerId:q.person}]},
    stages:{analysis:stage("proposed","analysis"),review:{...stage("approved","review"),reason,
      outputHash:digest({decision:"approved",scores:{openness:"1",outlook:"unknown"},reason})}}});
}

test("only independently reviewed analyses for the current quote and rubric are public", () => {
  const record = fixture();
  validateAnalysis(q, proof, record, rubric);
  assert.deepEqual(Object.keys(publicAnalysis(record)).sort(), ["analyzedAt","axes","quoteId"]);
  for (const candidate of [{...q, ko:"수정됨"}, {...q,status:"rechecking"}, {...q,status:"withdrawn"}]) {
    assert(!currentAnalysis(candidate, proof, record, rubric));
  }
  assert(!currentAnalysis(q, null, record, rubric));
  assert(!currentAnalysis(q, {...proof,decision:"rechecking"}, record, rubric));
  assert(!currentAnalysis(q, proof, record, digest("old rubric")));
  assert.throws(() => validateBundle({quotes:[q],evidence:{[q.id]:proof},analyses:[record,record]}, rubric), /Duplicate/);
  const edits = [
    r=>{r.axes.openness.score=0;}, r=>{r.source.url=q.sharedUrl;}, r=>{r.source.anchors[0].speakerId="unknown";},
    r=>{r.axes.openness.locator="other";}, r=>{r.source.anchors[0].offset++;}, r=>{r.source.anchors=[];},
    r=>{r.stages.review.decision="revise";}, r=>{r.rawTranscript=q.en;}, r=>{r.axes.outlook.excerpt=q.en;},
    r=>{r.axes.openness.rationale="English only";}, r=>{r.source.checkedAt="2100-01-01T00:00:00Z";},
  ];
  for (const edit of edits) {
    const r=fixture();
    edit(r);
    assert.throws(() => validateAnalysis(q,proof,sign(r),rubric));
  }
});

test("release gates match rendered axis scores, context, archive links and counts", () => {
  const record=fixture(), {openness,outlook}=record.axes;
  const page = [
    '<b data-total>1</b><b data-paired-total>0</b><b data-single-count>1</b>',
    `<details id="quote-${q.id}" data-analysis-id="${q.id}">${q.ko}<a href="/ai-quote/quotes/${q.id}/">발언</a>`,
    `<section data-axis="openness" data-score="1"><p>${openness.rationale}</p><a href="${q.url}">${openness.excerpt}</a>${openness.locator}</section>`,
    `<section data-axis="outlook" data-score="unknown">${outlook.rationale}</section></details>`,
  ].join("");
  const items=[{quote:q,analysis:record}];
  checkAnalysisHtml(page,items);
  for (const [from,to] of [["data-total>1","data-total>2"], ['data-score="1"','data-score="0"'], [openness.excerpt,"wrong"]]) {
    assert.throws(()=>checkAnalysisHtml(page.replace(from,to),items));
  }
  assert.throws(()=>checkAnalysisHtml(page,[]));
});

test("base-branch analysis path gate rejects mixed code, links and deletion", t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"aiquote-analysis-pr-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const git=(...args)=>execFileSync("git",args,{cwd,encoding:"utf8"}).trim();
  const commit=()=>{git("add","-A");git("commit","-qm","fixture");return git("rev-parse","HEAD");};
  git("init","-q"); git("config","user.email","fixture@example.org");git("config","user.name","Fixture");
  writeFileSync(path.join(cwd,"README"),"fixture"); const base=commit();
  const dir=path.join(cwd,"editorial/analysis");
  mkdirSync(dir,{recursive:true});
  const file=path.join(dir,"valid.json");writeFileSync(file,"{}");const good=commit();
  const check=(a,b)=>spawnSync(process.execPath,[path.join(root,"scripts/check-analysis.mjs"),"--paths",a,b],{cwd,encoding:"utf8"});
  assert.equal(check(base,good).status,0);
  writeFileSync(path.join(cwd,"README"),"injected");const mixed=commit();assert.notEqual(check(base,mixed).status,0);
  rmSync(file);symlinkSync("../../README",file);const link=commit();assert.notEqual(check(mixed,link).status,0);
  rmSync(file);assert.notEqual(check(link,commit()).status,0);
});
