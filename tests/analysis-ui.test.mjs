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
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));

test("analysis HTML groups shared coordinates, gives unknowns their own sections and exposes every source without JavaScript", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "quote-analysis-ui-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  // Limit this build to the analysis surface. The fixture includes a balanced score
  // and an absent score even when the production archive has no such examples.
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
  await symlink(
    path.join(root, "node_modules"),
    path.join(dir, "node_modules"),
    "dir",
  );
  const scores = [
    [2, 1],
    [2, 1],
    [0, 0],
    [1, null],
    [null, -1],
    [null, null],
  ];
  await writeFile(
    path.join(dir, "src/data/analysis-records.ts"),
    `
    import {quotes} from './archive';
    function axis(score, axisName, i) {
      return {score, rationale:axisName+' 판단 '+i, excerpt:'Source sentence '+i,
        sourceUrl:'https://example.org/source/'+i, locator:'paragraph '+i};
    }
    export const analysisRecords = ${JSON.stringify(scores)}.map(([x,y],i) => ({
      quote:{ ...quotes[i], id:'example-'+i, en:'Original verified quote '+i },
      analysis:{axes:{openness:axis(x,'개방',i), outlook:axis(y,'전망',i)}}
    }));
  `,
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
  assert.equal([...html.matchAll(/data-analysis-id=/g)].length, 6);
  assert.equal([...html.matchAll(/data-point=/g)].length, 2);
  assert.match(html, /data-point="point-2_1"[^>]*>[\s\S]*?<span>2<\/span>/);
  assert.match(html, /data-point="point-0_0"/);
  assert.match(html, /data-single-count>2<\/b>/);
  assert.match(html, /data-paired-total>3<\/b>/);
  for (const [i, [x, y]] of scores.entries()) {
    const row = html.match(
      new RegExp(
        '<details[^>]*id="quote-example-' + i + '"[^>]*>[\\s\\S]*?<\\/details>',
      ),
    )?.[0];
    assert.ok(row);
    assert.ok(
      row.includes(
        'class="analysis-original" lang="en">Original verified quote ' +
          i +
          "</blockquote>",
      ),
    );
    assert.match(row, /data-analysis-id="example-\d"[^>]*open/);
    assert.ok(
      row.includes(
        'data-axis="openness" data-score="' + (x ?? "unknown") + '"',
      ),
    );
    assert.ok(
      row.includes('data-axis="outlook" data-score="' + (y ?? "unknown") + '"'),
    );
    assert.ok(row.includes('href="https://example.org/source/' + i + '"'));
    assert.ok(row.includes('href="/ai-quote/quotes/example-' + i + '/"'));
  }
  for (const [i, bucket] of [
    [3, "openness"],
    [4, "outlook"],
    [5, "neither"],
  ]) {
    const section = html
      .slice(html.indexOf('data-bucket="' + bucket + '"'))
      .split("<details")[1];
    assert.ok(
      section.startsWith(
        ' class="analysis-entry" id="quote-example-' + i + '"',
      ),
    );
  }
});
