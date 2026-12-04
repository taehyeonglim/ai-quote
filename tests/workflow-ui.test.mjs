import { isolateAstroCache } from "./fixtures/astro-cache.mjs";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cp, mkdir, mkdtemp, readFile, rm, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));

test("workflow map exposes every linked step in static HTML and connects the public LeCun issue, reviews and archive", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "aiquote-workflow-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  for (const name of [
    "src/components",
    "src/styles",
    "src/lib",
    "src/data",
    "src/pages/how-it-works",
    "src/pages/about.astro",
    "editorial",
    "harness/agent_specs",
    "astro.config.mjs",
    "package.json",
  ]) {
    const dest = path.join(dir, name);
    await mkdir(path.dirname(dest), { recursive: true });
    await cp(path.join(root, name), dest, { recursive: true });
  }
  await isolateAstroCache(dir);
  await symlink(
    path.join(root, "node_modules"),
    path.join(dir, "node_modules"),
    "dir",
  );
  const built = spawnSync(
    process.execPath,
    [path.join(root, "node_modules/astro/bin/astro.mjs"), "build"],
    { cwd: dir, encoding: "utf8" },
  );
  assert.equal(built.status, 0, built.stdout + built.stderr);
  const html = await readFile(
    path.join(dir, "dist/how-it-works/index.html"),
    "utf8",
  );
  const about = await readFile(path.join(dir, "dist/about/index.html"), "utf8");
  assert.match(
    html,
    /<a href="\/ai-quote\/how-it-works\/" aria-current="page">\s*작동방식/,
  );
  assert.match(
    about,
    /<a href="\/ai-quote\/how-it-works\/">작동방식과 실제 검증 사례 보기/,
  );
  const ids = [...html.matchAll(/data-node="([^"]+)"/g)].map(
    (match) => match[1],
  );
  assert.deepEqual(ids, [
    "social",
    "feeds",
    "report",
    "queue",
    "research",
    "verify",
    "edit",
    "review",
    "pull-request",
    "release",
    "induction",
    "analysis",
    "analysis-review",
  ]);
  for (const id of ids) {
    assert.ok(html.includes('href="#step-' + id + '"'));
    const section = html.match(
      new RegExp('<section id="step-' + id + '"[^>]*>'),
    )?.[0];
    assert.ok(section && !section.includes("hidden"), id);
  }
  for (const item of ["issues/42", "pull/43", "pull/44"]) {
    assert.ok(
      html.includes(
        'href="https://github.com/taehyeonglim/ai-quote/' + item + '"',
      ),
    );
  }
  const sectionHtml = (id) =>
    html.split('id="step-' + id + '"')[1].split("</section>")[0];
  const example = JSON.parse(
    await readFile(path.join(dir, "src/data/quotes.json"), "utf8"),
  ).find((q) => q.id === "yann-lecun-200016634064");
  if (html.includes('class="case-excerpt"')) {
    assert.ok(
      sectionHtml("social").includes('href="' + example.sharedUrl + '"'),
    );
    for (const role of ["research", "verify"]) {
      assert.ok(sectionHtml(role).includes('href="' + example.url + '"'));
    }
    assert.ok(
      sectionHtml("release").includes(
        'href="/ai-quote/cards/' + example.id + '.png"',
      ),
    );
  }
  if (html.includes("분석 지도 보기")) {
    const edition = JSON.parse(await readFile(path.join(dir, "editorial/editions/current.json"), "utf8"));
    assert.ok(html.includes('data-analysis-edition="' + edition.id + '"'));
    for (const axis of edition.axes) assert.ok(html.includes(axis.title));
    assert.ok(sectionHtml("induction").includes("/ai-quote/analysis/#reading"));
    for (const role of ["analysis", "analysis-review"]) {
      assert.ok(
        sectionHtml(role).includes(
          'href="/ai-quote/analysis/#quote-' + example.id + '"',
        ),
      );
    }
  }
  assert.match(html, /href="\/ai-quote\/about\/"/);
});
