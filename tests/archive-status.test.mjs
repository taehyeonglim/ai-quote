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

const root = fileURLToPath(new URL("../", import.meta.url));
const read = (dir, file) => readFile(path.join(dir, file), "utf8");

test("withdrawals keep their address and rechecks appear in every public listing", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "aiquote-pages-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  for (const name of ["src", "public", "astro.config.mjs", "package.json"]) {
    await cp(path.join(root, name), path.join(dir, name), { recursive: true });
  }
  await symlink(
    path.join(root, "node_modules"),
    path.join(dir, "node_modules"),
    "dir",
  );
  const template = JSON.parse(await read(dir, "src/data/quotes.json"))[0];
  const notice = {
    reviewNote: "원본 전사의 화자 표기를 확인했습니다.",
    reviewUrl: "https://example.org/transcript",
  };
  const withdrawn = {
    ...template,
    ...notice,
    id: "a-future-without-jobs",
    ko: "철회한 발언 테스트",
    en: "Withdrawn quote fixture",
    status: "withdrawn",
  };
  const rechecking = {
    ...template,
    ...notice,
    id: "open-source-diversity",
    ko: "재확인 상태 발언",
    status: "rechecking",
  };
  const published = {
    ...template,
    id: "the-world-and-words",
    ko: "새로 확인한 번역입니다.",
    status: "published",
  };
  await writeFile(
    path.join(dir, "src/data/quotes.json"),
    JSON.stringify([withdrawn, rechecking, published]),
  );
  await mkdir(path.join(dir, "editorial/evidence"), { recursive: true });
  await writeFile(
    path.join(dir, "editorial/evidence", withdrawn.id + ".json"),
    JSON.stringify({ checkedAt: "2026-12-04T09:12:18Z" }),
  );
  const built = spawnSync(
    process.execPath,
    [path.join(root, "node_modules/astro/bin/astro.mjs"), "build"],
    { cwd: dir, encoding: "utf8" },
  );
  assert.equal(built.status, 0, built.stdout + built.stderr);

  const home = await read(dir, "dist/index.html");
  const archive = await read(dir, "dist/archive/index.html");
  const profile = await read(
    dir,
    "dist/people/" + template.person + "/index.html",
  );
  const detail = (q) => read(dir, "dist/quotes/" + q.id + "/index.html");
  for (const html of [home, archive, profile]) {
    assert.ok(!html.includes(withdrawn.ko));
    assert.ok(!html.includes("/quotes/" + withdrawn.id + "/"));
    assert.ok(html.includes(rechecking.ko));
    assert.ok(html.includes("출처 재확인 중"));
  }
  assert.match(home, /class="photocount">\s*02\s+QUOTES/);
  assert.match(archive, /id="total">2<\/b>/);
  const slide = home.match(/<article class="slide".*?<\/article>/s)?.[0];
  assert.ok(slide);
  assert.match(slide, /aria-label="새로 확인한 번역입니다. 상세 보기"/);
  assert.ok(!home.includes("다음 선정 발언"));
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
});
