// O modo Markdown (#825): CodeMirror 6 com os marcadores à vista, já formatados.
//
// O realce usa classes (`tok-*`, estilizadas em frontend/src/site.css), nunca estilo injetado:
// em `**texto**` os marcadores e o texto recebem `tok-strong`, e os marcadores também `tok-mark`
// (esmaecidos). O analisador do realce só reconhece os recursos do campo, como o do servidor.
import { history, historyKeymap, defaultKeymap } from "@codemirror/commands";
import { Language, defineLanguageFacet, syntaxHighlighting } from "@codemirror/language";
import { Compartment, EditorSelection, EditorState, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, WidgetType, keymap } from "@codemirror/view";
import { Tag, tagHighlighter, tags } from "@lezer/highlight";
import { Strikethrough, parser as commonmark } from "@lezer/markdown";

// Um só import() dinâmico traz o editor e os comandos do modo Markdown.
export * from "./source-commands.js";

export const underlineTag = Tag.define();
const PUNCTUATION = /[\p{S}\p{P}]/u;
const PLUS = 43;
const UnderlineDelimiter = { resolve: "Underline", mark: "UnderlineMark" };
const Underline = {
  defineNodes: [
    { name: "Underline", style: { "Underline/...": underlineTag } },
    { name: "UnderlineMark", style: tags.processingInstruction },
  ],
  parseInline: [
    {
      name: "Underline",
      parse(cx, next, pos) {
        if (next !== PLUS || cx.char(pos + 1) !== PLUS) return -1;
        const before = cx.slice(pos - 1, pos);
        const after = cx.slice(pos + 2, pos + 3);
        const spaceBefore = /\s|^$/.test(before);
        const spaceAfter = /\s|^$/.test(after);
        const punctuationBefore = PUNCTUATION.test(before);
        const punctuationAfter = PUNCTUATION.test(after);
        return cx.addDelimiter(
          UnderlineDelimiter,
          pos,
          pos + 2,
          !spaceAfter && (!punctuationAfter || spaceBefore || punctuationBefore),
          !spaceBefore && (!punctuationBefore || spaceAfter || punctuationAfter),
        );
      },
      after: "Emphasis",
    },
  ],
};

// O que o dialeto nunca tem, e o que só existe com o recurso.
const ALWAYS_REMOVED = ["LinkReference", "IndentedCode", "FencedCode", "HorizontalRule", "HTMLBlock", "SetextHeading", "HTMLTag"];
const FEATURE_PARSERS = {
  emphasis: ["Emphasis"],
  code: ["InlineCode"],
  heading: ["ATXHeading"],
  lists: ["BulletList", "OrderedList"],
  quote: ["Blockquote"],
  link: ["Link"],
  // `![texto](endereço)` (#1371): realçada como o link (tok-link e tok-url).
  image: ["Image"],
};

export function sourceLanguage(features) {
  const on = new Set(features);
  const remove = [...ALWAYS_REMOVED];
  for (const [feature, names] of Object.entries(FEATURE_PARSERS)) if (!on.has(feature)) remove.push(...names);
  // O fechamento `](…)` é comum ao link e à imagem.
  if (!on.has("link") && !on.has("image")) remove.push("LinkEnd");
  const extensions = [{ remove }];
  if (on.has("strike")) extensions.push(Strikethrough);
  if (on.has("underline")) extensions.push(Underline);
  return new Language(languageData, commonmark.configure(extensions), [], "markdown");
}

const languageData = defineLanguageFacet({});
const CONTINUED = /^(\s*)(?:([-+*])|(\d+)([.)])|(>))(\s+)/;

/** Enter numa linha de lista ou citação continua o prefixo; numa linha só com o prefixo, o tira. */
export function continueMarkup(state) {
  let handled = false;
  const spec = state.changeByRange(range => {
    const line = state.doc.lineAt(range.head);
    const match = range.empty ? CONTINUED.exec(line.text) : null;
    if (!match || range.head < line.from + match[0].length) return { range };
    handled = true;
    if (line.text.trim() === match[0].trim()) {
      return { changes: { from: line.from, to: line.to }, range: EditorSelection.cursor(line.from) };
    }
    const [, indent, bullet, number, delimiter, quote, space] = match;
    const prefix = indent + (bullet || (number ? `${Number(number) + 1}${delimiter}` : quote)) + space;
    const insert = state.lineBreak + prefix;
    return { changes: { from: range.head, insert }, range: EditorSelection.cursor(range.head + insert.length) };
  });
  return handled ? spec : null;
}

export const highlighter = tagHighlighter([
  { tag: tags.strong, class: "tok-strong" },
  { tag: tags.emphasis, class: "tok-em" },
  { tag: underlineTag, class: "tok-u" },
  { tag: tags.strikethrough, class: "tok-s" },
  { tag: tags.monospace, class: "tok-code" },
  { tag: tags.heading1, class: "tok-h1" },
  { tag: tags.heading2, class: "tok-h2" },
  { tag: [tags.heading3, tags.heading4, tags.heading5, tags.heading6], class: "tok-h3" },
  { tag: tags.quote, class: "tok-quote" },
  { tag: tags.link, class: "tok-link" },
  { tag: tags.url, class: "tok-url" },
  { tag: tags.processingInstruction, class: "tok-mark" },
  { tag: tags.escape, class: "tok-mark" },
]);

// O tema do editor usa os tokens do tema da instância (variáveis CSS), no claro e no escuro.
// O CodeMirror o instala numa folha adotada (CSSOM), que a CSP permite (frontend/scripts/build.mjs).
const theme = EditorView.theme({
  "&": { backgroundColor: "transparent", color: "var(--color-heading)" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.5rem" },
  ".cm-content": {
    padding: "0.75rem",
    fontSize: "0.875rem",
    minHeight: "var(--markdown-min-height)",
    caretColor: "var(--color-heading)",
  },
  ".cm-line": { padding: "0" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--color-heading)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection": {
    backgroundColor: "var(--color-brand-soft)",
  },
});

// ---------------------------------------------------------------- envio de imagens (#1374)
//
// O marcador "Enviando imagem…" é uma decoração no ponto do cursor, não texto do documento: o
// Markdown nunca o guarda. A posição acompanha as edições feitas durante o envio.

class UploadMarker extends WidgetType {
  constructor(id, label) {
    super();
    this.id = id;
    this.label = label;
  }

  eq(other) {
    return other.id === this.id && other.label === this.label;
  }

  toDOM() {
    const element = document.createElement("span");
    element.className = "markdown-upload";
    element.textContent = this.label;
    return element;
  }

  ignoreEvent() {
    return false;
  }
}

const addUpload = StateEffect.define({ map: (value, mapping) => ({ ...value, pos: mapping.mapPos(value.pos, 1) }) });
const removeUpload = StateEffect.define();
const relabelUpload = StateEffect.define();

function uploadsOf(set) {
  const found = [];
  set.between(0, Number.MAX_SAFE_INTEGER, (from, _to, value) => {
    found.push({ from, value });
  });
  return found;
}

export const uploadField = StateField.define({
  create: () => Decoration.none,
  update(set, tr) {
    let next = set.map(tr.changes);
    for (const effect of tr.effects) {
      if (effect.is(addUpload)) {
        const { id, pos, label, side } = effect.value;
        next = next.update({ add: [Decoration.widget({ widget: new UploadMarker(id, label), side, id }).range(pos)] });
      } else if (effect.is(removeUpload) || effect.is(relabelUpload)) {
        const id = effect.is(removeUpload) ? effect.value : effect.value.id;
        const own = uploadsOf(next).find(item => item.value.spec.id === id);
        if (!own) continue;
        next = next.update({ filter: (_from, _to, value) => value.spec.id !== id });
        if (effect.is(relabelUpload)) {
          const { side } = own.value.spec;
          const widget = Decoration.widget({ widget: new UploadMarker(id, effect.value.label), side, id });
          next = next.update({ add: [widget.range(own.from)] });
        }
      }
    }
    return next;
  },
  provide: field => EditorView.decorations.from(field),
});

export function addSourceUpload(view, id, pos, label, side) {
  view.dispatch({ effects: addUpload.of({ id, pos, label, side }) });
}

export function relabelSourceUpload(view, id, label) {
  view.dispatch({ effects: relabelUpload.of({ id, label }) });
}

export function sourceUploadPos(state, id) {
  const own = uploadsOf(state.field(uploadField)).find(item => item.value.spec.id === id);
  return own ? own.from : null;
}

/** Troca o marcador pelo Markdown da imagem (ou só o tira, sem `text`). */
export function resolveSourceUpload(view, id, text) {
  const pos = sourceUploadPos(view.state, id);
  const changes = pos !== null && text ? { from: pos, insert: text } : undefined;
  view.dispatch({ changes, effects: removeUpload.of(id), userEvent: "input.paste" });
}

/** Os arquivos de um evento (colar ou soltar): `onFiles(files, pos)` decide; devolve se tratou. */
function fileHandlers(onFiles) {
  if (!onFiles) return [];
  return [
    EditorView.domEventHandlers({
      paste(event, view) {
        const data = event.clipboardData;
        const files = data && data.files;
        // Texto junto (Word, planilhas copiam também uma figura): vale o texto.
        if (!files || !files.length || (data.getData("text/plain") || "").trim()) return false;
        if (!onFiles(files, view.state.selection.main.head)) return false;
        event.preventDefault();
        return true;
      },
      drop(event, view) {
        const files = event.dataTransfer && event.dataTransfer.files;
        if (!files || !files.length) return false;
        const pos = view.posAtCoords({ x: event.clientX, y: event.clientY });
        if (!onFiles(files, pos === null ? view.state.selection.main.head : pos)) return false;
        event.preventDefault();
        return true;
      },
    }),
  ];
}

// Os atributos de acessibilidade mudam (erro, inválido) sem remontar o editor, que pode ter envios em andamento.
const attributesSlot = new Compartment();

export function setSourceAttributes(view, attributes) {
  view.dispatch({ effects: attributesSlot.reconfigure(EditorView.contentAttributes.of(attributes)) });
}

export function createSourceEditor({ parent, doc, features, keys, contentAttributes, onChange, onUpdate, onFiles }) {
  const state = EditorState.create({
    doc,
    extensions: [
      history(),
      EditorView.lineWrapping,
      theme,
      sourceLanguage(features),
      syntaxHighlighting(highlighter),
      keymap.of([
        ...keys,
        { key: "Enter", run: view => runSource(view, continueMarkup) },
        ...defaultKeymap,
        ...historyKeymap,
      ]),
      attributesSlot.of(EditorView.contentAttributes.of(contentAttributes)),
      uploadField,
      ...fileHandlers(onFiles),
      EditorView.updateListener.of(update => {
        if (update.docChanged) onChange(update.state.doc.toString());
        if (update.docChanged || update.selectionSet || update.focusChanged) onUpdate();
      }),
    ],
  });
  return new EditorView({ state, parent });
}

/** Executa um comando do modo Markdown (função do estado que devolve a transação). */
export function runSource(view, command) {
  const spec = command(view.state);
  if (!spec) return false;
  view.dispatch(view.state.update(spec, { scrollIntoView: true, userEvent: "input.format" }));
  return true;
}
