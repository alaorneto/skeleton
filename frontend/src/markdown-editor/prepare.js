// O preparo das imagens antes do envio (#1375): reduzir e comprimir no navegador.
//
// Uma foto de celular (4000 px, 3 a 8 MB) ou uma captura de tela 4K não vai como está: o maior lado
// desce até `maxSide` (padrão 2048 px) em etapas de no máximo metade, e o arquivo até `targetBytes`
// (padrão 1,5 MB). Fotos viram WebP 0,85 (JPEG onde o navegador não codifica WebP); capturas e
// diagramas (transparência ou poucas cores) continuam PNG, que não borra texto, e viram WebP sem
// perda só se ficar menor. Acima do alvo, a qualidade desce até 0,7; abaixo disso a imagem é
// recusada. Um GIF animado vai como está ou é recusado: redesenhá-lo perderia a animação.
//
// As decisões são funções puras (testadas sem canvas). `prepareBitmapImage` faz o trabalho com
// `createImageBitmap` (orientação EXIF aplicada) e um canvas: `OffscreenCanvas` no worker
// (markdown_editor-image-worker.js) ou o canvas da página quando não há worker. A recodificação
// descarta os metadados (GPS, câmera); o servidor os remove de novo (#1372) e continua sendo quem
// decide os limites.

export const PHOTO_QUALITY = 0.85;
export const MIN_QUALITY = 0.7;
export const QUALITY_STEP = 0.05;
// Até quantas cores uma amostra pode ter para a imagem ser tratada como captura ou diagrama.
export const FEW_COLORS = 4096;
const SAMPLE_SIDE = 128;

export class PrepareError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

/** O tamanho final: o maior lado em até `maxSide`, na proporção, sem nunca ampliar. */
export function targetSize(width, height, maxSide) {
  const longest = Math.max(width, height);
  if (!maxSide || longest <= maxSide) return { width, height };
  const scale = maxSide / longest;
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

/** As etapas da redução: cada uma no máximo pela metade, a última exatamente no alvo. */
export function halvingSteps(from, to) {
  const steps = [];
  let { width, height } = from;
  while (width / 2 > to.width && height / 2 > to.height) {
    width = Math.round(width / 2);
    height = Math.round(height / 2);
    steps.push({ width, height });
  }
  if (width !== to.width || height !== to.height) steps.push({ ...to });
  return steps;
}

/** As qualidades a tentar, da inicial até a mínima. */
export function qualitySteps(start = PHOTO_QUALITY, min = MIN_QUALITY, step = QUALITY_STEP) {
  const steps = [];
  for (let quality = start; quality >= min - 1e-9; quality -= step) steps.push(Math.round(quality * 100) / 100);
  return steps;
}

/** Foto (com perda) ou captura/diagrama (sem perda): JPEG é sempre foto; transparência ou poucas cores, não. */
export function isLossless({ type, transparent, colors }) {
  if (type === "image/jpeg") return false;
  return Boolean(transparent) || colors <= FEW_COLORS;
}

/** Um GIF com mais de um quadro (dois blocos de imagem). */
export function isAnimatedGif(bytes) {
  if (!(bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46)) return false;
  let frames = 0;
  // Conta os separadores de imagem logo depois de um bloco de controle gráfico (21 F9 04 … 00 2C).
  for (let i = 0; i + 9 < bytes.length; i++) {
    if (bytes[i] === 0x21 && bytes[i + 1] === 0xf9 && bytes[i + 2] === 0x04 && bytes[i + 7] === 0x00 && bytes[i + 8] === 0x2c) {
      frames += 1;
      if (frames > 1) return true;
    }
  }
  return false;
}

/**
 * Se o arquivo traz EXIF (JPEG APP1, PNG eXIf, WebP EXIF): a orientação e o GPS da foto. Uma imagem
 * com EXIF é sempre redesenhada, para a orientação ficar nos pixels (o servidor remove o EXIF, #1372).
 * Os outros metadados (textos de PNG, XMP, comentários) o servidor remove sem mudar a imagem.
 */
export function hasExif(bytes, type) {
  if (type === "image/jpeg") {
    let i = 2;
    while (i + 4 < bytes.length && bytes[i] === 0xff) {
      const marker = bytes[i + 1];
      if (marker === 0xda || marker === 0xd9) break; // Começo dos dados da imagem.
      const length = (bytes[i + 2] << 8) | bytes[i + 3];
      if (marker === 0xe1 && String.fromCharCode(...bytes.subarray(i + 4, i + 8)) === "Exif") return true;
      i += 2 + length;
    }
    return false;
  }
  if (type === "image/png") {
    let i = 8;
    while (i + 8 <= bytes.length) {
      const length = ((bytes[i] << 24) | (bytes[i + 1] << 16) | (bytes[i + 2] << 8) | bytes[i + 3]) >>> 0;
      const name = String.fromCharCode(bytes[i + 4], bytes[i + 5], bytes[i + 6], bytes[i + 7]);
      if (name === "eXIf") return true;
      if (name === "IDAT" || name === "IEND") return false;
      i += 12 + length;
    }
    return false;
  }
  if (type === "image/webp") {
    let i = 12;
    while (i + 8 <= bytes.length) {
      const name = String.fromCharCode(bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]);
      const length = (bytes[i + 4] | (bytes[i + 5] << 8) | (bytes[i + 6] << 16) | (bytes[i + 7] << 24)) >>> 0;
      if (name === "EXIF") return true;
      i += 8 + length + (length % 2);
    }
    return false;
  }
  return false;
}

/**
 * O que fazer com um arquivo antes de decodificá-lo: `"keep"` (vai como está), `"refuse"` (com o
 * código) ou `"decode"` (abrir e decidir pelas dimensões e pelas cores).
 */
export function initialDecision({ type, size, bytes }, limits) {
  if (type === "image/gif" && isAnimatedGif(bytes)) {
    return size <= limits.targetBytes ? { action: "keep" } : { action: "refuse", code: "animated_too_large" };
  }
  return { action: "decode" };
}

function u16be(bytes, i) {
  return (bytes[i] << 8) | bytes[i + 1];
}

function u32be(bytes, i) {
  return ((bytes[i] << 24) | (bytes[i + 1] << 16) | (bytes[i + 2] << 8) | bytes[i + 3]) >>> 0;
}

/** As dimensões lidas do cabeçalho (PNG, GIF, JPEG, WebP), sem decodificar; `null` quando não dá. */
export function imageDimensions(bytes, type) {
  if (type === "image/png" && bytes.length >= 24) return { width: u32be(bytes, 16), height: u32be(bytes, 20) };
  if (type === "image/gif" && bytes.length >= 10) return { width: bytes[6] | (bytes[7] << 8), height: bytes[8] | (bytes[9] << 8) };
  if (type === "image/jpeg") {
    let i = 2;
    while (i + 9 < bytes.length && bytes[i] === 0xff) {
      const marker = bytes[i + 1];
      // SOF0..SOF15, menos DHT (C4), JPG (C8) e DAC (CC).
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
        return { width: u16be(bytes, i + 7), height: u16be(bytes, i + 5) };
      }
      if (marker === 0xda) return null;
      i += 2 + u16be(bytes, i + 2);
    }
    return null;
  }
  if (type === "image/webp" && bytes.length >= 30) {
    const chunk = String.fromCharCode(bytes[12], bytes[13], bytes[14], bytes[15]);
    if (chunk === "VP8X") {
      return { width: 1 + (bytes[24] | (bytes[25] << 8) | (bytes[26] << 16)), height: 1 + (bytes[27] | (bytes[28] << 8) | (bytes[29] << 16)) };
    }
    if (chunk === "VP8 ") return { width: (bytes[26] | (bytes[27] << 8)) & 0x3fff, height: (bytes[28] | (bytes[29] << 8)) & 0x3fff };
    if (chunk === "VP8L") {
      const b = bytes.subarray(21, 25);
      return { width: 1 + (((b[1] & 0x3f) << 8) | b[0]), height: 1 + (((b[3] & 0x0f) << 10) | (b[2] << 2) | ((b[1] & 0xc0) >> 6)) };
    }
  }
  return null;
}

/** Depois de saber as dimensões: vai como está quando é pequena, leve e sem EXIF. */
export function needsWork({ type, size, width, height, bytes }, limits) {
  if (Math.max(width, height) > limits.maxSide) return true;
  if (size > limits.targetBytes) return true;
  return hasExif(bytes, type);
}

/** O nome do arquivo com a extensão do novo tipo. */
export function renamed(name, type) {
  const extension = { "image/webp": ".webp", "image/jpeg": ".jpg", "image/png": ".png" }[type] || "";
  const base = String(name || "imagem").replace(/\.[a-z0-9]{1,5}$/i, "") || "imagem";
  return base + extension;
}

// ---------------------------------------------------------------- o trabalho com canvas

function canvas(width, height, make) {
  const surface = make(width, height);
  const context = surface.getContext("2d", { alpha: true });
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = "high";
  return { surface, context };
}

function sample(bitmap, make) {
  const scale = Math.min(1, SAMPLE_SIDE / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(1, Math.round(bitmap.width * scale));
  const height = Math.max(1, Math.round(bitmap.height * scale));
  const { context } = canvas(width, height, make);
  context.drawImage(bitmap, 0, 0, width, height);
  const data = context.getImageData(0, 0, width, height).data;
  let transparent = false;
  const colors = new Set();
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 255) transparent = true;
    if (colors.size <= FEW_COLORS) colors.add((data[i] << 16) | (data[i + 1] << 8) | data[i + 2]);
  }
  return { transparent, colors: colors.size };
}

function resize(bitmap, to, make) {
  let source = bitmap;
  let current = { width: bitmap.width, height: bitmap.height };
  for (const step of halvingSteps(current, to)) {
    const { surface, context } = canvas(step.width, step.height, make);
    context.drawImage(source, 0, 0, current.width, current.height, 0, 0, step.width, step.height);
    source = surface;
    current = step;
  }
  if (source === bitmap) {
    const { surface, context } = canvas(to.width, to.height, make);
    context.drawImage(bitmap, 0, 0);
    source = surface;
  }
  return source;
}

// Quanto um canal pode variar e a imagem ainda contar como igual (arredondamento do alfa).
const LOSSLESS_TOLERANCE = 2;

/** Se `blob`, decodificado, tem os mesmos pixels de `surface`: o WebP "sem perda" só vale se for mesmo. */
async function samePixels(surface, blob, make, decode) {
  let bitmap;
  try {
    bitmap = await decode(blob);
  } catch {
    return false;
  }
  try {
    const { width, height } = surface;
    const { context } = canvas(width, height, make);
    context.drawImage(bitmap, 0, 0);
    const got = context.getImageData(0, 0, width, height).data;
    const want = surface.getContext("2d").getImageData(0, 0, width, height).data;
    if (got.length !== want.length) return false;
    for (let i = 0; i < got.length; i++) if (Math.abs(got[i] - want[i]) > LOSSLESS_TOLERANCE) return false;
    return true;
  } finally {
    if (bitmap.close) bitmap.close();
  }
}

/**
 * Prepara a imagem de `blob` (já lida em `bytes`): devolve `{blob, type, width, height}` ou
 * `{keep: true}`; lança `PrepareError` com o código da recusa. `make(w, h)` cria o canvas e
 * `encode(canvas, type, quality)` devolve o Blob codificado.
 */
export async function prepareBitmapImage({ blob, type, bytes }, limits, { make, encode, decode = globalThis.createImageBitmap }) {
  const first = initialDecision({ type, size: blob.size, bytes }, limits);
  if (first.action === "keep") return { keep: true };
  if (first.action === "refuse") throw new PrepareError(first.code);
  let bitmap;
  try {
    bitmap = await decode(blob, { imageOrientation: "from-image" });
  } catch {
    throw new PrepareError("unreadable");
  }
  try {
    if (!needsWork({ type, size: blob.size, width: bitmap.width, height: bitmap.height, bytes }, limits)) return { keep: true };
    const size = targetSize(bitmap.width, bitmap.height, limits.maxSide);
    const { transparent, colors } = sample(bitmap, make);
    const surface = resize(bitmap, size, make);
    const result = encoded => ({ blob: encoded, type: encoded.type, ...size });
    // Só os tipos que o campo aceita (AttachmentPolicy.image_types).
    const allowed = new Set(limits.types && limits.types.length ? limits.types : ["image/png", "image/jpeg", "image/webp"]);
    const webpOf = async quality => {
      if (!allowed.has("image/webp")) return null;
      const encoded = await encode(surface, "image/webp", quality);
      return encoded.type === "image/webp" ? encoded : null; // Sem codificador WebP o navegador devolve PNG.
    };
    if (isLossless({ type, transparent, colors })) {
      // Captura ou diagrama: PNG, ou WebP sem perda quando fica menor. O Chromium codifica a
      // qualidade 1 sem perda; noutro navegador ela pode ter perda, e então o PNG fica.
      let best = allowed.has("image/png") ? await encode(surface, "image/png") : null;
      const webp = await webpOf(1);
      if (webp && (!best || webp.size < best.size) && (await samePixels(surface, webp, make, decode))) best = webp;
      if (best && best.size <= limits.targetBytes) return result(best);
    }
    for (const quality of qualitySteps()) {
      let encoded = await webpOf(quality);
      // Sem WebP, JPEG: só para imagem sem transparência.
      if (!encoded && !transparent && allowed.has("image/jpeg")) encoded = await encode(surface, "image/jpeg", quality);
      if (!encoded) break;
      if (encoded.size <= limits.targetBytes) return result(encoded);
    }
    throw new PrepareError("too_heavy");
  } finally {
    if (bitmap.close) bitmap.close();
  }
}

// ---------------------------------------------------------------- na página

const REDUCIBLE = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);

function pageCanvas(width, height) {
  const surface = document.createElement("canvas");
  surface.width = width;
  surface.height = height;
  return surface;
}

function pageEncode(surface, type, quality) {
  return new Promise((resolve, reject) => surface.toBlob(blob => (blob ? resolve(blob) : reject(new PrepareError("unreadable"))), type, quality));
}

let worker = null;
let workerBroken = false;
let sequence = 0;
const waiting = new Map();

function startWorker(url) {
  if (worker || workerBroken || !url) return worker;
  if (typeof Worker === "undefined" || typeof OffscreenCanvas === "undefined" || !OffscreenCanvas.prototype.convertToBlob) return null;
  try {
    worker = new Worker(url);
  } catch {
    workerBroken = true;
    return null;
  }
  worker.onmessage = ({ data }) => {
    const pending = waiting.get(data.id);
    if (!pending) return;
    waiting.delete(data.id);
    if (data.error === "worker_unavailable") pending.fallback();
    else if (data.error) pending.reject(new PrepareError(data.error));
    else pending.resolve(data.result);
  };
  worker.onerror = event => {
    // O worker não carregou (rede, política): quem esperava faz o trabalho na página.
    if (event && event.preventDefault) event.preventDefault();
    workerBroken = true;
    worker = null;
    for (const pending of waiting.values()) pending.fallback();
    waiting.clear();
  };
  return worker;
}

function onPage(job, limits) {
  return prepareBitmapImage(job, limits, { make: pageCanvas, encode: pageEncode });
}

function inWorker(job, limits, url) {
  const running = startWorker(url);
  if (!running) return onPage(job, limits);
  return new Promise((resolve, reject) => {
    const id = (sequence += 1);
    waiting.set(id, { resolve, reject, fallback: () => onPage(job, limits).then(resolve, reject) });
    running.postMessage({ id, blob: job.blob, type: job.type, limits });
  });
}

/**
 * O arquivo pronto para o envio: o mesmo `file` quando já cabe, ou um novo `File` reduzido.
 * `onReducing()` avisa quando a imagem vai mesmo ser recodificada. Lança `PrepareError`.
 */
export async function prepareImage(file, limits, { onReducing = () => {}, workerUrl = null } = {}) {
  if (!limits || !limits.maxSide || !limits.targetBytes || !REDUCIBLE.has(file.type)) return file;
  const bytes = new Uint8Array(await file.arrayBuffer());
  const job = { blob: file, type: file.type, bytes };
  const first = initialDecision({ type: file.type, size: file.size, bytes }, limits);
  if (first.action === "keep") return file;
  if (first.action === "refuse") throw new PrepareError(first.code);
  const dimensions = imageDimensions(bytes, file.type);
  if (dimensions && !needsWork({ type: file.type, size: file.size, bytes, ...dimensions }, limits)) return file;
  onReducing();
  const result = await inWorker(job, limits, workerUrl);
  if (result.keep) return file;
  return new File([result.blob], renamed(file.name, result.type), { type: result.type });
}
