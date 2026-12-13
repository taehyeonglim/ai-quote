import { readFile } from "node:fs/promises";
import { SITE, PALETTE as P, renderer, block, text, drawBlock, rule, portrait, metadata } from "./artwork.mjs";
import { digest } from "../data/editorial-evidence.mjs";
import { dateLabel } from "../data/date-label.mjs";

import { PREVIEW_WIDTH, PREVIEW_HEIGHT } from "../data/social-preview.mjs";
const W = PREVIEW_WIDTH;
const H = PREVIEW_HEIGHT;
const PAD = 60;

async function surface() {
  const api = await renderer();
  const canvas = api.createCanvas(W, H);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = P.black;
  ctx.fillRect(0, 0, W, H);
  return {api, canvas, ctx};
}

function mark(ctx, x, y, size, color = P.lime) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(size / 44, size / 44);
  ctx.fillStyle = color;
  for (const left of [0, 25]) {
    ctx.beginPath();
    ctx.moveTo(left, 0);
    ctx.lineTo(left + 19, 0);
    ctx.lineTo(left + 19, 19);
    ctx.lineTo(left + 7, 34);
    ctx.lineTo(left - 1, 34);
    ctx.lineTo(left + 9, 17);
    ctx.lineTo(left, 17);
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();
}

function brandLine(ctx) {
  mark(ctx, PAD, 53, 37);
  text(ctx, "AI QUOTE", PAD + 53, 81, "Archive Bold", 38, P.white);
}

function bottom(ctx, credits = "") {
  rule(ctx, PAD, H - 68, W - 2 * PAD, "#404040");
  text(ctx, SITE, PAD, H - 30, "Archive Sans", 24, P.silver);
  if (credits) {
    ctx.textAlign = "right";
    text(ctx, credits, W - PAD, H - 30, "Archive Sans", 15, P.silver);
    ctx.textAlign = "left";
  }
}

function photoInfo(p) {
  return {photo: p.photoSource, artist: p.artist, license: p.licenseUrl, adaptation: "Cropped and converted to grayscale with adjusted contrast."};
}

export async function renderArchivePreview(kind, people) {
  const {api, canvas, ctx} = await surface();
  if (kind === "home") {
    // An ascending contact sheet: each panel is framed to keep the eyes in view.
    const subjects = ["elon-musk", "fei-fei-li", "geoffrey-hinton"].map(id => people.find(p => p.id === id));
    const columns = [
      {x: 591, y: 128, w: 171, h: 363},
      {x: 776, y: 86, w: 176, h: 397},
      {x: 966, y: 45, w: 174, h: 430},
    ];
    for (const [i, p] of subjects.entries()) {
      const {x, y, w, h} = columns[i];
      ctx.drawImage(await portrait(api, p.id, h, w, p.id === "fei-fei-li" ? 1.4 : 1), x, y);
      rule(ctx, x, y - 4, w, P.lime, 2);
      const fade = ctx.createLinearGradient(0, y + h * .73, 0, y + h);
      fade.addColorStop(0, "#08080800"); fade.addColorStop(1, "#080808e8");
      ctx.fillStyle = fade; ctx.fillRect(x, y + h * .73, w, h * .27);
      text(ctx, p.name, x + 10, y + h - 14, "Archive Bold", 20, P.white);
    }
    mark(ctx, PAD + 2, 91, 82);
    text(ctx, "AI QUOTE", PAD - 5, 294, "Archive Bold", 109, P.white);
    text(ctx, "인공지능을 말한 사람들", PAD, 373, "Archive Bold", 48, P.lime);
    bottom(ctx, "사진  Gage Skidmore · ITU Pictures · Cmichel67");
    return metadata(await canvas.encode("png"), {kind, photos: subjects.map(photoInfo)});
  }
  // The general archive image contains no person's likeness or quote content.
  const glow = ctx.createRadialGradient(902, 268, 15, 902, 268, 390);
  glow.addColorStop(0, "#222222"); glow.addColorStop(1, P.black);
  ctx.fillStyle = glow; ctx.fillRect(520, 0, 680, H - 80);
  for (let x = 692; x < 1140; x += 18) {
    for (let y = 65; y < 498; y += 18) {
      ctx.fillStyle = (x / 18 + y / 18) % 4 < 1 ? "#bbbbbb42" : "#88888840";
      ctx.fillRect(x, y, 2, 2);
    }
  }
  mark(ctx, 726, 165, 354);
  text(ctx, "AI QUOTE", PAD - 4, 294, "Archive Bold", 127, P.white);
  text(ctx, "인공지능 발언 아카이브", PAD, 362, "Archive Bold", 44, P.lime);
  bottom(ctx);
  return metadata(await canvas.encode("png"), {kind: "brand"});
}

export async function renderQuotePreview(q, p) {
  const {api, canvas, ctx} = await surface();
  const w = 438;
  const photo = await portrait(api, p.id, 538, w);
  ctx.drawImage(photo, W - w, 0);
  const fade = ctx.createLinearGradient(W - w, 0, W - w + 110, 0);
  fade.addColorStop(0, P.black); fade.addColorStop(1, "#08080800");
  ctx.fillStyle = fade; ctx.fillRect(W - w, 0, 111, 539);
  const foot = ctx.createLinearGradient(0, 455, 0, 539);
  foot.addColorStop(0, "#08080800"); foot.addColorStop(1, P.black);
  ctx.fillStyle = foot; ctx.fillRect(W - w, 455, w, 85);
  brandLine(ctx);
  const available = W - w - PAD + 6;
  let body;
  for (let size = 66; size >= 28; size -= 2) {
    const candidate = block(ctx, q.ko, available, "Archive Bold", size, Math.ceil(size * 1.19));
    if (candidate.height <= 310) { body = candidate; break; }
  }
  if (!body) throw Error("Korean quotation exceeds landscape preview bounds: " + q.id);
  const bodyY = 126 + (310 - body.height) / 2;
  drawBlock(ctx, body, PAD - 3, bodyY + body.size * .85, P.white);
  rule(ctx, PAD, 461, 52, P.lime, 4);
  text(ctx, p.name, PAD, 508, "Archive Bold", 35, P.lime);
  const offset = Math.ceil(ctx.measureText(p.name).width) + 24;
  text(ctx, dateLabel(q.dateKind) + "  " + q.date.replaceAll("-", "."), PAD + offset, 507, "Archive Sans", 23, P.silver);
  bottom(ctx, "Photo  " + p.artist.split(" / ").at(-1) + "  ·  " + p.license);
  return metadata(await canvas.encode("png"), {
    kind: "quote", quote: q.id, digest: digest(q), source: q.url, ...photoInfo(p),
  });
}

export async function renderFavicon(size) {
  const api = await renderer();
  // process.cwd() works for the static output bundle as well as the dev server.
  const svg = await readFile("public/favicon.svg", "utf8");
  const original = await api.loadImage(Buffer.from(svg.replace("<svg ", '<svg width="' + size + '" height="' + size + '" ')));
  const canvas = api.createCanvas(size, size);
  canvas.getContext("2d").drawImage(original, 0, 0, size, size);
  return canvas.encode("png");
}
