import { isolateAstroCache } from "./fixtures/astro-cache.mjs";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  cp,
  mkdir,
  mkdtemp,
  readFile,
  rm,
  symlink,
  writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { quotePreviewPath } from "../src/data/social-preview.mjs";
import { checkPreviewMeta } from "../scripts/check-card.mjs";
import { isCardEligible } from "../src/data/card.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const read = (dir, file) => readFile(path.join(dir, file), "utf8");

test("only verified quotes appear as share cards and other records retain their archive URLs", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "aiquote-pages-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  for (const name of ["src", "public", "astro.config.mjs", "package.json"]) {
    await cp(path.join(root, name), path.join(dir, name), { recursive: true });
  }
  await isolateAstroCache(dir);
  await symlink(
    path.join(root, "node_modules"),
    path.join(dir, "node_modules"),
    "dir",
  );
  const records = JSON.parse(await read(dir, "src/data/quotes.json"));
  const receipts = await Promise.all(
    records.map(async (q) => {
      try {
        return JSON.parse(
          await read(root, "editorial/evidence/" + q.id + ".json"),
        );
      } catch (error) {
        if (error.code === "ENOENT") return null;
        throw error;
      }
    }),
  );
  const template = records.find((q, i) => isCardEligible(q, receipts[i]));
  assert.ok(template, "Missing verified card in archive fixture");
  const notice = {
    reviewNote: "원본 전사의 화자 표기를 확인했습니다.",
    reviewUrl: "https://example.org/transcript",
  };
  const withdrawn = {
    ...template,
    ...notice,
    id: "withdrawn-fixture",
    ko: "철회한 발언 테스트",
    en: "Withdrawn quote fixture",
    status: "withdrawn",
  };
  const rechecking = {
    ...template,
    ...notice,
    id: "rechecking-fixture",
    ko: "재확인 상태 발언",
    status: "rechecking",
  };
  const published = template;
  const held = { ...published, id: "legacy-held", ko: "검토가 필요한 발언" };
  await writeFile(
    path.join(dir, "src/data/quotes.json"),
    JSON.stringify([withdrawn, rechecking, held, published]),
  );
  await mkdir(path.join(dir, "editorial/evidence"), { recursive: true });
  await writeFile(
    path.join(dir, "editorial/pending-at-migration.json"),
    JSON.stringify({ [held.id]: { reviewIssue: 7 } }),
  );
  await writeFile(
    path.join(dir, "editorial/evidence", withdrawn.id + ".json"),
    JSON.stringify({ checkedAt: "2026-12-04T09:12:18Z" }),
  );
  await cp(
    path.join(root, "editorial/evidence", published.id + ".json"),
    path.join(dir, "editorial/evidence", published.id + ".json"),
  );
  const built = spawnSync(
    process.execPath,
    [path.join(root, "node_modules/astro/bin/astro.mjs"), "build"],
    { cwd: dir, encoding: "utf8" },
  );
  assert.equal(built.status, 0, built.stdout + built.stderr);

  const home = await read(dir, "dist/index.html");
  const archive = await read(dir, "dist/archive/index.html");
  const directory = await read(dir, "dist/people/index.html");
  const speakers = JSON.parse(await read(dir, "src/data/people.json"));
  const waiting = speakers.find(p => p.id !== template.person);
  assert.ok(directory.includes("/people/" + template.person + "/"));
  assert.ok(!directory.includes("/people/" + waiting.id + "/"));
  assert.ok(!archive.includes('value="' + waiting.id + '"'));
  await assert.rejects(read(dir, "dist/people/" + waiting.id + "/index.html"), { code: "ENOENT" });
  const profile = await read(
    dir,
    "dist/people/" + template.person + "/index.html",
  );
  const detail = (q) => read(dir, "dist/quotes/" + q.id + "/index.html");
  for (const html of [archive, profile]) {
    assert.ok(!html.includes(withdrawn.ko));
    assert.ok(!html.includes("/quotes/" + withdrawn.id + "/"));
    assert.ok(html.includes(rechecking.ko));
    assert.ok(html.includes("출처 재확인 중"));
    assert.ok(html.includes(held.ko));
  }
  for (const q of [withdrawn, rechecking, held]) {
    assert.ok(!home.includes(q.ko));
    assert.ok(!home.includes("/quotes/" + q.id + "/"));
    assert.ok(!home.includes("/cards/" + q.id + ".png"));
  }
  assert.ok(home.includes("/cards/" + published.id + ".png"));
  assert.ok(home.includes("/quotes/" + published.id + "/"));
  assert.match(home, /data-count>1<\/strong>/);
  assert.match(home, /class="card-heart"[^>]*aria-pressed="false"/);
  assert.doesNotMatch(home, /name="sort"/);
  assert.match(archive, /name="sort" value="hearts"/);
  assert.equal(archive.match(/class="card-heart"/g)?.length, 1);
  assert.ok(archive.includes("/cards/" + published.id + ".png"));
  for (const q of [withdrawn, rechecking, held])
    assert.ok(!archive.includes("/cards/" + q.id + ".png"));
  for (const html of [home, archive, profile]) {
    const footer = html.match(/<footer[\s\S]*?<\/footer>/)?.[0] || "";
    assert.match(footer, /data-visit-today/);
    assert.match(footer, /data-visit-total/);
    assert.match(footer, /href="https:\/\/github.com\/taehyeonglim">제작 임태형/);
    assert.ok(!html.includes("taehyeonglim.github.io/cv/"));
  }
  assert.match(archive, /id="total">3<\/b>/);
  const checkedPage = await detail(rechecking);
  assert.match(checkedPage, /data-status="rechecking"/);
  assert.match(checkedPage, /property="og:title" content="출처 재확인 중/);
  const noticePage = await detail(withdrawn);
  assert.match(noticePage, /data-status="withdrawn"/);
  assert.match(noticePage, /<h1>발언 정정 안내<\/h1>/);
  assert.ok(
    noticePage.includes(notice.reviewNote) &&
      noticePage.includes(notice.reviewUrl),
  );
  assert.match(noticePage, /datetime="2026-12-04"/);
  assert.ok(
    !noticePage.includes(withdrawn.ko) && !noticePage.includes(withdrawn.en),
  );
  checkPreviewMeta(home, "social/home.png");
  checkPreviewMeta(archive, "social/brand.png");
  checkPreviewMeta(await detail(published), quotePreviewPath(published));
  const previews = path.join(dir, "dist/social");
  for (const q of [held, rechecking, withdrawn]) {
    checkPreviewMeta(await detail(q), "social/brand.png");
    await assert.rejects(readFile(path.join(previews, "quotes", q.id + ".png")), {code: "ENOENT"});
  }
  for (const file of ["home.png", "brand.png", "quotes/" + published.id + ".png"]) {
    const pic = await readFile(path.join(previews, file));
    assert.deepEqual([pic.readUInt32BE(16), pic.readUInt32BE(20)], [1200, 630]);
  }
  const copy = await readFile(path.join(dir, "dist/cards", published.id + ".png"));
  assert.deepEqual([copy.readUInt32BE(16), copy.readUInt32BE(20)], [1080, 1350]);
  for (const [name, size] of [["favicon-16",16], ["favicon-32",32], ["apple-touch-icon",180]]) {
    const icon = await readFile(path.join(dir, "dist", name + ".png"));
    assert(home.includes('/ai-quote/' + name + '.png'));
    assert.deepEqual([icon.readUInt32BE(16), icon.readUInt32BE(20)], [size, size]);
  }
});
