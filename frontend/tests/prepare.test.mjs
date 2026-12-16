// O preparo das imagens antes do envio (#1375): as decisões, sem canvas (um canvas de mentira
// registra o que seria desenhado e codificado).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  FEW_COLORS,
  PrepareError,
  halvingSteps,
  hasExif,
  imageDimensions,
  initialDecision,
  isAnimatedGif,
  isLossless,
  needsWork,
  prepareBitmapImage,
  prepareImage,
  qualitySteps,
  renamed,
  targetSize,
} from "../src/markdown-editor/prepare.js";

const LIMITS = { maxSide: 2048, targetBytes: 1_500_000, types: ["image/png", "image/jpeg", "image/webp"] };

// ------------------------------------------------------------------ amostras de cabeçalhos

function png(width, height, { exif = false } = {}) {
  const bytes = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  const u32 = n => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];
  bytes.push(...u32(13), ...[0x49, 0x48, 0x44, 0x52], ...u32(width), ...u32(height), 8, 6, 0, 0, 0, 0, 0, 0, 0);
  if (exif) bytes.push(...u32(4), ...[0x65, 0x58, 0x49, 0x66], 1, 2, 3, 4, 0, 0, 0, 0);
  bytes.push(...u32(0), ...[0x49, 0x44, 0x41, 0x54], 0, 0, 0, 0);
  return new Uint8Array(bytes);
}

function jpeg(width, height, { exif = false } = {}) {
  const bytes = [0xff, 0xd8];
  if (exif) bytes.push(0xff, 0xe1, 0x00, 0x08, 0x45, 0x78, 0x69, 0x66, 0x00, 0x00);
  // APP1 de XMP não conta como EXIF.
  bytes.push(0xff, 0xe1, 0x00, 0x06, 0x68, 0x74, 0x74, 0x70);
  bytes.push(0xff, 0xc0, 0x00, 0x11, 0x08, height >> 8, height & 255, width >> 8, width & 255, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0);
  bytes.push(0xff, 0xda, 0x00, 0x02);
  return new Uint8Array(bytes);
}

function gif(frames) {
  const bytes = [0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 10, 0, 20, 0, 0, 0, 0];
  for (let i = 0; i < frames; i++) bytes.push(0x21, 0xf9, 0x04, 0, 0, 0, 0, 0x00, 0x2c, 0, 0, 0, 0, 10, 0, 20, 0, 0);
  bytes.push(0x3b);
  return new Uint8Array(bytes);
}

function webpX(width, height) {
  const bytes = new Uint8Array(30);
  bytes.set([0x52, 0x49, 0x46, 0x46, 0, 0, 0, 0, 0x57, 0x45, 0x42, 0x50, 0x56, 0x50, 0x38, 0x58, 10, 0, 0, 0]);
  const w = width - 1;
  const h = height - 1;
  bytes.set([w & 255, (w >> 8) & 255, (w >> 16) & 255, h & 255, (h >> 8) & 255, (h >> 16) & 255], 24);
  return bytes;
}

// ------------------------------------------------------------------ decisões puras

test("o maior lado desce até o limite, na proporção, e nunca amplia", () => {
  assert.deepEqual(targetSize(4032, 3024, 2048), { width: 2048, height: 1536 });
  assert.deepEqual(targetSize(3024, 4032, 2048), { width: 1536, height: 2048 });
  assert.deepEqual(targetSize(3840, 2160, 2048), { width: 2048, height: 1152 });
  assert.deepEqual(targetSize(800, 600, 2048), { width: 800, height: 600 });
  assert.deepEqual(targetSize(20000, 10, 2048), { width: 2048, height: 1 });
});

test("a redução vai em etapas de no máximo metade, terminando no alvo", () => {
  assert.deepEqual(halvingSteps({ width: 8000, height: 6000 }, { width: 2048, height: 1536 }), [
    { width: 4000, height: 3000 },
    { width: 2048, height: 1536 },
  ]);
  assert.deepEqual(halvingSteps({ width: 3000, height: 2000 }, { width: 2048, height: 1365 }), [{ width: 2048, height: 1365 }]);
  assert.deepEqual(halvingSteps({ width: 100, height: 100 }, { width: 100, height: 100 }), []);
  const steps = halvingSteps({ width: 20000, height: 20000 }, { width: 2048, height: 2048 });
  let previous = 20000;
  for (const step of steps) {
    assert.ok(step.width >= previous / 2 - 1, `${step.width} de ${previous}`);
    previous = step.width;
  }
  assert.deepEqual(steps.at(-1), { width: 2048, height: 2048 });
});

test("a qualidade desce de 0,85 até 0,7 em passos de 0,05", () => {
  assert.deepEqual(qualitySteps(), [0.85, 0.8, 0.75, 0.7]);
});

test("JPEG é foto; transparência ou poucas cores pedem compressão sem perda", () => {
  assert.equal(isLossless({ type: "image/jpeg", transparent: false, colors: 10 }), false);
  assert.equal(isLossless({ type: "image/png", transparent: true, colors: 100_000 }), true);
  assert.equal(isLossless({ type: "image/png", transparent: false, colors: FEW_COLORS }), true);
  assert.equal(isLossless({ type: "image/png", transparent: false, colors: FEW_COLORS + 1 }), false);
  assert.equal(isLossless({ type: "image/webp", transparent: false, colors: FEW_COLORS + 1 }), false);
});

test("as dimensões vêm do cabeçalho de PNG, JPEG, GIF e WebP", () => {
  assert.deepEqual(imageDimensions(png(3840, 2160), "image/png"), { width: 3840, height: 2160 });
  assert.deepEqual(imageDimensions(jpeg(4032, 3024, { exif: true }), "image/jpeg"), { width: 4032, height: 3024 });
  assert.deepEqual(imageDimensions(gif(1), "image/gif"), { width: 10, height: 20 });
  assert.deepEqual(imageDimensions(webpX(5000, 3000), "image/webp"), { width: 5000, height: 3000 });
  assert.equal(imageDimensions(new Uint8Array([0xff, 0xd8, 0xff, 0xda, 0, 2]), "image/jpeg"), null);
  assert.equal(imageDimensions(new Uint8Array([1, 2, 3]), "image/png"), null); // Corrompido.
});

test("só o EXIF (orientação, GPS) obriga a redesenhar uma imagem pequena", () => {
  assert.equal(hasExif(jpeg(100, 100, { exif: true }), "image/jpeg"), true);
  assert.equal(hasExif(jpeg(100, 100), "image/jpeg"), false); // Só XMP: o servidor tira.
  assert.equal(hasExif(png(10, 10, { exif: true }), "image/png"), true);
  assert.equal(hasExif(png(10, 10), "image/png"), false);
});

test("o GIF animado vai como está quando cabe, e é recusado quando não cabe", () => {
  assert.equal(isAnimatedGif(gif(2)), true);
  assert.equal(isAnimatedGif(gif(1)), false);
  assert.deepEqual(initialDecision({ type: "image/gif", size: 1000, bytes: gif(3) }, LIMITS), { action: "keep" });
  assert.deepEqual(initialDecision({ type: "image/gif", size: 5_000_000, bytes: gif(3) }, LIMITS), {
    action: "refuse",
    code: "animated_too_large",
  });
  assert.deepEqual(initialDecision({ type: "image/gif", size: 5_000_000, bytes: gif(1) }, LIMITS), { action: "decode" });
});

test("a imagem pequena, leve e sem EXIF não é tocada", () => {
  const small = { type: "image/png", size: 200_000, width: 1200, height: 800, bytes: png(1200, 800) };
  assert.equal(needsWork(small, LIMITS), false);
  assert.equal(needsWork({ ...small, width: 2049 }, LIMITS), true);
  assert.equal(needsWork({ ...small, size: 1_500_001 }, LIMITS), true);
  assert.equal(needsWork({ ...small, type: "image/jpeg", bytes: jpeg(1200, 800, { exif: true }) }, LIMITS), true);
});

test("o arquivo reduzido troca a extensão pelo novo tipo", () => {
  assert.equal(renamed("IMG_0001.HEIC.jpeg", "image/webp"), "IMG_0001.HEIC.webp");
  assert.equal(renamed("captura.png", "image/png"), "captura.png");
  assert.equal(renamed("", "image/jpeg"), "imagem.jpg");
});

// ------------------------------------------------------------------ o fluxo, com um canvas de mentira

function fakeCanvas({ transparent = false, colors = 100_000 } = {}) {
  const drawn = [];
  const make = (width, height) => ({
    width,
    height,
    getContext: () => ({
      drawImage: (...args) => drawn.push({ width, height, args: args.length }),
      getImageData: (_x, _y, w, h) => {
        const data = new Uint8ClampedArray(w * h * 4);
        for (let i = 0; i < w * h; i++) {
          const color = i % Math.max(1, colors);
          data.set([color & 255, (color >> 8) & 255, (color >> 16) & 255, transparent && i === 0 ? 0 : 255], i * 4);
        }
        return { data };
      },
    }),
  });
  return { make, drawn };
}

// Bytes por pixel de cada codificação, para o tamanho do resultado depender do formato e da qualidade.
function fakeEncoder({ webp = true, perPixel = { png: 1, webpLossless: 1.2, lossy: q => q * 0.4 } } = {}) {
  const calls = [];
  const encode = async (surface, type, quality) => {
    calls.push({ type, quality, width: surface.width, height: surface.height });
    const pixels = surface.width * surface.height;
    if (type === "image/webp" && !webp) return { type: "image/png", size: pixels * perPixel.png };
    if (type === "image/png") return { type, size: pixels * perPixel.png };
    if (type === "image/webp" && quality === 1) return { type, size: pixels * perPixel.webpLossless };
    return { type, size: Math.round(pixels * perPixel.lossy(quality)) };
  };
  return { encode, calls };
}

const bitmap = (width, height) => {
  const value = { width, height, closed: false, close: () => (value.closed = true) };
  return value;
};

test("uma foto grande vira WebP 0,85 de 2048 px, na orientação do arquivo", async () => {
  const photo = bitmap(4032, 3024);
  const { make, drawn } = fakeCanvas();
  const { encode, calls } = fakeEncoder();
  let options;
  const decode = async (_blob, opts) => ((options = opts), photo);
  const blob = { size: 6_000_000 };
  const result = await prepareBitmapImage({ blob, type: "image/jpeg", bytes: jpeg(4032, 3024, { exif: true }) }, LIMITS, { make, encode, decode });
  assert.equal(options.imageOrientation, "from-image");
  assert.deepEqual({ type: result.type, width: result.width, height: result.height }, { type: "image/webp", width: 2048, height: 1536 });
  assert.ok(result.blob.size <= LIMITS.targetBytes);
  assert.deepEqual(calls.map(c => [c.type, c.quality]), [["image/webp", 0.85]]);
  assert.ok(drawn.some(d => d.width === 2048 && d.height === 1536));
  assert.equal(photo.closed, true);
});

test("sem codificador WebP, a foto vai em JPEG", async () => {
  const { make } = fakeCanvas();
  const { encode, calls } = fakeEncoder({ webp: false });
  const result = await prepareBitmapImage({ blob: { size: 6_000_000 }, type: "image/jpeg", bytes: jpeg(4032, 3024) }, LIMITS, {
    make,
    encode,
    decode: async () => bitmap(4032, 3024),
  });
  assert.equal(result.type, "image/jpeg");
  assert.deepEqual(calls.map(c => c.type), ["image/webp", "image/jpeg"]);
});

test("uma captura de tela continua PNG depois de reduzida; vira WebP sem perda só se ficar menor", async () => {
  const { make } = fakeCanvas({ colors: 300 });
  const screenshot = { blob: { size: 3_200_000 }, type: "image/png", bytes: png(3840, 2160) };
  const options = { make, decode: async () => bitmap(3840, 2160) };
  const bigger = await prepareBitmapImage(screenshot, { ...LIMITS, targetBytes: 5_000_000 }, { ...options, encode: fakeEncoder().encode });
  assert.deepEqual({ type: bigger.type, width: bigger.width, height: bigger.height }, { type: "image/png", width: 2048, height: 1152 });
  const smaller = fakeEncoder({ perPixel: { png: 1, webpLossless: 0.5, lossy: q => q } });
  const result = await prepareBitmapImage(screenshot, { ...LIMITS, targetBytes: 5_000_000 }, { ...options, encode: smaller.encode });
  assert.equal(result.type, "image/webp");
  assert.deepEqual(smaller.calls.map(c => [c.type, c.quality]), [["image/png", undefined], ["image/webp", 1]]);
});

test("a transparência nunca vira JPEG", async () => {
  const { make } = fakeCanvas({ transparent: true });
  const { encode, calls } = fakeEncoder({ webp: false, perPixel: { png: 1, webpLossless: 1, lossy: () => 1 } });
  await assert.rejects(
    prepareBitmapImage({ blob: { size: 9_000_000 }, type: "image/png", bytes: png(4000, 4000) }, LIMITS, {
      make,
      encode,
      decode: async () => bitmap(4000, 4000),
    }),
    error => error instanceof PrepareError && error.code === "too_heavy",
  );
  assert.ok(!calls.some(c => c.type === "image/jpeg"));
});

test("acima do alvo a qualidade desce até 0,7; abaixo disso a imagem é recusada", async () => {
  const { make } = fakeCanvas();
  const job = { blob: { size: 9_000_000 }, type: "image/jpeg", bytes: jpeg(4032, 3024) };
  const pixels = 2048 * 1536;
  // Só cabe na qualidade 0,75.
  const steps = fakeEncoder({ perPixel: { png: 2, webpLossless: 2, lossy: q => (q > 0.76 ? 1 : 0.4) } });
  const result = await prepareBitmapImage(job, LIMITS, { make, encode: steps.encode, decode: async () => bitmap(4032, 3024) });
  assert.ok(result.blob.size <= LIMITS.targetBytes && result.blob.size === Math.round(pixels * 0.4));
  assert.deepEqual(steps.calls.map(c => c.quality), [0.85, 0.8, 0.75]);
  const never = fakeEncoder({ perPixel: { png: 2, webpLossless: 2, lossy: () => 1 } });
  await assert.rejects(
    prepareBitmapImage(job, LIMITS, { make, encode: never.encode, decode: async () => bitmap(4032, 3024) }),
    error => error.code === "too_heavy",
  );
  assert.deepEqual(never.calls.map(c => c.quality), [0.85, 0.8, 0.75, 0.7]);
});

test("só os tipos que o campo aceita são produzidos", async () => {
  const { make } = fakeCanvas();
  const { encode, calls } = fakeEncoder();
  const result = await prepareBitmapImage({ blob: { size: 6_000_000 }, type: "image/jpeg", bytes: jpeg(4032, 3024) }, { ...LIMITS, types: ["image/jpeg"] }, {
    make,
    encode,
    decode: async () => bitmap(4032, 3024),
  });
  assert.equal(result.type, "image/jpeg");
  assert.ok(!calls.some(c => c.type === "image/webp"));
});

test("arquivo corrompido ou grande demais para abrir é recusado sem envio", async () => {
  const { make } = fakeCanvas();
  const { encode } = fakeEncoder();
  const decode = async () => {
    throw new Error("InvalidStateError");
  };
  await assert.rejects(
    prepareBitmapImage({ blob: { size: 4_000_000 }, type: "image/png", bytes: png(20000, 20000) }, LIMITS, { make, encode, decode }),
    error => error.code === "unreadable",
  );
});

test("uma imagem pequena volta sem decodificação, e um GIF animado grande é recusado antes", async () => {
  const small = new File([png(800, 600)], "diagrama.png", { type: "image/png" });
  let reducing = false;
  assert.equal(await prepareImage(small, LIMITS, { onReducing: () => (reducing = true) }), small);
  assert.equal(reducing, false);
  const animated = new File([gif(3), new Uint8Array(LIMITS.targetBytes)], "anim.gif", { type: "image/gif" });
  await assert.rejects(prepareImage(animated, LIMITS), error => error.code === "animated_too_large");
  // Sem os limites do servidor, a imagem vai como está.
  const big = new File([png(9000, 9000)], "grande.png", { type: "image/png" });
  assert.equal(await prepareImage(big, { maxSide: 0, targetBytes: 0 }), big);
});

test("o WebP que não reproduz os pixels do PNG (com perda neste navegador) não substitui o PNG", async () => {
  const { make } = fakeCanvas({ colors: 300 });
  const smaller = fakeEncoder({ perPixel: { png: 1, webpLossless: 0.5, lossy: q => q } });
  const decode = async blob => {
    if (blob && blob.type === "image/webp") throw new Error("pixels diferentes");
    return bitmap(3840, 2160);
  };
  const result = await prepareBitmapImage({ blob: { size: 3_200_000 }, type: "image/png", bytes: png(3840, 2160) }, { ...LIMITS, targetBytes: 5_000_000 }, {
    make,
    encode: smaller.encode,
    decode,
  });
  assert.equal(result.type, "image/png");
});
