import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { isCardEligible } from "../src/data/card.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";
import { renderCard } from "../src/lib/card-image.mjs";
import { checkCard, checkCardInventory } from "../scripts/check-card.mjs";

const q = {
  id: "card-fixture", person: "yann-lecun", date: "2025-01-15", dateKind: "공개일",
  topic: "데이터", ko: "단어와 문장을 고쳐 쓰면서도 원래 발언에 담긴 조건과 의미를 살펴야 합니다.",
  en: "A single measurement can be useful if we understand what it represents.",
  context: "테스트용 발언", source: "테스트 인터뷰",
  url: "https://example.org/original", sharedUrl: "https://example.org/thread",
  sharedDate: "2025-01-16", sharedLabel: "테스트 공유 기록",
};
function receipt() {
  const now = "2025-01-16T02:00:00Z";
  const stages = Object.fromEntries(Object.entries({
    research: "found", verify: "pass", edit: "draft", review: "pass",
  }).map(([stage, decision]) => [stage, {decision, reason: "Fixture", inputHash: "a".repeat(64), outputHash: "b".repeat(64)}]));
  stages.verify.checks = {speaker: "pass", wording: "pass", date: "pass", sharing: "pass", timestamp: "not_applicable"};
  return {
    checkedAt: now, quoteId: q.id, quoteDigest: digest(q), decision: "verified", reason: "Fixture", stages,
    sources: [q.url, q.sharedUrl].map(url => ({url, checkedAt: now, status: "ok", sha256: "c".repeat(64),
      excerpt: q.en, locator: "Paragraph 2"})),
  };
}

test("only the current fully verified revision is card-eligible", () => {
  const e = receipt();
  assert(isCardEligible(q, e));
  for (const status of ["rechecking", "withdrawn"]) {
    assert.equal(isCardEligible({...q, status}, e), false);
  }
  assert.equal(isCardEligible(q, null), false);
  assert.equal(isCardEligible({...q, ko: "수정된 번역"}, e), false);
  e.stages.verify.checks.sharing = "unknown";
  assert.equal(isCardEligible(q, e), false);
});

test("PNG keeps provenance and release checks catch stale, missing or corrupt files", async (t) => {
  const temp = await mkdtemp(path.join(tmpdir(), "aiquote-cards-"));
  t.after(() => rm(temp, {recursive: true, force: true}));
  const p = JSON.parse(await readFile(new URL("../src/data/people.json", import.meta.url), "utf8"))
    .find(p => p.id === q.person);
  const e = receipt();
  const filename = path.join(temp, q.id + ".png");
  assert.throws(() => checkCard(q, e, p, temp), {code: "ENOENT"});
  const image = await renderCard(q, p);
  await writeFile(filename, image);
  const hash = checkCard(q, e, p, temp);
  assert.match(hash, /^[a-f0-9]{64}$/);
  checkCardInventory({[q.id]: {png: hash}}, temp);
  assert.throws(() => checkCard(q, e, {...p, artist: "Different"}, temp));
  assert.throws(() => checkCard({...q, status: "withdrawn"}, e, p, temp), /Ineligible card/);
  assert.throws(() => checkCardInventory({}, temp), /Stale or missing/);
  const broken = Buffer.from(image);
  broken[100] ^= 1;
  await writeFile(filename, broken);
  assert.throws(() => checkCard(q, e, p, temp));
});
