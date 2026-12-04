import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
const read = (name) =>
  JSON.parse(
    readFileSync(new URL("../src/data/" + name + ".json", import.meta.url)),
  );
const people = read("people");
const quotes = read("quotes");
for (const items of [people, quotes]) {
  assert.equal(
    new Set(items.map((item) => item.id)).size,
    items.length,
    "중복 ID",
  );
  for (const item of items) assert.match(item.id, /^[a-z0-9]+(?:-[a-z0-9]+)*$/);
}
for (const p of people) {
  assert(existsSync("public/portraits/" + p.id + ".webp"));
  assert(p.artist && p.license && p.licenseUrl && p.photoSource);
}
for (const q of quotes) {
  assert(
    people.some((p) => p.id === q.person),
    q.id,
  );
  for (const key of [
    "ko",
    "en",
    "context",
    "source",
    "dateKind",
    "topic",
    "sharedLabel",
  ])
    assert(q[key]?.trim(), q.id + " " + key);
  for (const key of ["date", "sharedDate"]) {
    assert.match(q[key], /^\d{4}-\d\d-\d\d$/);
    assert.equal(new Date(q[key]).toISOString().slice(0, 10), q[key]);
  }
  if (q.status !== undefined)
    assert(
      ["published", "rechecking", "withdrawn"].includes(q.status),
      q.id + " status",
    );
  if (q.status === "rechecking" || q.status === "withdrawn") {
    assert(q.reviewNote?.trim() && q.reviewUrl?.trim(), q.id + " review");
  }
  for (const url of [q.url, q.sharedUrl, q.video, q.reviewUrl].filter(Boolean))
    assert.equal(new URL(url).protocol, "https:");
  if (q.seconds !== undefined) {
    assert(Number.isSafeInteger(q.seconds) && q.seconds >= 0, q.id + " seconds");
    const offset = new URL(q.video).searchParams.get("t");
    assert([String(q.seconds), q.seconds + "s"].includes(offset), q.id + " video offset");
  }
}
console.log(people.length + "명 · " + quotes.length + "건 검증 완료");
