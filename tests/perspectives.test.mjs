import test from "node:test";
import assert from "node:assert/strict";
import { profilesFor } from "../src/data/perspectives.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";
const row = (id, familyId, x, y) => {
  const quote = { id, person: "someone" };
  return {
    quote,
    analysis: {
      familyId,
      perspective: { quoteDigest: digest(quote), x, y, reason: "근거" },
    },
  };
};
test("source families have equal weight per axis, unknown is not zero", () => {
  const entries = [
    row("a", "one", "2", "?"),
    row("b", "one", "2", "0"),
    row("c", "two", "-2", "2"),
    row("d", "three", "?", "?"),
  ];
  const [p] = profilesFor(entries, {});
  assert.deepEqual(p.x, { n: 2, value: 0 });
  assert.deepEqual(p.y, { n: 2, value: 1 });
  assert.equal(p.small, true);
  assert.equal(p.sources, 2);
  assert.equal(p.count, 3);
  entries.push(row("e", "three", "0", "1"));
  assert.equal(profilesFor(entries, {})[0].small, false);
});
test("missing coordinates or revised evidence cannot produce a pin", () => {
  const entry = row("a", "one", "?", "2");
  assert.deepEqual(profilesFor([entry], {}), []);
  const updated = row("b", "two", "2", "?");
  updated.quote.en = "changed";
  assert.deepEqual(profilesFor([entry, updated], {}), []);
  assert.throws(() => profilesFor([row("c", "three", "3", "0")], {}));
});
