import { digest } from "./editorial-evidence.mjs";

export const PREVIEW_WIDTH = 1200;
export const PREVIEW_HEIGHT = 630;

// A correction changes the image URL that social crawlers see on their next fetch.
export const quotePreviewPath = (q) =>
  "social/quotes/" + q.id + ".png?v=" + digest(q).slice(0, 16);
