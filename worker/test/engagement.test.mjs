import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { createWorker } from "../index.mjs";

const ORIGIN = "https://taehyeonglim.github.io";
const A = "47d887bb-287e-474f-b391-e58bcc45c082";
const B = "ab55b4fb-b188-4f6f-8892-91fc001035f4";
const png = "a".repeat(64);
const migration = readFileSync(new URL("../migrations/0001_engagement.sql", import.meta.url), "utf8");

// Run the real migration, triggers, query bindings and transaction shape against SQLite.
function fixture(t, initialSlugs = ["sample"]) {
  const sql = new DatabaseSync(":memory:");
  t.after(() => sql.close());
  sql.exec(migration);
  const db = {
    prepare(query) {
      let args = [];
      return {
        bind(...values) { args = values; return this; },
        all() { return { results: sql.prepare(query).all(...args) }; },
        first() { return this.all().results[0] ?? null; },
        run() { return sql.prepare(query).run(...args); },
      };
    },
    batch(queries) {
      sql.exec("BEGIN TRANSACTION");
      try {
        const results = queries.map(q => q.all());
        sql.exec("COMMIT");
        return results;
      } catch (error) {
        sql.exec("ROLLBACK");
        throw error;
      }
    },
  };
  const state = { time: Date.parse("2026-12-04T14:59:59Z"), queries: 0, available: true,
    manifest: { commit: "c".repeat(40), quotes: Object.fromEntries(initialSlugs.map(s => [s, { png }])) } };
  const worker = createWorker({
    now: () => state.time,
    fetchManifest: async () => {
      state.queries++;
      return Response.json(state.manifest, { status: state.available ? 200 : 503 });
    },
  });
  const env = { DB: db, PAGES_ORIGIN: ORIGIN, VISITOR_HMAC_KEY: "long-fixture-secret-for-isolated-tests-only" };
  async function request(method, path, data, headers = {}) {
    return worker.fetch(new Request("https://fixture.example" + path, { method,
      headers: { Origin: ORIGIN, "Content-Type": "application/json", ...headers },
      body: data === undefined ? undefined : JSON.stringify(data) }), env);
  }
  async function ok(method, path, data, headers) {
    const res = await request(method, path, data, headers);
    const body = await res.json();
    assert.equal(res.status, 200, JSON.stringify(body));
    return body;
  }
  return { worker, sql, state, env, request, ok };
}

test("duplicate and concurrent desired-state heart mutations preserve totals", async t => {
  const { ok, sql } = fixture(t);
  const put = (id, liked) => ok("PUT", "/v1/cards/sample", { visitorId: id, liked });
  for (const state of await Promise.all(Array.from({ length: 8 }, () => put(A, true)))) {
    assert.deepEqual(state, { count: 1, liked: true });
  }
  assert.deepEqual(await put(B, true), { count: 2, liked: true });
  assert.deepEqual(await put(A, false), { count: 1, liked: false });
  assert.deepEqual(await put(A, false), { count: 1, liked: false });
  assert.deepEqual(await ok("GET", "/v1/cards/sample", undefined, { "X-Visitor-Id": B }), { count: 1, liked: true });
  assert.deepEqual(await ok("GET", "/v1/cards/sample"), { count: 1, liked: false });
  const stored = sql.prepare("SELECT visitor_hash FROM card_hearts").get().visitor_hash;
  assert.match(stored, /^[a-f0-9]{64}$/);
  assert(!stored.includes(B));
});

test("Korean midnight, duplicate visits, read-only view and pruning retain cumulative counts", async t => {
  const { ok, sql, state, worker, env } = fixture(t);
  const visit = id => ok("POST", "/v1/visits", { visitorId: id });
  assert.deepEqual(await ok("GET", "/v1/visits"), { day: "2026-12-04", today: 0, total: 0 });
  await Promise.all([visit(A), visit(B), visit(A)]);
  assert.deepEqual(await visit(A.toUpperCase()), { day: "2026-12-04", today: 2, total: 2 });
  state.time += 1000;
  assert.deepEqual(await visit(A), { day: "2026-12-05", today: 1, total: 3 });
  const ids = sql.prepare("SELECT visitor_hash FROM visit_browsers").all().map(r => r.visitor_hash);
  assert.equal(new Set(ids).size, 3);
  await ok("PUT", "/v1/cards/sample", { visitorId: A, liked: true });
  assert(!ids.includes(sql.prepare("SELECT visitor_hash FROM card_hearts").get().visitor_hash));
  state.time += 4 * 86_400_000;
  await worker.scheduled(null, env);
  assert.equal(sql.prepare("SELECT COUNT(*) n FROM visit_browsers").get().n, 0);
  assert.deepEqual(await ok("GET", "/v1/visits"), { day: "2026-12-09", today: 0, total: 3 });
});

test("card queries use released PNGs, chunk D1 bindings, and omit withdrawn slugs", async t => {
  const slugs = Array.from({ length: 95 }, (_, i) => "card-" + i);
  const { ok, request, state } = fixture(t, slugs);
  state.manifest.quotes.retired = { png: null };
  await ok("PUT", "/v1/cards/card-41", { visitorId: A, liked: true });
  const { cards } = await ok("POST", "/v1/cards/query", { visitorId: A, slugs: [...slugs, "retired", "unknown", slugs[0]] });
  assert.equal(Object.keys(cards).length, 95);
  assert.deepEqual(cards["card-41"], { count: 1, liked: true });
  assert.deepEqual(cards["card-40"], { count: 0, liked: false });
  assert.equal(state.queries, 1);
  state.time += 61_000;
  state.manifest.quotes["card-41"].png = null;
  const gone = await request("PUT", "/v1/cards/card-41", { visitorId: B, liked: true });
  assert.equal(gone.status, 404);
  state.time += 61_000; state.available = false;
  assert.equal((await request("GET", "/v1/cards/card-40")).status, 503);
  state.available = true;
  assert.equal((await request("GET", "/v1/cards/card-40")).status, 200);
});

test("origin allowlist, body bounds, UUIDs and malformed mutation handling", async t => {
  const { worker, request, env, sql } = fixture(t);
  const json = { visitorId: A, liked: true };
  let res = await request("OPTIONS", "/v1/cards/sample");
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), ORIGIN);
  assert.equal(res.headers.get("Vary"), "Origin");
  res = await request("PUT", "/v1/cards/sample", json, { Origin: "https://unrelated.example" });
  assert.equal(res.status, 403);
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), null);
  res = await worker.fetch(new Request("https://fixture.example/v1/visits", { method: "POST" }), env);
  assert.equal(res.status, 403);
  assert.equal((await request("PUT", "/v1/cards/sample", { ...json, liked: "true" })).status, 400);
  assert.equal((await request("POST", "/v1/visits", { visitorId: "not-a-uuid" })).status, 400);
  assert.equal((await request("PUT", "/v1/cards/sample", json, { "Content-Type": "text/plain" })).status, 415);
  assert.equal((await request("POST", "/v1/visits", { blob: "x".repeat(30_000) })).status, 413);
  assert.equal((await request("POST", "/v1/cards/query", { visitorId: A, slugs: Array(101).fill("sample") })).status, 400);
  assert.equal((await request("DELETE", "/v1/cards/sample")).status, 405);
  assert.equal((await request("PUT", "/v1/cards/unknown", json)).status, 404);
  assert.equal(sql.prepare("SELECT COUNT(*) n FROM card_hearts").get().n, 0);
  assert.equal(sql.prepare("SELECT COUNT(*) n FROM visit_browsers").get().n, 0);
});

test("no identity write without HMAC configuration or a valid public release for hearts", async t => {
  const { request, sql, state, env } = fixture(t);
  env.VISITOR_HMAC_KEY = "";
  assert.equal((await request("POST", "/v1/visits", { visitorId: A })).status, 503);
  state.manifest.commit = "invalid";
  assert.equal((await request("PUT", "/v1/cards/sample", { visitorId: A, liked: true })).status, 503);
  assert.equal(sql.prepare("SELECT amount FROM visit_total").get().amount, 0);
});
