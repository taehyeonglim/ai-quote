// Exercise the actual Workers runtime and local D1, including its Fetch implementation.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";
import { once } from "node:events";

const root = fileURLToPath(new URL("../", import.meta.url));
const cli = join(root, "node_modules/wrangler/bin/wrangler.js");
const scratch = await mkdtemp(join(tmpdir(), "ai-quote-worker-"));
const origin = "http://127.0.0.1:4321";
const manifest = createServer((_req, res) => {
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify({ commit: "a".repeat(40), quotes: { fixture: { png: "b".repeat(64) } } }));
});
let child;
try {
  manifest.listen(0, "127.0.0.1");
  await once(manifest, "listening");
  const reservation = createServer();
  reservation.listen(0, "127.0.0.1");
  await once(reservation, "listening");
  const port = reservation.address().port;
  await new Promise(resolve => reservation.close(resolve));
  execFileSync(process.execPath, [cli, "d1", "migrations", "apply", "ai-quote-engagement", "--local", "--persist-to", scratch],
    { cwd: root, stdio: ["ignore", "pipe", "pipe"], timeout: 45000 });
  child = spawn(process.execPath, [cli, "dev", "--local", "--port", String(port), "--persist-to", scratch,
    "--var", "PAGES_ORIGIN:" + origin,
    "--var", "MANIFEST_URL:http://127.0.0.1:" + manifest.address().port + "/editorial-release.json",
    "--var", "VISITOR_HMAC_KEY:" + crypto.randomUUID()], { cwd: root, stdio: "ignore" });
  const base = "http://127.0.0.1:" + port;
  const deadline = Date.now() + 30_000;
  for (;;) {
    if (child.exitCode !== null || Date.now() >= deadline) throw Error("Local Wrangler did not start");
    try { if ((await fetch(base + "/health")).ok) break; } catch {}
    await sleep(200);
  }
  async function rpc(method, path, body) {
    const res = await fetch(base + path, { method, headers: { Origin: origin, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(10_000) });
    const json = await res.json();
    assert.equal(res.status, 200, JSON.stringify(json));
    return json;
  }
  const visitorId = crypto.randomUUID();
  const first = await rpc("POST", "/v1/visits", { visitorId });
  assert.equal(first.today, 1);
  assert.deepEqual(await rpc("POST", "/v1/visits", { visitorId }), first);
  const desired = { visitorId, liked: true };
  const liked = await rpc("PUT", "/v1/cards/fixture", desired);
  assert.deepEqual(liked, { count: 1, liked: true });
  assert.deepEqual(await rpc("PUT", "/v1/cards/fixture", desired), liked);
  assert.deepEqual(await rpc("POST", "/v1/cards/query", { visitorId, slugs: ["fixture", "retired"] }), { cards: { fixture: liked } });
  assert.deepEqual(await rpc("PUT", "/v1/cards/fixture", { visitorId, liked: false }), { count: 0, liked: false });
  console.log("workerd + local D1: manifest, views, heart replay, batch and unlike passed");
} finally {
  if (child && child.exitCode === null && child.signalCode === null) {
    const exited = once(child, "exit");
    child.kill("SIGTERM");
    await exited;
  }
  if (manifest.listening) await new Promise(resolve => manifest.close(resolve));
  await rm(scratch, { recursive: true, force: true });
}
