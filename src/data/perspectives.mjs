import { digest } from "./editorial-evidence.mjs";
import assert from "node:assert/strict";

export function validatePerspective(p) {
  for (const key of ["x", "y"])
    assert(
      ["-2", "-1", "0", "1", "2", "?"].includes(p[key]),
      "Invalid perspective score",
    );
  assert(
    typeof p.reason === "string" &&
      /[가-힣]/.test(p.reason) &&
      p.reason.length <= 240,
  );
}

export function profilesFor(entries, seed) {
  const groups = new Map();
  for (const { quote, analysis } of entries) {
    const p = analysis.perspective ?? seed[quote.id];
    if (!p || p.quoteDigest !== digest(quote)) continue;
    validatePerspective(p);
    const rows = groups.get(quote.person) ?? [];
    rows.push({
      quote,
      family: analysis.familyId,
      reason: p.reason,
      x: p.x === "?" ? null : Number(p.x),
      y: p.y === "?" ? null : Number(p.y),
    });
    groups.set(quote.person, rows);
  }
  const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;
  const result = [];
  for (const [id, rows] of groups) {
    function axis(key) {
      const families = new Map();
      for (const r of rows) {
        if (r[key] === null) continue;
        if (!families.has(r.family)) families.set(r.family, []);
        families.get(r.family).push(r[key]);
      }
      const n = families.size;
      return { n, value: n ? mean([...families.values()].map(mean)) : null };
    }
    const x = axis("x"),
      y = axis("y");
    if (!x.n || !y.n) continue;
    const used = rows.filter((r) => r.x !== null || r.y !== null);
    result.push({
      id,
      x,
      y,
      small: Math.min(x.n, y.n) < 3,
      rows,
      count: used.length,
      sources: new Set(used.map((r) => r.family)).size,
    });
  }
  return result.sort(
    (a, b) => b.sources - a.sources || a.id.localeCompare(b.id),
  );
}
