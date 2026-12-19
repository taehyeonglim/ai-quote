import { cardQuotes } from "./card-records";
import type { Quote } from "./archive";
const picks = [
  "demis-hassabis-8d4305f60fe5",
  "sam-altman-2b718102a227",
  "yann-lecun-89df36d52ab6",
  "dario-amodei-f8bd4ac9b82f",
  "elon-musk-8f7d49879d3d",
];
export const slides: Quote[] = [];
for (const q of [
  ...picks.map((id) => cardQuotes.find((q) => q.id === id)),
  ...cardQuotes,
]) {
  if (slides.length >= cardQuotes.length - 1) break;
  if (q && !slides.some((s) => s.person === q.person)) slides.push(q);
  if (slides.length === 5) break;
}
