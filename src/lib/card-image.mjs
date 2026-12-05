import {
  SITE, PALETTE, renderer, font, block, text, drawBlock, rule, portrait, metadata,
} from "./artwork.mjs";
import { CARD_HEIGHT as H, CARD_WIDTH as W } from "../data/card.mjs";
import { dateLabel } from "../data/date-label.mjs";
import { digest } from "../data/editorial-evidence.mjs";

const PAD = 64;
const CONTENT = W - 2 * PAD;
const TOP = 106;
function layout(ctx, q) {
  // Keep the complete bilingual text and its source inside the image.
  // For longer quotations, give the text more of the photograph's space.
  const source = block(ctx, q.source, CONTENT - 225, "Archive Sans", 26, 34);
  const sourceY = H - 99 - source.height;
  const dateY = sourceY - 49;
  for (let k = 74; k >= 32; k -= 2) {
    const e = Math.round(Math.max(23, k * .49));
    const ko = block(ctx, q.ko, CONTENT, "Archive Bold", k, Math.ceil(k * 1.17));
    const en = block(ctx, q.en, CONTENT - 6, "Archive Serif", e, Math.ceil(e * 1.26));
    const contentHeight = 104 + ko.height + 28 + en.height + 52;
    const portraitHeight = Math.min(530, dateY - TOP - contentHeight);
    if (portraitHeight >= 249) {
      const empty = dateY - (TOP + portraitHeight + contentHeight);
      return {ko, en, source, sourceY, dateY, portraitHeight,
        bodyTop: TOP + portraitHeight + Math.min(empty / 2, 43)};
    }
  }
  throw Error("Full bilingual quote exceeds legible card bounds: " + q.id);
}

function paintHeader(ctx) {
  ctx.fillStyle = PALETTE.black;
  ctx.fillRect(0, 0, W, H);
  const x = PAD;
  ctx.fillStyle = PALETTE.lime;
  ctx.fillRect(x, 31, 42, 42);
  ctx.fillStyle = PALETTE.black;
  for (const offset of [7, 23]) {
    ctx.beginPath();
    ctx.moveTo(x + offset, 41); ctx.lineTo(x + offset + 12, 41);
    ctx.lineTo(x + offset + 12, 55); ctx.lineTo(x + offset + 5, 63);
    ctx.lineTo(x + offset, 63); ctx.lineTo(x + offset + 6, 53);
    ctx.lineTo(x + offset, 53); ctx.fill();
  }
  text(ctx, "AI QUOTE", x + 55, 67, "Archive Bold", 41, PALETTE.white);
  ctx.textAlign = "right";
  text(ctx, SITE, W - PAD, 62, "Archive Sans", 25, PALETTE.silver);
  ctx.textAlign = "left";
  rule(ctx, 0, TOP - 1, W, PALETTE.line);
}

function paintProfile(ctx, photo, p) {
  const h = photo.height;
  ctx.fillStyle = PALETTE.section;
  ctx.fillRect(0, TOP, W, h);
  ctx.drawImage(photo, W - photo.width, TOP);
  const fade = Math.min(285, Math.round(photo.width * .43));
  const gradient = ctx.createLinearGradient(W - photo.width, 0, W - photo.width + fade, 0);
  gradient.addColorStop(0, PALETTE.section); gradient.addColorStop(.52, "#10241be0"); gradient.addColorStop(1, "#10241b00");
  ctx.fillStyle = gradient; ctx.fillRect(W - photo.width, TOP, fade, h);
  // The bright bracket sits outside the face and frames the photographic field.
  rule(ctx, W - 68, TOP + 28, 40, PALETTE.lime, 2);
  ctx.fillRect(W - 30, TOP + 28, 2, 39);
  const base = TOP + h * .67;
  text(ctx, p.english.toUpperCase(), PAD, base - 70, "Archive Bold", 28, PALETTE.lime);
  let nameSize = 76;
  font(ctx, "Archive Bold", nameSize);
  while (ctx.measureText(p.name).width > 514 && nameSize > 52) font(ctx, "Archive Bold", --nameSize);
  text(ctx, p.name, PAD - 3, base + 5, "Archive Bold", nameSize, PALETTE.white);
  font(ctx, "Archive Sans", 26);
  const roleText = ctx.measureText(p.role).width > 514 ? p.role.replace(" · ", "\n") : p.role;
  const role = block(ctx, roleText, 514, "Archive Sans", 26, 31);
  drawBlock(ctx, role, PAD, base + 48, PALETTE.silver);
  rule(ctx, 0, TOP + h - 1, W, PALETTE.line);
}

function paintContent(ctx, card, q, p) {
  const {bodyTop: y, ko, en, source, sourceY, dateY} = card;
  text(ctx, "“", PAD - 3, y + 106, "Archive Bold", 116, PALETTE.lime);
  drawBlock(ctx, ko, PAD - 2, y + 104 + ko.size * .81, PALETTE.white);
  drawBlock(ctx, en, PAD, y + 104 + ko.height + 28 + en.size * .79, "#b7cab9");
  rule(ctx, PAD, dateY - 39, CONTENT, PALETTE.line, 2);
  const date = q.date.replaceAll("-", ".");
  text(ctx, dateLabel(q.dateKind), PAD, dateY + 4, "Archive Bold", 22, PALETTE.lime);
  text(ctx, date, PAD + 225, dateY + 5, "Archive Sans", 27, PALETTE.white);
  text(ctx, "출처", PAD, sourceY + 4, "Archive Bold", 22, PALETTE.lime);
  drawBlock(ctx, source, PAD + 225, sourceY + 5, PALETTE.white);
  rule(ctx, PAD, H - 85, CONTENT, PALETTE.line);
  // Use the photographer's English credit when Wikimedia supplies two scripts.
  const artist = p.artist.split(" / ").at(-1);
  const credit = "Photo  " + artist + "   ·   " + p.license + "   ·   Cropped & toned";
  let size = 21;
  font(ctx, "Archive Sans", size);
  while (ctx.measureText(credit).width > CONTENT && size > 15) font(ctx, "Archive Sans", --size);
  text(ctx, credit, PAD, H - 42, "Archive Sans", size, PALETTE.faint);
}

export async function renderCard(q, person) {
  const api = await renderer();
  const canvas = api.createCanvas(W, H);
  const ctx = canvas.getContext("2d");
  const layoutData = layout(ctx, q);
  paintHeader(ctx);
  paintProfile(ctx, await portrait(api, person.id, layoutData.portraitHeight), person);
  paintContent(ctx, layoutData, q, person);
  return metadata(await canvas.encode("png"), {
    quote: q.id, digest: digest(q), source: q.url, page: "https://" + SITE + "quotes/" + q.id + "/",
    photo: person.photoSource, artist: person.artist, license: person.licenseUrl,
    adaptation: "Cropped, green-toned and overlaid with scan lines and glyphs.",
  });
}
