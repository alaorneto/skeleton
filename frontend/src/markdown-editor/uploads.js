// As imagens do texto formatado (#1374): escolher, colar ou soltar, enviar e citar.
//
// O editor envia cada arquivo de imagem por `fetch` `POST` (multipart, com o token CSRF do
// formulário) para a rota em `data-markdown-image-upload`; a resposta é dado (JSON) e o editor cita
// só o endereço devolvido. Imagens remotas dentro de HTML colado nunca são buscadas: só arquivos.
// Este módulo não toca no DOM do editor nem nos dois modos: posições e marcadores ficam em
// visual-uploads.js e source-mode.js.

const EXTENSION = /\.[a-z0-9]{1,5}$/i;
// Nomes que o sistema dá a uma captura ou a uma imagem colada: não descrevem nada.
const GENERIC = /^(image|imagem|img|blob|unnamed|untitled|sem[ -]?t[ií]tulo|screenshot|captura de tela|pasted[ -]image|clipboard)(\s*\(?\d*\)?)?$/i;
const MAX_ALT = 120;

/** O texto alternativo de partida: o nome do arquivo sem a extensão, ou `fallback` quando não diz nada. */
export function altFromFilename(name, fallback) {
  const base = String(name || "")
    .replace(EXTENSION, "")
    .replace(/[_]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_ALT)
    .trim();
  return !base || GENERIC.test(base) || /^\d[\d\s_-]*$/.test(base) ? fallback : base;
}

/** Os arquivos de imagem de uma lista (área de transferência, soltar, escolha), na ordem, e os recusados. */
export function imageFiles(list, accepted) {
  const allowed = new Set(accepted);
  const files = [];
  const refused = [];
  for (const file of Array.from(list || [])) {
    if (!file || typeof file.type !== "string") continue;
    if (allowed.has(file.type)) files.push(file);
    else if (file.type.startsWith("image/") || !file.type) refused.push(file);
  }
  return { files, refused };
}

/** O token CSRF do formulário do campo, ou o do cookie quando o formulário não o tem. */
export function csrfToken(form, cookie = typeof document === "undefined" ? "" : document.cookie) {
  const input = form && form.querySelector('input[name="csrfmiddlewaretoken"]');
  if (input && input.value) return input.value;
  const match = /(?:^|;\s*)csrftoken=([^;]+)/.exec(cookie || "");
  return match ? decodeURIComponent(match[1]) : "";
}

/** O que o editor sabe para enviar imagens, dos atributos do textarea; `null` quando o campo não envia. */
export function uploadTarget(dataset) {
  if (!dataset || !dataset.markdownImageUpload) return null;
  const types = (dataset.markdownImageTypes || "image/png image/jpeg image/webp").split(/\s+/).filter(Boolean);
  return {
    url: dataset.markdownImageUpload,
    table: dataset.markdownImageTable || "",
    field: dataset.markdownImageField || "",
    record: dataset.markdownImageRecord || "",
    draft: dataset.markdownImageDraft || "",
    types,
    // A redução no navegador (#1375); sem os dois números, a imagem vai como está.
    limits: {
      maxSide: Number(dataset.markdownImageMaxSide) || 0,
      targetBytes: Number(dataset.markdownImageTargetBytes) || 0,
      types,
    },
  };
}

export class UploadError extends Error {}

/** Envia um arquivo; devolve `{url, width, height}` ou lança `UploadError` com a mensagem do servidor. */
export async function sendImage(file, target, { csrf, fallback, fetchImpl = globalThis.fetch } = {}) {
  const body = new FormData();
  body.append("file", file, file.name || "imagem");
  body.append("table", target.table);
  body.append("field", target.field);
  if (target.record) body.append("record", target.record);
  else if (target.draft) body.append("draft", target.draft);
  let response;
  try {
    response = await fetchImpl(target.url, {
      method: "POST",
      body,
      credentials: "same-origin",
      headers: { "X-CSRFToken": csrf || "", Accept: "application/json" },
    });
  } catch {
    throw new UploadError(fallback);
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) throw new UploadError((data && data.error && data.error.message) || fallback);
  if (!data || typeof data.url !== "string") throw new UploadError(fallback);
  return { url: data.url, width: data.width, height: data.height };
}

/**
 * As imagens de um mesmo colar, soltar ou escolha entram no texto na ordem em que vieram, mesmo
 * que os envios terminem fora de ordem: cada uma espera a anterior entrar (ou falhar).
 */
export class UploadQueue {
  constructor(onChange = () => {}) {
    this.pending = 0;
    this.tail = Promise.resolve();
    this.onChange = onChange;
  }

  /** `work()` começa já; `settle(result, error)` roda em ordem, depois do da imagem anterior. */
  add(work, settle) {
    this.pending += 1;
    this.onChange(this.pending);
    const running = Promise.resolve().then(work);
    running.catch(() => {}); // A recusa é tratada em ordem, por `settle`.
    const done = this.tail.then(() =>
      running.then(
        result => settle(result, null),
        error => settle(null, error),
      ),
    );
    this.tail = done.catch(() => {}).then(() => {
      this.pending -= 1;
      this.onChange(this.pending);
    });
    return this.tail;
  }
}

// Os sinais do dialeto que mudariam a leitura do texto alternativo.
const ALT_SPECIAL = /([\\[\]*_`<>~+])/g;

/** `![alt](url)` com o texto alternativo escapado como o servidor o lê. */
export function imageMarkdown(alt, url) {
  return `![${String(alt).replace(/\s+/g, " ").trim().replace(ALT_SPECIAL, "\\$1")}](${url})`;
}

/** O texto alternativo de volta, sem os escapes. */
export function unescapeAlt(text) {
  return String(text).replace(/\\(.)/g, "$1");
}

const SOURCE_IMAGE = /!\[((?:\\.|[^\]\\])*)\]\(([^()\s]+)\)/g;

/** A imagem `![alt](src)` sob o cursor numa linha do modo Markdown: o trecho do texto alternativo e ele. */
export function imageInLine(text, offset) {
  for (const match of text.matchAll(SOURCE_IMAGE)) {
    const start = match.index;
    const end = start + match[0].length;
    if (offset < start || offset > end) continue;
    return {
      from: start,
      to: end,
      altFrom: start + 2,
      altTo: start + 2 + match[1].length,
      alt: unescapeAlt(match[1]),
      src: match[2],
    };
  }
  return null;
}
