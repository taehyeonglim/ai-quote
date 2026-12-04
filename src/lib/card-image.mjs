import { readFile } from "node:fs/promises";
import path from "node:path";
import { crc32 } from "node:zlib";
import { CARD_HEIGHT as H, CARD_WIDTH as W } from "../data/card.mjs";
import { dateLabel } from "../data/date-label.mjs";
import { digest } from "../data/editorial-evidence.mjs";

const PAD = 64;
const CONTENT = W - 2 * PAD;
const TOP = 106;
const SITE = "taehyeonglim.github.io/ai-quote/";
const FONTS = [
  ["Pretendard-Regular.otf", "Archive Sans"],
  ["Pretendard-Bold.otf", "Archive Bold"],
  ["SourceSerif4-Italic.ttf", "Archive Serif"],
];
const PALETTE = {
  black: "#0b110f", section: "#10241b", lime: "#b1fb75",
  white: "#f1f3ea", silver: "#b8c5b9", faint: "#8ea395", line: "#37463b",
};
const FACE_Y = {
  "elon-musk": .28, "yann-lecun": .27, "geoffrey-hinton": .31,
  "sam-altman": .25, "fei-fei-li": .18, "demis-hassabis": .28,
};

let setup;
function renderer() {
  if (!setup) {
    // These cards have no dependence on locally installed typefaces.
    process.env.DISABLE_SYSTEM_FONTS_LOAD = "1";
    setup = import("@napi-rs/canvas").then((api) => {
      for (const [filename, family] of FONTS) {
        const source = path.resolve("src/assets/card-fonts", filename);
        if (!api.GlobalFonts.registerFromPath(source, family)) {
          throw Error("Could not load card typeface " + filename);
        }
      }
      return api;
    });
  }
  return setup;
}

function font(ctx, family, size) {
  ctx.font = size + 'px "' + family + '"';
}

function lines(ctx, text, maxWidth) {
  const rows = [];
  for (const paragraph of text.trim().split(/\r?\n/)) {
    let row = "";
    for (const word of paragraph.trim().split(/\s+/)) {
      const candidate = row ? row + " " + word : word;
      if (ctx.measureText(candidate).width <= maxWidth) {
        row = candidate;
        continue;
      }
      if (row) rows.push(row);
      row = "";
      for (const char of word) {
        if (row && ctx.measureText(row + char).width > maxWidth) {
          rows.push(row);
          row = "";
        }
        row += char;
      }
    }
    rows.push(row);
  }
  return rows;
}

function block(ctx, text, width, family, size, leading) {
  font(ctx, family, size);
  const wrapped = lines(ctx, text, width);
  return {family, size, rows: wrapped, leading, height: wrapped.length * leading};
}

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

function text(ctx, value, x, y, family, size, color) {
  font(ctx, family, size);
  ctx.fillStyle = color;
  ctx.fillText(value, x, y);
}
function drawBlock(ctx, obj, x, y, color) {
  font(ctx, obj.family, obj.size);
  ctx.fillStyle = color;
  for (const [i, line] of obj.rows.entries()) ctx.fillText(line, x, y + i * obj.leading);
}
function rule(ctx, x, y, width, color, thickness = 1) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, width, thickness);
}

async function portrait(api, pid, height) {
  const image = await api.loadImage(await readFile(path.resolve("public/portraits", pid + ".webp")));
  const w = Math.min(716, Math.round(height * 1.28));
  const result = api.createCanvas(w, height);
  const ctx = result.getContext("2d");
  const ratio = Math.max(w / image.width, height / image.height);
  const imageH = image.height * ratio;
  const y = Math.max(height - imageH, Math.min(0, height * .42 - imageH * (FACE_Y[pid] ?? .27)));
  ctx.drawImage(image, (w - image.width * ratio) / 2, y, image.width * ratio, imageH);
  const pixels = ctx.getImageData(0, 0, w, height);
  for (let i = 0; i < pixels.data.length; i += 4) {
    const v = Math.max(0, Math.min(1, ((pixels.data[i] * .299 +
      pixels.data[i + 1] * .587 + pixels.data[i + 2] * .114) / 255 - .04) * 1.16));
    pixels.data[i] = 7 + 167 * v;
    pixels.data[i + 1] = 22 + 183 * v;
    pixels.data[i + 2] = 17 + 143 * v;
  }
  ctx.putImageData(pixels, 0, 0);
  for (let y = 0; y < height; y += 5) rule(ctx, 0, y, w, "#06170c23");
  const glyphs = "010110100111010";
  font(ctx, "Archive Sans", 14);
  for (let col = 0; col < 12; col++) {
    const left = col < 7 ? col * 24 : w - (col - 6) * 19;
    for (let row = 0; row < 13; row++) {
      const top = (col * 47 + row * 20) % height;
      ctx.fillStyle = row === 12 ? "#b6fdb78a" : "#a8ebb93b";
      ctx.fillText(glyphs[(col + row) % glyphs.length], left, top);
    }
  }
  return result;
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
  text(ctx, p.role, PAD, base + 48, "Archive Sans", 26, PALETTE.silver);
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

// Store full source and licence links in the file as standard iTXt metadata.
// This keeps attribution attached when the PNG is saved outside the site.
function metadata(png, record) {
  const fields = Buffer.from("AI Quote\0\0\0\0\0" + JSON.stringify(record), "utf8");
  const chunk = Buffer.alloc(12 + fields.length);
  chunk.writeUInt32BE(fields.length, 0); chunk.write("iTXt", 4);
  fields.copy(chunk, 8); chunk.writeUInt32BE(crc32(chunk.subarray(4, -4)), chunk.length - 4);
  return Buffer.concat([png.subarray(0, -12), chunk, png.subarray(-12)]);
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
