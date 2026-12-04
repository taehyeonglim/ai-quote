import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { digest } from "../src/data/editorial-evidence.mjs";
import { projectAnalysis, snapshotDigest, validateEdition, validatePlacement } from "../src/data/analysis.mjs";
import { checkAnalysisHtml, methods, validateBundle } from "../scripts/check-analysis.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const versions = methods();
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
function sign(record, key) {
  const result = {...record};
  delete result[key];
  result[key] = digest(result);
  return result;
}
function fixture(size=6) {
  const quotes = Array.from({length:size}, (_,i) => ({...q, id:"example-" + i, url:q.url + i, en:q.en + " Case " + i + ".", ko:q.ko + " (사례 " + i + ")"}));
  const evidence = Object.fromEntries(quotes.map(quote => [quote.id, {...proof,quoteId:quote.id,quoteDigest:digest(quote),
    sources:proof.sources.map((s,i) => i ? s : {...s,url:quote.url,excerpt:quote.en})}]));
  const snapshot = Object.fromEntries(quotes.map(quote => [quote.id,digest(quote)]));
  const clusters = Object.fromEntries(quotes.map((quote,i) => [quote.id,"g0" + i]));
  const ids = quotes.map(quote => quote.id);
  const axis = {id:"axis1",title:"접근 범위",question:"누가 접근할 수 있는가?",low:"제한",high:"확장",
    lowRule:"제한된 접근", highRule:"넓은 접근", boundary:"경계의 근거",exclusions:"제외하는 경우",
    representatives:{low:ids.slice(0,2), high:ids.slice(2,4), boundary:ids.slice(4,5), counterexample:ids.slice(5)}};
  const stages = Object.fromEntries(Object.entries({coderA:"coded",coderB:"coded",synthesis:"proposed",critique:"approved"})
    .map(([role,decision]) => [role,{decision,inputHash:digest(role),outputHash:digest([role,decision])}]));
  const method = {version:"1",algorithmDigest:versions.induction,dependenceGroups:size,stages,history:[],
    summary:"자료의 차이를 비교했다.",changeSummary:"첫 공개 판본이다.",limitations:"발언이 제한적이다.",rivalReading:"다른 해석도 가능하다."};
  const corpusDigest = snapshotDigest(snapshot);
  const axes = [axis];
  const refs = new Map(ids.map(id=>[digest([corpusDigest,id]),id]).sort().map(([,id],i)=>[id,"u"+String(i+1).padStart(3,"0")]));
  const {id,representatives,...rawAxis}=axis;
  const blind = {...rawAxis,representatives:Object.fromEntries(Object.entries(representatives).map(([k,v])=>[k,v.map(ref=>refs.get(ref))]))};
  stages.synthesis.outputHash=digest({axes:[blind],overview:method.summary});
  stages.critique.outputHash=digest({decision:"approved",reason:method.limitations,rivalReading:method.rivalReading});
  const edition = sign({id:"corpus-"+digest({corpusDigest,axes,method}).slice(0,12),createdAt:now,
    quoteCount:size,snapshot,clusters,corpusDigest,axes,method},"editionDigest");
  const placements = quotes.map((quote,i) => {
    const score = [-2,-1,1,2,0,null][i%6];
    const other = quotes[(i+1)%quotes.length];
    const excerpt = score === null ? "" : "Opening access";
    const decision = "approved", reason = "이 발언의 원문을 다시 검토했다.";
    const review = {quoteId:quote.id,decision,reason,scores:{axis1:score === null ? "unknown" : String(score)}};
    const record = {quoteId:quote.id,quoteDigest:digest(quote),evidenceDigest:digest(evidence[quote.id]),
      editionId:edition.id,editionDigest:edition.editionDigest,methodVersion:versions.placement,
      analyzedAt:now,familyId:clusters[quote.id],comparison:{quoteId:other.id,quoteDigest:digest(other),reason:"두 발언에서 접근 범위가 다르다."},
      axes:{axis1:{score,rationale:"해당 발언에서 접근의 범위를 검토했다.",excerpt,sourceUrl:excerpt?quote.url:"",locator:excerpt?"Paragraph 2":""}},
      source:{url:quote.url,fetchedUrl:quote.url,checkedAt:now,sha256:digest("body"),reviewHash:digest("body"),
        anchors:excerpt?[{axis:"axis1",kind:"quote",locator:"Paragraph 2",offset:0,excerptHash:digest(excerpt),checkedAt:now,speakerId:quote.person}]:[]},
      stages:{placement:stage("proposed","placement"),review:{...stage(decision,"review"),reason}}};
    if (i === 4) {
      const otherExcerpt="more approaches";
      record.methodVersion=versions.paired;
      record.axes.axis1.also={excerpt:otherExcerpt,sourceUrl:quote.url,locator:"Paragraph 2"};
      record.source.anchors.push({...record.source.anchors[0],part:"also",offset:quote.en.indexOf(otherExcerpt),excerptHash:digest(otherExcerpt)});
    }
    const {quoteId,quoteDigest,evidenceDigest,editionDigest,familyId,axes,comparison}=record;
    const binding=digest({quoteId,quoteDigest,evidenceDigest,editionDigest,familyId,axes,comparison,anchors:record.source.anchors});
    record.stages.review.outputHash=digest({...review,binding});
    return sign(record,"placementDigest");
  });
  return {quotes,evidence,edition,placements,newEdition:true};
}

test("a corpus switch binds all placements to one complete, independent edition", () => {
  const data=fixture();
  validateBundle(data);
  validateBundle(fixture(80));
  assert.throws(() => validateBundle({...data,placements:data.placements.slice(1)}), /full set/);
  assert.throws(() => validateBundle({...data,newEdition:false,placements:[data.placements[0],data.placements[0]]}),/repeated/);
  const modified = structuredClone(data.edition);
  modified.axes[0].title += "수정";
  assert.throws(() => validateEdition(sign(modified,"editionDigest")),/induction draft/);
  const opaque=structuredClone(data.edition);
  opaque.method.limitations += " U012의 차이";
  assert.throws(() => validateEdition(sign(opaque,"editionDigest")),/private coding identifier/);
  for (const edit of [
    r => {r.axes.axis1.score = 0;}, r => {r.source.url=q.sharedUrl;}, r => {r.source.anchors[0].speakerId="other";},
    r => {r.source.anchors[0].offset++;}, r => {r.source.anchors=[];}, r => {r.stages.review.decision="hold";},
    r => {r.privateNotes="private";}, r => {r.editionDigest=digest("old");},
  ]) {
    const r=structuredClone(data.placements[0]); edit(r);
    assert.throws(()=>validatePlacement(data.quotes[0],data.evidence[r.quoteId],sign(r,"placementDigest"),data.edition));
  }
  const wrongRef=structuredClone(data.placements[0]); wrongRef.comparison.quoteDigest=digest("superseded");
  assert.throws(()=>validateBundle({...data,newEdition:false,placements:[sign(wrongRef,"placementDigest")]}),/placement or comparison/);
});

test("paired evidence binds two distinct original spans under the total 25-word budget", () => {
  const data=fixture();
  const row=data.placements[4], q=data.quotes[4], e=data.evidence[q.id];
  assert.equal(row.axes.axis1.score,0);
  validateBundle({...data,placements:[row],newEdition:false});
  for (const [edit,pattern] of [
    [r=>{r.source.anchors.pop();}, /own anchor/],
    [r=>{r.axes.axis1.also.sourceUrl=q.sharedUrl;}, /source differs/],
    [r=>{r.axes.axis1.score=null;}, /unscored/],
    [r=>{r.axes.axis1.also.excerpt="access permits"; r.source.anchors[1].offset=q.en.indexOf("access permits");
      r.source.anchors[1].excerptHash=digest("access permits");}, /overlap/],
    [r=>{r.source.anchors[1].speakerId="other-person";}, /different person/],
    [r=>{const part=r.axes.axis1.also, anchor=r.source.anchors[1];
      part.excerpt=Array.from({length:24},(_,i)=>"word"+i).join(" ");
      Object.assign(anchor,{kind:"context",excerptHash:digest(part.excerpt),offset:0});
    }, /exceed 25 words/],
  ]) {
    const r=structuredClone(row); edit(r);
    assert.throws(()=>validatePlacement(q,e,sign(r,"placementDigest"),data.edition),pattern);
  }
  const r=structuredClone(row); r.methodVersion=versions.placement;
  assert.throws(()=>validateBundle({...data,placements:[sign(r,"placementDigest")],newEdition:false}),/different installed method/);
});

test("withdrawals, late additions and edited cases do not block other quotations or leak old references", () => {
  const {quotes,evidence,edition,placements}=fixture();
  const index=Object.fromEntries(placements.map(p=>[p.quoteId,p]));
  for (const change of [{status:"withdrawn"},{status:"rechecking"},{ko:"달라진 번역"}]) {
    const changed=quotes.map((item,i)=>i===2?{...item,...change}:item);
    const view=projectAnalysis(changed,evidence,edition,index);
    assert.equal(view.analysisRecords.length,5);
    assert(!view.edition.axes[0].representatives.high.includes(quotes[2].id));
    assert.equal(view.analysisRecords.find(row=>row.quote.id===quotes[1].id).analysis.comparison,null);
  }
  const late = {...quotes[4],id:"newly-published"};
  const freshEvidence = {...evidence,[late.id]:{...evidence[quotes[4].id],quoteId:late.id,quoteDigest:digest(late)}};
  const view=projectAnalysis([...quotes,late],freshEvidence,edition,index);
  assert.deepEqual(view.pendingQuotes.map(item=>item.id),[late.id]);
  const partial = {...index};
  delete partial[quotes[4].id];
  assert.equal(projectAnalysis(quotes,evidence,edition,partial).edition,null);
  assert(!JSON.stringify(view).includes('inputHash'));
  const noEdition=projectAnalysis(quotes,evidence,null,index);
  assert.equal(noEdition.analysisRecords.length,0);
  assert.equal(noEdition.pendingQuotes.length,6);
  checkAnalysisHtml("<b data-total>0</b>",noEdition);
  assert.throws(()=>checkAnalysisHtml("<b data-total>5</b>",view),/rows/);
});

test("normal Pages release binds a complete edition and still deploys a corrected quote while it awaits placement", t => {
  const dir = mkdtempSync(path.join(tmpdir(),"aiquote-edition-pages-"));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  for (const file of ["src","public","scripts","harness/agent_specs","package.json","astro.config.mjs"]) {
    const dest = path.join(dir,file);
    mkdirSync(path.dirname(dest), {recursive:true});
    cpSync(path.join(root,file),dest,{recursive:true});
  }
  symlinkSync(path.join(root,"node_modules"),path.join(dir,"node_modules"),"dir");
  function write(file, value) {
    const dest = path.join(dir,file);
    mkdirSync(path.dirname(dest),{recursive:true});
    writeFileSync(dest,JSON.stringify(value));
  }
  const data = fixture();
  write("editorial/pending-at-migration.json",{});
  write("editorial/editions/current.json",data.edition);
  write("src/data/quotes.json",data.quotes);
  for (const record of data.placements) {
    write("editorial/evidence/"+record.quoteId+".json",data.evidence[record.quoteId]);
    write("editorial/placements/"+record.quoteId+".json",record);
  }
  const env = {...process.env,GITHUB_SHA:"1".repeat(40)};
  const releaseArgs = ["scripts/check-editorial.mjs","--release"];
  function buildAndRelease() {
    for (const args of [[path.join(root,"node_modules/astro/bin/astro.mjs"),"build"],releaseArgs]) {
      const run = spawnSync(process.execPath,args,{cwd:dir,env,encoding:"utf8"});
      assert.equal(run.status,0, run.stdout + run.stderr);
    }
    return JSON.parse(readFileSync(path.join(dir,"dist/editorial-release.json"),"utf8"));
  }
  const first = buildAndRelease();
  assert.equal(first.analysisEditionDigest,data.edition.editionDigest);
  assert.equal(Object.keys(first.analyses).length, data.quotes.length);
  const target = data.quotes[1];
  target.ko = "수정된 번역을 다음 배치 검토까지 먼저 공개한다.";
  data.evidence[target.id].quoteDigest = digest(target);
  write("src/data/quotes.json",data.quotes);
  write("editorial/evidence/"+target.id+".json",data.evidence[target.id]);
  const corrected = buildAndRelease();
  assert.equal(corrected.quotes[target.id].record,digest(target));
  assert(!Object.hasOwn(corrected.analyses,target.id));
  assert.equal(corrected.analysisEditionDigest,first.analysisEditionDigest);
  const page = readFileSync(path.join(dir,"dist/analysis/index.html"),"utf8");
  assert(!page.includes('data-comparison="'+target.id+'"'));
  assert(!page.includes('href="#quote-'+target.id+'"'));
  rmSync(path.join(dir,"editorial/placements/"+data.quotes[0].id+".json"));
  const partial = spawnSync(process.execPath,releaseArgs,{cwd:dir,env,encoding:"utf8"});
  assert.notEqual(partial.status,0);
  assert.match(partial.stderr,/Incomplete edition pack/);
});

test("base-branch analysis path gate rejects mixed code, links and deletion", t=>{
  const cwd=mkdtempSync(path.join(tmpdir(),"aiquote-analysis-pr-"));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const git=(...args)=>execFileSync("git",args,{cwd,encoding:"utf8"}).trim();
  const commit=()=>{git("add","-A");git("commit","-qm","fixture");return git("rev-parse","HEAD");};
  git("init","-q"); git("config","user.email","fixture@example.org");git("config","user.name","Fixture");
  writeFileSync(path.join(cwd,"README"),"fixture"); const base=commit();
  const dir=path.join(cwd,"editorial/placements");
  mkdirSync(dir,{recursive:true});
  const file=path.join(dir,"valid.json");writeFileSync(file,"{}");const good=commit();
  const check=(a,b)=>spawnSync(process.execPath,[path.join(root,"scripts/check-analysis.mjs"),"--paths",a,b],{cwd,encoding:"utf8"});
  assert.equal(check(base,good).status,0);
  writeFileSync(path.join(cwd,"README"),"injected");const mixed=commit();assert.notEqual(check(base,mixed).status,0);
  rmSync(file);symlinkSync("../../README",file);const link=commit();assert.notEqual(check(mixed,link).status,0);
  rmSync(file);assert.notEqual(check(link,commit()).status,0);
});
