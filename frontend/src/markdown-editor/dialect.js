// O dialeto fechado do texto formatado (#824), igual a skeleton/common/markdown.py.
//
// O servidor renderiza com markdown-it-py; o editor lê e escreve com markdown-it, o mesmo
// analisador. As duas configurações precisam ficar iguais: tests/fixtures/markdown/corpus.json
// é conferido pelos dois lados (tests/unit/test_markdown.py e frontend/tests/dialect.test.mjs).
import MarkdownIt from "markdown-it";

// A ordem é a da faixa de opções. FEATURES é o conjunto padrão; um recurso opcional (imagem,
// #1371) só existe no campo que o declara.
export const FEATURES = Object.freeze(["emphasis", "underline", "strike", "code", "heading", "lists", "quote", "link"]);
export const OPTIONAL_FEATURES = Object.freeze(["image"]);
export const ALL_FEATURES = Object.freeze([...FEATURES, ...OPTIONAL_FEATURES]);
// O único endereço de uma imagem do texto: o caminho da rota da organização, igual a
// INLINE_IMAGE_PATH de skeleton/common/links.py.
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
export const INLINE_IMAGE_PATH = new RegExp(`^/o/(${UUID})/images/(${UUID})/$`);
// Uma imagem do texto de um template de documento (#1392), igual a TEMPLATE_IMAGE_PATH.
export const TEMPLATE_IMAGE_PATH = new RegExp(`^/o/(${UUID})/documents/images/(${UUID})/$`);
// Uma imagem de um modelo de documento trazido por uma app (#1393), igual a MODEL_IMAGE_PATH.
export const MODEL_IMAGE_PATH = new RegExp(
  `^/o/(${UUID})/documents/models/([a-z0-9][a-z0-9._-]{0,119})/images/([a-z0-9][a-z0-9-]{0,39})/$`
);
const IMAGE_ATTRIBUTES = [["loading", "lazy"], ["decoding", "async"]];
const ASSET = /^skeleton-asset:[a-z0-9-]{1,64}$/;
export const MAX_HEADING_LEVEL = 3;
export const LINK_REL = "nofollow noopener noreferrer";

const MAX_NESTING = 20;
const FEATURE_RULES = {
  emphasis: ["emphasis"],
  underline: ["underline"],
  strike: ["strikethrough"],
  code: ["backticks"],
  heading: ["heading"],
  lists: ["list"],
  quote: ["blockquote"],
  link: ["link"],
  image: ["image"],
};
// Sempre ligadas: parágrafos, texto, quebras de linha, escapes com \ e entidades.
const BASE_RULES = ["paragraph", "text", "newline", "escape", "entity"];
const PLUS = 0x2b;

/** A lista canônica (na ordem de ALL_FEATURES); `null`/`undefined` é FEATURES (sem imagem). */
export function validateFeatures(features) {
  if (features == null) return [...FEATURES];
  if (typeof features === "string") throw new Error("Markdown features must be a sequence of names, not a string.");
  const names = [...features];
  const unknown = names.filter(name => !ALL_FEATURES.includes(name));
  if (unknown.length) throw new Error(`Unknown Markdown feature: ${[...new Set(unknown)].sort().join(", ")}.`);
  if (new Set(names).size !== names.length) throw new Error("Repeated Markdown feature.");
  return ALL_FEATURES.filter(name => names.includes(name));
}

/** `[organização, imagem]` quando `url` é exatamente `/o/<uuid>/images/<uuid>/`; senão `null`. */
export function inlineImageRef(url) {
  const match = typeof url === "string" ? INLINE_IMAGE_PATH.exec(url) : null;
  return match ? [match[1], match[2]] : null;
}

/** `[organização, imagem]` quando `url` é exatamente `/o/<uuid>/documents/images/<uuid>/`; senão `null`. */
export function templateImageRef(url) {
  const match = typeof url === "string" ? TEMPLATE_IMAGE_PATH.exec(url) : null;
  return match ? [match[1], match[2]] : null;
}

/** `[organização, modelo, imagem]` quando `url` é exatamente a rota de uma imagem de modelo; senão `null`. */
export function modelImageRef(url) {
  const match = typeof url === "string" ? MODEL_IMAGE_PATH.exec(url) : null;
  return match ? [match[1], match[2], match[3]] : null;
}

/** As imagens de uma organização (de registro, de template ou de modelo), no próprio caminho; outra origem é recusada. */
export function organizationImages(organizationId) {
  return src => {
    const ref = inlineImageRef(src) || templateImageRef(src) || modelImageRef(src);
    return ref && ref[0] === organizationId ? src : null;
  };
}

/** Caminho da mesma origem (`/…`, sem `//`, barra invertida nem caractere de controle). */
function isLocalPath(url) {
  return typeof url === "string" && url.startsWith("/") && !url.startsWith("//") && !/[\u0000-\u001f\u007f\\]/.test(url);
}

/** `https://` com host, ou caminho local (`/…`, nunca `//` nem barra invertida). */
export function isAllowedLink(url) {
  if (typeof url !== "string" || /[\u0000-\u001f\\]/.test(url)) return false;
  if (url.startsWith("/")) return !url.startsWith("//");
  if (url.slice(0, 8).toLowerCase() !== "https://") return false;
  try {
    return Boolean(new URL(url).hostname);
  } catch {
    return false;
  }
}

const parsers = new Map();

/** O markdown-it do dialeto com só os recursos pedidos (instâncias reaproveitadas). */
export function createMarkdownIt(features) {
  const canonical = validateFeatures(features);
  const key = canonical.join(",");
  if (parsers.has(key)) return parsers.get(key);
  const md = new MarkdownIt("zero", { html: false, xhtmlOut: false, breaks: true, linkify: false });
  md.options.maxNesting = MAX_NESTING;
  md.inline.ruler.before("emphasis", "underline", underlineTokenize);
  md.inline.ruler2.before("emphasis", "underline", underlinePostProcess);
  md.core.ruler.push("skeleton_dialect", dialectCoreRule);
  md.validateLink = isAllowedLink;
  md.disable("underline"); // Uma regra nova começa ligada; só o recurso a liga.
  md.enable([...BASE_RULES, ...canonical.flatMap(name => FEATURE_RULES[name])]);
  parsers.set(key, md);
  return md;
}

/** O HTML do servidor, para conferir o corpus (o editor não usa o HTML). */
export function renderHtml(text, features, { imageSrc = null } = {}) {
  return createMarkdownIt(features).render(text, { skeletonImageSrc: imageSrc });
}

function dialectCoreRule(state) {
  const rendering = Object.prototype.hasOwnProperty.call(state.env || {}, "skeletonImageSrc");
  const imageSrc = rendering ? state.env.skeletonImageSrc : null;
  for (const token of state.tokens) {
    if ((token.type === "heading_open" || token.type === "heading_close") && Number(token.tag.slice(1)) > MAX_HEADING_LEVEL) {
      token.tag = `h${MAX_HEADING_LEVEL}`;
    }
    if (token.type === "inline" && token.children) {
      token.children = filterLinks(token.children);
      if (rendering) token.children = token.children.map(child => decideImage(state, child, imageSrc));
    }
  }
}

/** Um destino de link do dialeto: nunca a rota de imagens, citada só como imagem. */
export function isAllowedLinkTarget(url) {
  return (
    isAllowedLink(url) && inlineImageRef(url) === null && templateImageRef(url) === null && modelImageRef(url) === null
  );
}

/** O texto alternativo de uma imagem, sem marcadores, como o `alt` desenhado. */
export function altText(image) {
  let text = "";
  for (const child of image.children || []) {
    if (child.type === "text" || child.type === "code_inline") text += child.content;
    else if (child.type === "image") text += altText(child);
    else if (child.type === "softbreak" || child.type === "hardbreak") text += " ";
  }
  return text;
}

function decideImage(state, child, imageSrc) {
  if (child.type !== "image") return child;
  const drawn = imageSrc ? imageSrc(child.attrGet("src") || "") : null;
  if (typeof drawn !== "string" || !(isLocalPath(drawn) || ASSET.test(drawn))) {
    const text = new state.Token("text", "", 0);
    text.content = altText(child);
    return text;
  }
  child.attrs = [["src", drawn], ["alt", ""], ...IMAGE_ATTRIBUTES];
  return child;
}

function filterLinks(children) {
  const kept = [];
  const refused = [];
  for (const child of children) {
    if (child.type === "link_open") {
      const allowed = isAllowedLinkTarget(child.attrGet("href") || "");
      refused.push(!allowed);
      if (!allowed) continue;
      child.attrSet("rel", LINK_REL);
    } else if (child.type === "link_close") {
      if (refused.pop()) continue;
    }
    kept.push(child);
  }
  return kept;
}

// ++sublinhado++: as regras de delimitador da ênfase do CommonMark, como no markdown-it-ins,
// mas renderizado como <u> (a mesma regra está em skeleton/common/markdown.py).
function underlineTokenize(state, silent) {
  const start = state.pos;
  if (silent || state.src.charCodeAt(start) !== PLUS) return false;
  const scanned = state.scanDelims(start, true);
  let length = scanned.length;
  if (length < 2) return false;
  if (length % 2) {
    const token = state.push("text", "", 0);
    token.content = "+";
    length -= 1;
  }
  for (let i = 0; i < length; i += 2) {
    const token = state.push("text", "", 0);
    token.content = "++";
    state.delimiters.push({
      marker: PLUS,
      length: 0,
      token: state.tokens.length - 1,
      end: -1,
      open: scanned.can_open,
      close: scanned.can_close,
    });
  }
  state.pos += scanned.length;
  return true;
}

function underlinePairs(state, delimiters) {
  const loneMarkers = [];
  for (const start of delimiters) {
    if (start.marker !== PLUS || start.end === -1) continue;
    const end = delimiters[start.end];
    for (const [index, type, nesting] of [[start.token, "u_open", 1], [end.token, "u_close", -1]]) {
      const token = state.tokens[index];
      token.type = type;
      token.tag = "u";
      token.nesting = nesting;
      token.markup = "++";
      token.content = "";
    }
    const previous = state.tokens[end.token - 1];
    if (previous.type === "text" && previous.content === "+") loneMarkers.push(end.token - 1);
  }
  // Uma sequência ímpar vira "+" + "++" + "++": o marcador solto vai para depois dos fechamentos.
  while (loneMarkers.length) {
    const index = loneMarkers.pop();
    let target = index + 1;
    while (target < state.tokens.length && state.tokens[target].type === "u_close") target += 1;
    target -= 1;
    if (index !== target) [state.tokens[index], state.tokens[target]] = [state.tokens[target], state.tokens[index]];
  }
}

function underlinePostProcess(state) {
  underlinePairs(state, state.delimiters);
  for (const meta of state.tokens_meta) {
    if (meta && meta.delimiters) underlinePairs(state, meta.delimiters);
  }
}
