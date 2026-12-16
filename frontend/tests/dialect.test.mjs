// O corpus compartilhado com o servidor (#824): o markdown-it do editor precisa produzir o
// mesmo HTML que skeleton/common/markdown.py (tests/unit/test_markdown.py confere o outro lado).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { ALL_FEATURES, FEATURES, inlineImageRef, isAllowedLink, organizationImages, renderHtml, validateFeatures } from "../src/markdown-editor/dialect.js";

const corpus = JSON.parse(readFileSync(new URL("../../tests/fixtures/markdown/corpus.json", import.meta.url), "utf8"));

for (const entry of corpus) {
  test(`corpus: ${entry.name}`, () => {
    const imageSrc = entry.image_organization ? organizationImages(entry.image_organization) : null;
    assert.equal(renderHtml(entry.markdown, entry.features, { imageSrc }), entry.html);
  });
}

test("links", () => {
  for (const url of ["https://exemplo.test", "HTTPS://exemplo.test/a", "/o/x/"]) assert.ok(isAllowedLink(url), url);
  for (const url of ["https://", "http://exemplo.test", "//evil.test", "/\\evil", "mailto:a@b.test", "javascript:x", "relativo", ""]) {
    assert.ok(!isAllowedLink(url), url);
  }
});

test("features", () => {
  assert.deepEqual(validateFeatures(null), [...FEATURES]);
  assert.deepEqual(validateFeatures(["link", "emphasis"]), ["emphasis", "link"]);
  assert.throws(() => validateFeatures(["tables"]), /Unknown/);
  assert.throws(() => validateFeatures(["link", "link"]), /Repeated/);
  assert.throws(() => validateFeatures("link"), /sequence/);
  assert.ok(!FEATURES.includes("image"), "a imagem nunca está no conjunto padrão");
  assert.deepEqual(validateFeatures(["image", "link"]), ["link", "image"]);
  assert.deepEqual(ALL_FEATURES.slice(-1), ["image"]);
});

test("caminho das imagens da organização", () => {
  const org = "11111111-1111-4111-8111-111111111111";
  const image = "22222222-2222-4222-8222-222222222222";
  assert.deepEqual(inlineImageRef(`/o/${org}/images/${image}/`), [org, image]);
  for (const url of [`/o/${org}/images/${image}`, `/o/${org}/images/${image}/x`, `https://e.test/o/${org}/images/${image}/`, "/o/AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA/images/22222222-2222-4222-8222-222222222222/", null]) {
    assert.equal(inlineImageRef(url), null, String(url));
  }
});
