// O envio de imagens do editor (#1374): arquivos aceitos, envio, ordem e a posição dos marcadores.
import assert from "node:assert/strict";
import { test } from "node:test";

import { EditorSelection, EditorState as SourceState } from "@codemirror/state";
import { EditorState, NodeSelection, TextSelection } from "prosemirror-state";

import { COMMANDS, commandsFor } from "../src/markdown-editor/commands.js";
import { ALL_FEATURES, FEATURES } from "../src/markdown-editor/dialect.js";
import { addSourceUpload, relabelSourceUpload, resolveSourceUpload, sourceUploadPos, uploadField } from "../src/markdown-editor/source-mode.js";
import {
  UploadError,
  UploadQueue,
  altFromFilename,
  csrfToken,
  imageFiles,
  imageInLine,
  imageMarkdown,
  sendImage,
  unescapeAlt,
  uploadTarget,
} from "../src/markdown-editor/uploads.js";
import { VisualMode } from "../src/markdown-editor/visual-mode.js";
import {
  addPlaceholder,
  imageAtVisual,
  placeholderPos,
  relabelPlaceholder,
  resolvePlaceholder,
  uploadPlaceholders,
} from "../src/markdown-editor/visual-uploads.js";

const ORG = "11111111-1111-4111-8111-111111111111";
const IMAGE_A = `/o/${ORG}/images/22222222-2222-4222-8222-222222222222/`;
const IMAGE_B = `/o/${ORG}/images/33333333-3333-4333-8333-333333333333/`;
const TYPES = ["image/png", "image/jpeg", "image/webp"];

function file(name, type) {
  return new File([new Uint8Array([1, 2, 3])], name, { type });
}

// ------------------------------------------------------------------ comandos

test("o comando Imagem pertence ao recurso image, fora dos recursos padrão", () => {
  assert.equal(COMMANDS.image.feature, "image");
  assert.equal(COMMANDS.image.dialog, "image");
  assert.ok(!commandsFor(FEATURES).some(([id]) => id === "image"));
  assert.ok(commandsFor(ALL_FEATURES).some(([id]) => id === "image"));
});

// ------------------------------------------------------------------ arquivos e texto alternativo

test("o texto alternativo de partida é o nome do arquivo sem a extensão", () => {
  assert.equal(altFromFilename("Gráfico de atendimentos.png", "Imagem"), "Gráfico de atendimentos");
  assert.equal(altFromFilename("planta_baixa_2024.jpeg", "Imagem"), "planta baixa 2024");
  // Nomes que não descrevem nada (colar, capturas) ficam com o texto padrão.
  for (const name of ["image.png", "Captura de tela.png", "blob", "IMG_20240101.jpg".replace("IMG_", ""), "", "image (2).png"]) {
    assert.equal(altFromFilename(name, "Imagem"), "Imagem", name);
  }
});

test("só os arquivos dos tipos aceitos são enviados, na ordem; outros tipos são recusados", () => {
  const list = [file("a.png", "image/png"), file("b.pdf", "application/pdf"), file("c.gif", "image/gif"), file("d.webp", "image/webp")];
  const { files, refused } = imageFiles(list, TYPES);
  assert.deepEqual(files.map(f => f.name), ["a.png", "d.webp"]);
  // Um PDF colado não é imagem nem recusa: o editor não o trata; um GIF é imagem recusada.
  assert.deepEqual(refused.map(f => f.name), ["c.gif"]);
  assert.deepEqual(imageFiles([file("x.txt", "text/plain")], TYPES), { files: [], refused: [] });
});

test("o token CSRF vem do formulário, senão do cookie", () => {
  const form = { querySelector: () => ({ value: "do-formulario" }) };
  assert.equal(csrfToken(form, "csrftoken=do-cookie"), "do-formulario");
  assert.equal(csrfToken({ querySelector: () => null }, "a=1; csrftoken=do-cookie"), "do-cookie");
  assert.equal(csrfToken(null, ""), "");
});

test("o destino do envio vem dos atributos do campo, e sem rota o campo não envia", () => {
  assert.equal(uploadTarget({}), null);
  const target = uploadTarget({
    markdownImageUpload: `/o/${ORG}/images/`,
    markdownImageTable: "notes.note",
    markdownImageField: "body",
    markdownImageDraft: "rascunho",
    markdownImageTypes: "image/png image/jpeg",
    markdownImageMaxSide: "2048",
    markdownImageTargetBytes: "1500000",
  });
  const types = ["image/png", "image/jpeg"];
  assert.deepEqual(target, {
    url: `/o/${ORG}/images/`,
    table: "notes.note",
    field: "body",
    record: "",
    draft: "rascunho",
    types,
    limits: { maxSide: 2048, targetBytes: 1500000, types },
  });
});

// ------------------------------------------------------------------ envio

test("o envio é um POST com o token CSRF e devolve o endereço da imagem", async () => {
  let sent;
  const fetchImpl = async (url, options) => {
    sent = { url, options };
    return { ok: true, json: async () => ({ url: IMAGE_A, width: 10, height: 20, state: "available" }) };
  };
  const target = { url: `/o/${ORG}/images/`, table: "notes.note", field: "body", record: "44444444-4444-4444-8444-444444444444", draft: "x" };
  const result = await sendImage(file("a.png", "image/png"), target, { csrf: "tok", fallback: "Falhou", fetchImpl });
  assert.deepEqual(result, { url: IMAGE_A, width: 10, height: 20 });
  assert.equal(sent.url, target.url);
  assert.equal(sent.options.method, "POST");
  assert.equal(sent.options.credentials, "same-origin");
  assert.equal(sent.options.headers["X-CSRFToken"], "tok");
  const body = sent.options.body;
  assert.equal(body.get("table"), "notes.note");
  assert.equal(body.get("field"), "body");
  assert.equal(body.get("record"), target.record);
  assert.equal(body.get("draft"), null); // Com registro, o rascunho não vai.
  assert.equal(body.get("file").name, "a.png");
});

test("a recusa do servidor chega com a mensagem dele; sem mensagem, a padrão", async () => {
  const refuse = (status, data) => async () => ({ ok: false, status, json: async () => data });
  const target = { url: "/x/", table: "t", field: "f", record: "", draft: "d" };
  await assert.rejects(
    sendImage(file("a.png", "image/png"), target, { fallback: "Falhou", fetchImpl: refuse(413, { error: { code: "too_large", message: "A imagem excede o limite." } }) }),
    error => error instanceof UploadError && error.message === "A imagem excede o limite.",
  );
  await assert.rejects(
    sendImage(file("a.png", "image/png"), target, { fallback: "Falhou", fetchImpl: refuse(403, null) }),
    error => error.message === "Falhou",
  );
  await assert.rejects(
    sendImage(file("a.png", "image/png"), target, {
      fallback: "Falhou",
      fetchImpl: async () => {
        throw new TypeError("rede");
      },
    }),
    error => error.message === "Falhou",
  );
});

test("as imagens entram na ordem em que vieram, mesmo que os envios terminem fora de ordem", async () => {
  const counts = [];
  const queue = new UploadQueue(pending => counts.push(pending));
  const settled = [];
  let releaseFirst;
  const first = new Promise(resolve => (releaseFirst = resolve));
  queue.add(() => first.then(() => "primeira"), result => settled.push(result));
  queue.add(async () => "segunda", result => settled.push(result));
  queue.add(async () => {
    throw new UploadError("recusada");
  }, (result, error) => settled.push(error.message));
  await new Promise(resolve => setTimeout(resolve, 5));
  assert.deepEqual(settled, []); // A segunda já terminou, mas espera a primeira.
  releaseFirst();
  await queue.tail;
  assert.deepEqual(settled, ["primeira", "segunda", "recusada"]);
  assert.equal(queue.pending, 0);
  assert.deepEqual(counts.slice(0, 3), [1, 2, 3]);
  assert.equal(counts.at(-1), 0);
});

test("o Markdown da imagem escapa o texto alternativo e a leitura na linha o desfaz", () => {
  const text = imageMarkdown("Planta [v2] *nova*", IMAGE_A);
  assert.equal(text, `![Planta \\[v2\\] \\*nova\\*](${IMAGE_A})`);
  const line = `Veja ${text} acima`;
  const found = imageInLine(line, 8);
  assert.equal(found.alt, "Planta [v2] *nova*");
  assert.equal(found.src, IMAGE_A);
  assert.equal(line.slice(found.from, found.to), text);
  assert.equal(imageInLine(line, 1), null);
  assert.equal(unescapeAlt("a\\_b"), "a_b");
});

// ------------------------------------------------------------------ modo visual

function visualState(markdown, at) {
  const mode = new VisualMode({ features: ALL_FEATURES, imageOrganization: ORG });
  let state = EditorState.create({ doc: mode.parse(markdown), plugins: [uploadPlaceholders()] });
  if (at !== undefined) state = state.apply(state.tr.setSelection(TextSelection.create(state.doc, at)));
  return { mode, state };
}

test("o marcador do modo visual acompanha as edições e a imagem entra onde ele estiver", () => {
  let { mode, state } = visualState("Antes depois", 7);
  state = state.apply(addPlaceholder(state, "u1", 7, "Enviando imagem…", 1));
  assert.equal(placeholderPos(state, "u1"), 7);
  // Alguém digita antes do marcador enquanto a imagem sobe: ele anda junto.
  state = state.apply(state.tr.insertText("Bem ", 1));
  assert.equal(placeholderPos(state, "u1"), 11);
  state = state.apply(relabelPlaceholder(state, "u1", "Reduzindo imagem…"));
  assert.equal(placeholderPos(state, "u1"), 11);
  state = state.apply(resolvePlaceholder(state, "u1", { src: IMAGE_A, alt: "Planta" }));
  assert.equal(placeholderPos(state, "u1"), null);
  assert.equal(mode.serialize(state.doc), `Bem Antes ![Planta](${IMAGE_A})depois`);
});

test("várias imagens do mesmo colar ficam na ordem, e a que falha só some", () => {
  let { mode, state } = visualState("Texto", 6);
  state = state.apply(addPlaceholder(state, "a", 6, "Enviando imagem…", 1));
  state = state.apply(addPlaceholder(state, "b", 6, "Enviando imagem…", 2));
  state = state.apply(addPlaceholder(state, "c", 6, "Enviando imagem…", 3));
  state = state.apply(resolvePlaceholder(state, "a", { src: IMAGE_A, alt: "A" }));
  state = state.apply(resolvePlaceholder(state, "b", null)); // Recusada: o marcador sai, nada entra.
  state = state.apply(resolvePlaceholder(state, "c", { src: IMAGE_B, alt: "C" }));
  assert.equal(mode.serialize(state.doc), `Texto![A](${IMAGE_A})![C](${IMAGE_B})`);
});

test("o marcador apagado junto com o texto em volta descarta a imagem", () => {
  let { mode, state } = visualState("Um dois", 4);
  state = state.apply(addPlaceholder(state, "u1", 4, "Enviando imagem…", 1));
  state = state.apply(state.tr.delete(1, state.doc.content.size - 1));
  assert.equal(placeholderPos(state, "u1"), null);
  state = state.apply(resolvePlaceholder(state, "u1", { src: IMAGE_A, alt: "X" }));
  // Quem apagou o trecho apagou também o lugar da imagem: ela não volta sozinha.
  assert.equal(mode.serialize(state.doc), "");
});

test("a imagem selecionada no modo visual é a do diálogo do texto alternativo", () => {
  let { state } = visualState(`a ![Planta](${IMAGE_A}) b`);
  let pos = null;
  state.doc.descendants((node, at) => {
    if (node.type.name === "image") pos = at;
  });
  assert.equal(imageAtVisual(state), null);
  state = state.apply(state.tr.setSelection(NodeSelection.create(state.doc, pos)));
  assert.deepEqual({ pos: imageAtVisual(state).pos, alt: imageAtVisual(state).alt }, { pos, alt: "Planta" });
});

// ------------------------------------------------------------------ modo Markdown

function sourceView(doc, cursor) {
  return {
    state: SourceState.create({ doc, selection: EditorSelection.single(cursor), extensions: [uploadField] }),
    dispatch(spec) {
      this.state = this.state.update(spec).state;
    },
  };
}

test("o marcador do modo Markdown acompanha as edições e não entra no texto", () => {
  const view = sourceView("Antes depois", 6);
  addSourceUpload(view, "u1", 6, "Enviando imagem…", 1);
  assert.equal(view.state.doc.toString(), "Antes depois");
  view.dispatch({ changes: { from: 0, insert: "Bem " } });
  assert.equal(sourceUploadPos(view.state, "u1"), 10);
  relabelSourceUpload(view, "u1", "Reduzindo imagem…");
  assert.equal(sourceUploadPos(view.state, "u1"), 10);
  resolveSourceUpload(view, "u1", imageMarkdown("Planta", IMAGE_A));
  assert.equal(view.state.doc.toString(), `Bem Antes ![Planta](${IMAGE_A})depois`);
  assert.equal(sourceUploadPos(view.state, "u1"), null);
});

test("no modo Markdown as imagens entram na ordem, e a recusada só tira o marcador", () => {
  const view = sourceView("Texto", 5);
  addSourceUpload(view, "a", 5, "Enviando imagem…", 1);
  addSourceUpload(view, "b", 5, "Enviando imagem…", 2);
  resolveSourceUpload(view, "a", imageMarkdown("A", IMAGE_A));
  resolveSourceUpload(view, "b", "");
  assert.equal(view.state.doc.toString(), `Texto![A](${IMAGE_A})`);
});
