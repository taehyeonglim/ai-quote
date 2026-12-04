import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { crc32 } from "node:zlib";
import { CARD_HEIGHT, CARD_WIDTH, isCardEligible } from "../src/data/card.mjs";
import { digest } from "../src/data/editorial-evidence.mjs";

const signature = Buffer.from("89504e470d0a1a0a", "hex");
const keyword = Buffer.from("AI Quote\0\0\0\0\0");
const output = "dist/cards";

function metadata(png) {
  assert(png.subarray(0, 8).equals(signature), "Not a PNG");
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.equal(png.readUInt32BE(16), CARD_WIDTH);
  assert.equal(png.readUInt32BE(20), CARD_HEIGHT);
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
  const proof = metadata(data);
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
