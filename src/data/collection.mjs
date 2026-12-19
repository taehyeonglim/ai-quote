// Input is eligible cards in stable, newest-first order.
export function recommendations(cards, spotlight) {
  const excluded = new Set(spotlight.map((q) => q.id));
  const remaining = cards.filter((q) => !excluded.has(q.id));
  const seen = new Set();
  const first = [],
    extras = [];
  for (const q of remaining) {
    (seen.has(q.person) ? extras : first).push(q);
    seen.add(q.person);
  }
  return [...first, ...extras].slice(0, 6);
}

export const pageSize = (view) => (view === "cards" ? 6 : 12);

export function pageOf(items, requested, view) {
  const size = pageSize(view);
  const pages = Math.ceil(items.length / size);
  const page = Math.max(
    1,
    Math.min(pages, Number.isSafeInteger(requested) ? requested : 1),
  );
  const offset = (page - 1) * size;
  return { page, pages, offset, visible: items.slice(offset, offset + size) };
}
