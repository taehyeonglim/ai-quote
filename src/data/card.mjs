import { evidenceFor, status } from "./editorial-evidence.mjs";

export const CARD_WIDTH = 1080;
export const CARD_HEIGHT = 1350;

// Gallery, PNG route, downloads, and the release gate use the same test.
export function isCardEligible(quote, evidence) {
  if (status(quote) !== "published" || evidence?.decision !== "verified") return false;
  try {
    evidenceFor(quote, quote, evidence);
    return true;
  } catch {
    return false;
  }
}
