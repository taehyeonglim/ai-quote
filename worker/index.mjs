// Counts are scoped to the Pages site's browser identity; no account or cookie is required.
const MANIFEST = "https://taehyeonglim.github.io/ai-quote/editorial-release.json";
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const CACHE_MS = 60_000;
const encoder = new TextEncoder();

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const kstDay = (millis) => new Date(millis + 9 * 3600_000).toISOString().slice(0, 10);

function validSlug(value) {
  return typeof value === "string" && value.length <= 160 && SLUG.test(value);
}

function visitorId(value) {
  if (typeof value !== "string" || !UUID.test(value)) throw new HttpError(400, "invalid_visitor");
  return value.toLowerCase();
}

async function readJson(request) {
  if (request.headers.get("Content-Type")?.split(";")[0].trim() !== "application/json")
    throw new HttpError(415, "expected_json");
  const reader = request.body?.getReader();
  if (!reader) throw new HttpError(400, "invalid_json");
  let bytes = 0, text = "";
  const decoder = new TextDecoder();
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    bytes += value.byteLength;
    if (bytes > 24_576) {
      await reader.cancel();
      throw new HttpError(413, "body_too_large");
    }
    text += decoder.decode(value, { stream: true });
  }
  try {
    const parsed = JSON.parse(text + decoder.decode());
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
    return parsed;
  } catch {
    throw new HttpError(400, "invalid_json");
  }
}

function stats(db, day) {
  return db.prepare(`SELECT ?1 AS day,
    COALESCE((SELECT amount FROM visit_days WHERE day = ?1), 0) AS today,
    (SELECT amount FROM visit_total WHERE singleton = 1) AS total`).bind(day);
}

function cardState(db, slug, tag) {
  return db.prepare(`SELECT
    COALESCE((SELECT amount FROM card_totals WHERE slug = ?1), 0) AS count,
    EXISTS(SELECT 1 FROM card_hearts WHERE slug = ?1 AND visitor_hash = ?2) AS liked`).bind(slug, tag);
}

const formatCard = (row) => ({ count: row.count, liked: Boolean(row.liked) });

export function createWorker({ fetchManifest = fetch, now = Date.now } = {}) {
  let cached, refreshing, previousSecret, keyPromise;

  async function loadManifest(url) {
    try {
      // A short cache in each isolate avoids re-reading Pages on every click.
      // The bucket also bounds the lifetime of a GitHub CDN response after withdrawal.
      const response = await fetchManifest(url + "?bucket=" + Math.floor(now() / CACHE_MS),
        { redirect: "manual", signal: AbortSignal.timeout(7500) });
      if (!response.ok) throw new Error();
      const manifest = await response.json();
      if (!/^[0-9a-f]{40}$/.test(manifest.commit) || !manifest.quotes
          || Array.isArray(manifest.quotes) || typeof manifest.quotes !== "object") throw new Error();
      const slugs = new Set(Object.entries(manifest.quotes)
        .filter(([slug, entry]) => validSlug(slug) && /^[0-9a-f]{64}$/.test(entry?.png))
        .map(([slug]) => slug));
      cached = { url, slugs, until: now() + CACHE_MS };
      return slugs;
    } catch {
      throw new HttpError(503, "archive_unavailable");
    }
  }

  function allowedCards(env) {
    const url = env.MANIFEST_URL || MANIFEST;
    if (cached?.url === url && cached.until > now()) return cached.slugs;
    refreshing ??= loadManifest(url).finally(() => { refreshing = undefined; });
    return refreshing;
  }

  async function identifier(env, uuid, scope) {
    const secret = env.VISITOR_HMAC_KEY;
    if (typeof secret !== "string" || encoder.encode(secret).length < 32)
      throw new HttpError(503, "engagement_unavailable");
    if (secret !== previousSecret) {
      keyPromise = crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
      previousSecret = secret;
    }
    const signature = await crypto.subtle.sign("HMAC", await keyPromise, encoder.encode(scope + "\n" + uuid));
    return Array.from(new Uint8Array(signature), b => b.toString(16).padStart(2, "0")).join("");
  }

  async function route(request, env) {
    const path = new URL(request.url).pathname;
    const method = request.method;
    const db = env.DB;
    if (path === "/health" && method === "GET") return { ok: true };
    if (path === "/v1/visits") {
      const day = kstDay(now());
      if (method === "GET") return stats(db, day).first();
      if (method !== "POST") throw new HttpError(405, "method_not_allowed");
      const id = visitorId((await readJson(request)).visitorId);
      const tag = await identifier(env, id, "visit/" + day);
      const [, result] = await db.batch([
        db.prepare("INSERT INTO visit_browsers(day, visitor_hash) VALUES (?, ?) ON CONFLICT DO NOTHING").bind(day, tag),
        stats(db, day),
      ]);
      return result.results[0];
    }
    if (path === "/v1/cards/query") {
      if (method !== "POST") throw new HttpError(405, "method_not_allowed");
      const body = await readJson(request);
      const id = visitorId(body.visitorId);
      if (!Array.isArray(body.slugs) || body.slugs.length > 100 || !body.slugs.every(validSlug))
        throw new HttpError(400, "invalid_slugs");
      const allowed = await allowedCards(env);
      const slugs = [...new Set(body.slugs.filter(slug => allowed.has(slug)))];
      const cards = Object.create(null);
      for (let start = 0; start < slugs.length; start += 40) {
        const chunk = slugs.slice(start, start + 40);
        const pairs = await Promise.all(chunk.map(async slug => [slug, await identifier(env, id, "heart/" + slug)]));
        const placeholders = pairs.map(() => "(?, ?)").join(", ");
        const { results } = await db.prepare(`WITH requested(slug, tag) AS (VALUES ${placeholders})
          SELECT r.slug, COALESCE(t.amount, 0) AS count, h.visitor_hash IS NOT NULL AS liked
          FROM requested r LEFT JOIN card_totals t ON t.slug = r.slug
          LEFT JOIN card_hearts h ON h.slug = r.slug AND h.visitor_hash = r.tag`).bind(...pairs.flat()).all();
        for (const row of results) cards[row.slug] = formatCard(row);
      }
      return { cards };
    }
    const match = /^\/v1\/cards\/([^/]+)$/.exec(path);
    if (!match || !validSlug(match[1])) throw new HttpError(404, "not_found");
    if (method !== "GET" && method !== "PUT") throw new HttpError(405, "method_not_allowed");
    const slug = match[1];
    if (!(await allowedCards(env)).has(slug)) throw new HttpError(404, "card_not_published");
    if (method === "GET") {
      const id = request.headers.get("X-Visitor-Id");
      const tag = id ? await identifier(env, visitorId(id), "heart/" + slug) : "";
      return formatCard(await cardState(db, slug, tag).first());
    }
    const body = await readJson(request);
    const id = visitorId(body.visitorId);
    if (typeof body.liked !== "boolean") throw new HttpError(400, "invalid_liked");
    const tag = await identifier(env, id, "heart/" + slug);
    const query = body.liked
      ? "INSERT INTO card_hearts(slug, visitor_hash) VALUES (?, ?) ON CONFLICT DO NOTHING"
      : "DELETE FROM card_hearts WHERE slug = ? AND visitor_hash = ?";
    const [, state] = await db.batch([db.prepare(query).bind(slug, tag), cardState(db, slug, tag)]);
    return formatCard(state.results[0]);
  }

  return {
    async fetch(request, env) {
      const origin = request.headers.get("Origin");
      const headers = { "Cache-Control": "no-store", "Vary": "Origin", "X-Content-Type-Options": "nosniff" };
      if (origin && origin === env.PAGES_ORIGIN) headers["Access-Control-Allow-Origin"] = origin;
      try {
        if ((origin && origin !== env.PAGES_ORIGIN) || (!origin && !["GET", "HEAD"].includes(request.method)))
          throw new HttpError(403, "origin_not_allowed");
        if (request.method === "OPTIONS") {
          return new Response(null, { status: 204, headers: { ...headers,
            "Access-Control-Allow-Headers": "Content-Type, X-Visitor-Id",
            "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS", "Access-Control-Max-Age": "600" } });
        }
        return Response.json(await route(request, env), { headers });
      } catch (error) {
        if (!(error instanceof HttpError)) console.error("Engagement handler failed", error?.name);
        return Response.json({ error: error instanceof HttpError ? error.message : "engagement_unavailable" },
          { status: error instanceof HttpError ? error.status : 503, headers });
      }
    },
    async scheduled(_event, env) {
      // Days never reopen. Historical aggregates remain while old one-day hashes expire.
      const cutoff = kstDay(now() - 2 * 86_400_000);
      await env.DB.prepare("DELETE FROM visit_browsers WHERE day < ?").bind(cutoff).run();
    },
  };
}

export default createWorker();
