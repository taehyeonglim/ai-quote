import test from "node:test";
import assert from "node:assert/strict";
import { recommendations, pageOf } from "../src/data/collection.mjs";
test("home prioritizes distinct speakers without repeating spotlight quotes", () => {
  const items = ["a", "b", "b", "c", "d", "e", "f", "g", "h"].map(
    (person, id) => ({ id, person }),
  );
  assert.deepEqual(
    recommendations(items, [items[0]]).map((q) => q.id),
    [1, 3, 4, 5, 6, 7],
  );
  assert.deepEqual(
    recommendations(items.slice(0, 4), [items[0]]).map((q) => q.id),
    [1, 3, 2],
  );
  assert.deepEqual(recommendations([], []), []);
});
test("page boundaries, invalid page numbers and empty results", () => {
  const rows = Array.from({ length: 100 }, (_, i) => i);
  for (const [view, size] of [
    ["cards", 6],
    ["list", 12],
  ]) {
    const first = pageOf(rows, -1, view);
    assert.equal(first.visible.length, size);
    assert.deepEqual(pageOf(rows, 1.2, view), first);
    assert.equal(pageOf(rows, 999, view).page, first.pages);
    assert.deepEqual(
      Array.from(
        { length: first.pages },
        (_, i) => pageOf(rows, i + 1, view).visible,
      ).flat(),
      rows,
    );
    assert.deepEqual(pageOf([], 4, view).visible, []);
  }
});
