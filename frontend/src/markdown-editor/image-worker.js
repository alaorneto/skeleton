// O worker do preparo das imagens (#1375): reduz e codifica fora da página, num OffscreenCanvas,
// para a digitação não travar. É um asset gerado por frontend/ (markdown_editor-image-worker.js),
// servido da mesma origem: sem blob: de script nem CDN, e a CSP (script-src 'self') não muda.
import { prepareBitmapImage } from "./prepare.js";

self.onmessage = async ({ data }) => {
  const { id, blob, type, limits } = data;
  if (typeof OffscreenCanvas === "undefined" || typeof createImageBitmap === "undefined") {
    self.postMessage({ id, error: "worker_unavailable" });
    return;
  }
  try {
    const bytes = new Uint8Array(await blob.arrayBuffer());
    const result = await prepareBitmapImage({ blob, type, bytes }, limits, {
      make: (width, height) => new OffscreenCanvas(width, height),
      encode: (surface, encoding, quality) => surface.convertToBlob({ type: encoding, quality }),
    });
    self.postMessage({ id, result });
  } catch (error) {
    self.postMessage({ id, error: (error && error.code) || "unreadable" });
  }
};
