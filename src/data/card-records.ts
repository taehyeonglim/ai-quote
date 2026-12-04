import { allQuotes, latest } from "./archive";
import { isCardEligible } from "./card.mjs";

const evidence = import.meta.glob("../../editorial/evidence/*.json", {
  eager: true,
  import: "default",
});
export const cardQuotes = latest(allQuotes.filter(q =>
  isCardEligible(q, evidence["../../editorial/evidence/" + q.id + ".json"]),
));
export const cardIds = new Set(cardQuotes.map(q => q.id));
