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

const root = fileURLToPath(new URL("../", import.meta.url));
for (const [dims, partialOnly] of [
  [0, false],
  [1, false],
  [2, false],
  [2, true],
])
  test(
    dims +
      (partialOnly ? "D marginal" : "D") +
      " analysis has stable quote links, global coordinates and readable source evidence without JS",
    async (t) => {
      const dir = await mkdtemp(path.join(tmpdir(), "analysis-surface-"));
      t.after(() => rm(dir, { recursive: true, force: true }));
      for (const name of [
        "src/components",
        "src/styles",
        "src/lib",
        "src/data",
        "src/pages/analysis",
        "editorial/pending-at-migration.json",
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
      const fixture = await readFile(
        path.join(root, "tests/fixtures/analysis-map.ts"),
        "utf8",
      );
      await writeFile(
        path.join(dir, "src/data/analysis-records.ts"),
        fixture
          .replace("dimensionCount = 2", "dimensionCount = " + dims)
          .replace("partialOnly = false", "partialOnly = " + partialOnly),
      );
      const built = spawnSync(
        process.execPath,
        [path.join(root, "node_modules/astro/bin/astro.mjs"), "build"],
        { cwd: dir, encoding: "utf8" },
      );
      assert.equal(built.status, 0, built.stdout + built.stderr);
      const html = await readFile(
        path.join(dir, "dist/analysis/index.html"),
        "utf8",
      );
      assert.ok(html.includes('data-dimensions="' + dims + '"'));
      assert.match(html, /id="quote-example-pending"/);
      assert.ok(!html.includes('data-analysis-id="example-pending"'));
      if (!dims) {
        assert.match(html, /data-total>0</);
        assert.doesNotMatch(html, /class="matrix-plane"/);
        return;
      }
      assert.equal([...html.matchAll(/data-analysis-id=/g)].length, 6);
      assert.ok(html.includes('data-edition="fixture-edition"'));
      assert.equal(
        [...html.matchAll(/data-point=/g)].length,
        dims === 2 ? 4 : 3,
      );
      const point = partialOnly
        ? "only-x-2"
        : "point-2" + (dims === 2 ? "_1" : "");
      assert.match(
        html,
        new RegExp(
          'data-point="' + point + '"[^>]*>[\\s\\S]*?<span>2<\\/span>',
        ),
      );
      assert.equal(html.includes("data-y="), dims === 2 && !partialOnly);
      if (dims === 2) {
        for (const axis of ["approach", "reach"])
          assert.ok(html.includes('data-rail="' + axis + '"'));
        assert.ok(html.includes('href="#only-y--1"'));
      }
      if (partialOnly) assert.doesNotMatch(html, /class="matrix-plane"/);
      assert.equal(html.includes('data-bucket="partial"'), dims === 2);
      assert.match(html, /data-representative-role="counterexample"/);
      assert.match(html, /data-representative-role="boundary"/);
      assert.match(html, /data-comparison="example-1"/);
      assert.match(html, /두 발언의 비교 근거/);
      assert.match(html, /다른 구분도 가능하다/);
      assert.match(html, /중간·복합 \(0\)/);
      assert.match(html, /data-score="unknown"/);
      assert.match(
        html,
        /class="unplotted-link" href="#unplotted">어느 축에도 놓이지 않은 발언/,
      );
      assert.match(html, /class="entry-topic"/);
      assert.equal([...html.matchAll(/data-evidence-part="also"/g)].length, 1);
      const parts = [
        ...html.matchAll(
          /<div class="passage" data-evidence-part="(primary|also)">([\s\S]*?)<\/div>/g,
        ),
      ];
      for (const [kind, excerpt, locator] of [
        [
          "primary",
          "mostly realistic-looking videos from prompts",
          "X 원문 둘째 문장",
        ],
        [
          "also",
          "particularly when conditioned on an action",
          "X 원문 다섯째 문장",
        ],
      ]) {
        assert.ok(
          parts.some(
            ([, part, body]) =>
              part === kind &&
              body.includes(
                '<blockquote lang="en">' + excerpt + "</blockquote>",
              ) &&
              body.includes(locator) &&
              body.includes(
                'href="https://x.com/ylecun/status/1758740106955952191"',
              ),
          ),
        );
      }
      for (let i = 0; i < 6; i++) {
        const row = html.match(
          new RegExp(
            '<details[^>]*id="quote-example-' +
              i +
              '"[^>]*>[\\s\\S]*?<\\/details>',
          ),
        )?.[0];
        assert.ok(row);
        assert.ok(row.includes('data-edition-id="fixture-edition"'));
        assert.ok(
          row.includes('data-analysis-id="example-' + i + '"') &&
            row.includes(" open>"),
        );
        assert.ok(
          row.includes(
            i === 2
              ? "Generation is very different from causal prediction from a world model."
              : "Verified fixture quote " + i,
          ),
        );
        assert.ok(row.includes('href="/ai-quote/quotes/example-' + i + '/"'));
      }
    },
  );
