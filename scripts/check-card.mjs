import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { crc32 } from "node:zlib";
import { CARD_HEIGHT, CARD_WIDTH, isCardEligible } from "../src/data/card.mjs";
import { PREVIEW_WIDTH, PREVIEW_HEIGHT, quotePreviewPath } from "../src/data/social-preview.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";

const signature = Buffer.from("89504e470d0a1a0a", "hex");
const keyword = Buffer.from("AI Quote\0\0\0\0\0");
const output = "dist/cards";

function metadata(png, width, height) {
  assert(png.subarray(0, 8).equals(signature), "Not a PNG");
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.equal(png.readUInt32BE(16), width);
  assert.equal(png.readUInt32BE(20), height);
  let proof;
  for (let position = 8; position < png.length;) {
    const length = png.readUInt32BE(position);
    const type = png.toString("ascii", position + 4, position + 8);
    const end = position + 8 + length;
    assert(end + 4 <= png.length, "Truncated PNG chunk");
    assert.equal(crc32(png.subarray(position + 4, end)), png.readUInt32BE(end), "Broken card PNG");
    const value = png.subarray(position + 8, end);
    if (type === "iTXt" && value.subarray(0, keyword.length).equals(keyword)) {
      proof = JSON.parse(value.subarray(keyword.length).toString("utf8"));
    }
    if (type === "IEND") {
      assert.equal(end + 4, png.length);
      assert(proof, "Missing card provenance");
      return proof;
    }
    position = end + 4;
  }
  throw Error("Incomplete card PNG");
}

export function checkCard(q, evidence, person, folder = output) {
  const file = folder + "/" + q.id + ".png";
  if (!isCardEligible(q, evidence)) {
    assert(!existsSync(file), "Ineligible card exposed: " + q.id);
    return null;
  }
  const data = readFileSync(file);
  const proof = metadata(data, CARD_WIDTH, CARD_HEIGHT);
  assert.equal(proof.quote, q.id);
  assert.equal(proof.digest, digest(q));
  assert.equal(proof.source, q.url);
  assert.equal(proof.photo, person.photoSource);
  assert.equal(proof.artist, person.artist);
  assert.equal(proof.license, person.licenseUrl);
  return createHash("sha256").update(data).digest("hex");
}

export function checkCardInventory(manifest, folder = output) {
  const expected = Object.entries(manifest).filter(([, row]) => row.png)
    .map(([id]) => id + ".png").sort();
  const files = existsSync(folder) ? readdirSync(folder).filter(name => name.endsWith(".png")).sort() : [];
  assert.deepEqual(files, expected, "Stale or missing share card");
}

const previewFolder = "dist/social";
const base = "https://taehyeonglim.github.io/ai-quote/";
const fileHash = (data) => createHash("sha256").update(data).digest("hex");

export function checkPreviewMeta(html, relative) {
  const tags = html.match(/<meta\b[^>]*>/g) || [];
  function value(key) {
    return tags.find(tag => tag.includes('="' + key + '"'))?.match(/ content="([^"]*)"/)?.[1];
  }
  assert.equal(value("og:image"), base + relative);
  assert.equal(value("twitter:image"), value("og:image"));
  assert.equal(value("og:image:type"), "image/png");
  assert.equal(value("og:image:width"), String(PREVIEW_WIDTH));
  assert.equal(value("og:image:height"), String(PREVIEW_HEIGHT));
  assert.equal(value("twitter:card"), "summary_large_image");
  assert(value("og:image:alt") && value("twitter:image:alt") === value("og:image:alt"));
  for (const name of ["title", "description"]) assert(value("twitter:" + name));
}

export function checkQuotePreview(q, cardHash, person, html, folder = previewFolder) {
  const file = folder + "/quotes/" + q.id + ".png";
  if (!cardHash) {
    assert(!existsSync(file), "Stale preview for an ineligible quote: " + q.id);
    checkPreviewMeta(html, "social/brand.png");
    return fileHash(readFileSync(folder + "/brand.png"));
  }
  checkPreviewMeta(html, quotePreviewPath(q));
  const data = readFileSync(file);
  const proof = metadata(data, PREVIEW_WIDTH, PREVIEW_HEIGHT);
  assert.equal(proof.kind, "quote");
  assert.equal(proof.quote, q.id);
  assert.equal(proof.digest, digest(q));
  assert.equal(proof.source, q.url);
  assert.equal(proof.artist, person.artist);
  assert.equal(proof.photo, person.photoSource);
  assert.equal(proof.license, person.licenseUrl);
  return fileHash(data);
}

export function checkArchivePreviews(quotes) {
  checkCardInventory(quotes, previewFolder + "/quotes");
  for (const kind of ["home", "brand"]) {
    const data = readFileSync(previewFolder + "/" + kind + ".png");
    const proof = metadata(data, PREVIEW_WIDTH, PREVIEW_HEIGHT);
    assert.equal(proof.kind, kind);
    if (kind === "brand") assert.deepEqual(proof, {kind: "brand"});
    if (kind === "home") assert(proof.photos.length >= 2);
  }
  checkPreviewMeta(readFileSync("dist/index.html", "utf8"), "social/home.png");
  checkPreviewMeta(readFileSync("dist/archive/index.html", "utf8"), "social/brand.png");
  for (const [name, size] of [["favicon-16", 16], ["favicon-32", 32], ["apple-touch-icon", 180]]) {
    const png = readFileSync("dist/" + name + ".png");
    assert(png.subarray(0, 8).equals(signature));
    assert.equal(png.readUInt32BE(16), size);
    assert.equal(png.readUInt32BE(20), size);
  }
}
