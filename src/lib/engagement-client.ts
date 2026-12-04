import config from "../data/engagement-config.json";

const apiBase = (import.meta.env.PUBLIC_ENGAGEMENT_API || config.apiBase || "")
  .trim()
  .replace(/\/+$/, "");
export const engagementConfigured = Boolean(apiBase);
const visitorKey = "ai-quote.visitor.v1";
const validId =
  /^[a-f\d]{8}-[a-f\d]{4}-4[a-f\d]{3}-[89ab][a-f\d]{3}-[a-f\d]{12}$/i;
export type Voter = { id: string; persistent: boolean };
export type Heart = { count: number; liked: boolean };
let visitor: Promise<Voter> | undefined;

function readOrCreateVisitor(): Voter {
  const fresh = () => crypto.randomUUID();
  try {
    const saved = localStorage.getItem(visitorKey);
    if (saved && validId.test(saved)) return { id: saved, persistent: true };
    const id = fresh();
    localStorage.setItem(visitorKey, id);
    return { id, persistent: true };
  } catch {
    // Read counts without registering visits or likes for an unpersisted ID.
    return { id: fresh(), persistent: false };
  }
}
export function getVisitor(): Promise<Voter> {
  visitor ??= navigator.locks
    ? navigator.locks.request(visitorKey, readOrCreateVisitor)
    : Promise.resolve().then(readOrCreateVisitor);
  return visitor;
}

async function request(route: string, method: string, body?: object) {
  if (!apiBase) throw new Error("집계 서비스 주소 미설정");
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(apiBase + route, {
      method,
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    if (!response.ok) throw new Error("집계 요청 실패: " + response.status);
    return await response.json();
  } finally {
    window.clearTimeout(timeout);
  }
}
function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}
function heart(data: Heart): Heart {
  if (!data || !count(data.count) || typeof data.liked !== "boolean")
    throw new Error("잘못된 하트 집계");
  return data;
}

export async function getHearts(
  voter: Voter,
  slugs: string[],
): Promise<Map<string, Heart>> {
  const result = new Map<string, Heart>();
  for (let start = 0; start < slugs.length; start += 100) {
    const batch = slugs.slice(start, start + 100);
    const { cards } = await request("/v1/cards/query", "POST", {
      visitorId: voter.id,
      slugs: batch,
    });
    if (!cards || typeof cards !== "object" || Array.isArray(cards))
      throw new Error("잘못된 카드 집계");
    for (const slug of batch) {
      if (Object.hasOwn(cards, slug)) result.set(slug, heart(cards[slug]));
    }
  }
  return result;
}

export async function setHeart(
  voter: Voter,
  slug: string,
  liked: boolean,
): Promise<Heart> {
  if (!voter.persistent)
    throw new Error("브라우저 저장소를 사용할 수 없습니다");
  return heart(
    await request("/v1/cards/" + encodeURIComponent(slug), "PUT", {
      visitorId: voter.id,
      liked,
    }),
  );
}
export async function visitCounts(
  voter: Voter,
): Promise<{ today: number; total: number }> {
  const totals = voter.persistent
    ? await request("/v1/visits", "POST", { visitorId: voter.id })
    : await request("/v1/visits", "GET");
  if (
    !count(totals.today) ||
    !count(totals.total) ||
    totals.total < totals.today
  )
    throw new Error("잘못된 방문 집계");
  return totals;
}
