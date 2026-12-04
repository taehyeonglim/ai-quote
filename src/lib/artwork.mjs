import { readFile } from "node:fs/promises";
import path from "node:path";
import { crc32 } from "node:zlib";
export const SITE = "taehyeonglim.github.io/ai-quote/";
const FONTS = [
  ["Pretendard-Regular.otf", "Archive Sans"],
  ["Pretendard-Bold.otf", "Archive Bold"],
  ["SourceSerif4-Italic.ttf", "Archive Serif"],
];
export const PALETTE = {
  black: "#0b110f", section: "#10241b", lime: "#b1fb75",
  white: "#f1f3ea", silver: "#b8c5b9", faint: "#8ea395", line: "#37463b",
};
const FACE_Y = {
  "elon-musk": .28, "yann-lecun": .27, "geoffrey-hinton": .31,
  "sam-altman": .25, "fei-fei-li": .18, "demis-hassabis": .28,
  "jensen-huang": .44, "dario-amodei": .44, "yoshua-bengio": .49,
  "andrew-ng": .32, "joy-buolamwini": .44, "sundar-pichai": .38,
  "satya-nadella": .40, "andrej-karpathy": .33,
};

let setup;
export function renderer() {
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

export function font(ctx, family, size) {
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

export function block(ctx, text, width, family, size, leading) {
  font(ctx, family, size);
  const wrapped = lines(ctx, text, width);
  return {family, size, rows: wrapped, leading, height: wrapped.length * leading};
}

export function text(ctx, value, x, y, family, size, color) {
  font(ctx, family, size);
  ctx.fillStyle = color;
  ctx.fillText(value, x, y);
}
export function drawBlock(ctx, obj, x, y, color) {
  font(ctx, obj.family, obj.size);
  ctx.fillStyle = color;
  for (const [i, line] of obj.rows.entries()) ctx.fillText(line, x, y + i * obj.leading);
}
export function rule(ctx, x, y, width, color, thickness = 1) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, width, thickness);
}

export async function portrait(api, pid, height, w = Math.min(716, Math.round(height * 1.28)), zoom = 1) {
  const image = await api.loadImage(await readFile(path.resolve("public/portraits", pid + ".webp")));
  const result = api.createCanvas(w, height);
  const ctx = result.getContext("2d");
  const ratio = zoom * Math.max(w / image.width, height / image.height);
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

// Store full source and licence links in the file as standard iTXt metadata.
// This keeps attribution attached when the PNG is saved outside the site.
export function metadata(png, record) {
  const fields = Buffer.from("AI Quote\0\0\0\0\0" + JSON.stringify(record), "utf8");
  const chunk = Buffer.alloc(12 + fields.length);
  chunk.writeUInt32BE(fields.length, 0); chunk.write("iTXt", 4);
  fields.copy(chunk, 8); chunk.writeUInt32BE(crc32(chunk.subarray(4, -4)), chunk.length - 4);
  return Buffer.concat([png.subarray(0, -12), chunk, png.subarray(-12)]);
}
