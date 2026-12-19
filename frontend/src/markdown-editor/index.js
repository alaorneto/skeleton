// O editor de texto formatado (#825): aprimora `textarea[data-markdown-editor]`.
//
// O <textarea> continua sendo o campo do formulário (sem JavaScript, é o que a pessoa usa). O
// editor o esconde, mostra a faixa de opções e as abas que o servidor renderizou no
// <template data-markdown-chrome> ao lado dele (com os textos já traduzidos), e grava nele o
// Markdown a cada edição. Alternar de modo sem editar não altera o valor.
import { COMMANDS, activeVisual, commandsFor, linkAtVisual, setLinkVisual } from "./commands.js";
import { isAllowedLink, validateFeatures } from "./dialect.js";
import { modeAction, sourceLoader } from "./mode.js";
import { PrepareError, prepareImage } from "./prepare.js";
import {
  UploadError,
  UploadQueue,
  altFromFilename,
  csrfToken,
  imageFiles,
  imageInLine,
  imageMarkdown,
  sendImage,
  uploadTarget,
} from "./uploads.js";
import { VisualMode } from "./visual-mode.js";
import { addPlaceholder, imageAtVisual, relabelPlaceholder, resolvePlaceholder } from "./visual-uploads.js";

// O worker do preparo das imagens (#1375), gerado ao lado deste módulo.
const IMAGE_WORKER = new URL("./markdown_editor-image-worker.js", import.meta.url);

const loadSource = sourceLoader(attempt =>
  attempt ? import(new URL(`__SOURCE_CHUNK__?retry=${attempt}`, import.meta.url)) : import("./source-mode.js"),
);
const preloadSource = () => loadSource().catch(() => {});

const STORAGE_KEY = "skeleton.markdown-editor.mode";
const MODES = ["visual", "source"];
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

function storedMode() {
  try {
    const mode = window.localStorage.getItem(STORAGE_KEY);
    return MODES.includes(mode) ? mode : "visual";
  } catch {
    return "visual";
  }
}

function storeMode(mode) {
  try {
    window.localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // Sem armazenamento (modo privado, política): a escolha vale só nesta página.
  }
}

function rovingFocus(container, items, { onMove } = {}) {
  container.addEventListener("keydown", event => {
    const index = items.indexOf(document.activeElement);
    if (index < 0) return;
    let next;
    if (event.key === "ArrowRight") next = (index + 1) % items.length;
    else if (event.key === "ArrowLeft") next = (index + items.length - 1) % items.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = items.length - 1;
    else return;
    event.preventDefault();
    for (const item of items) item.tabIndex = -1;
    items[next].tabIndex = 0;
    items[next].focus();
    if (onMove) onMove(items[next]);
  });
}

class MarkdownEditor {
  constructor(textarea, chrome) {
    this.textarea = textarea;
    this.features = validateFeatures((textarea.dataset.markdownFeatures || "").split(/\s+/).filter(Boolean));
    this.commands = commandsFor(this.features);
    // As imagens (#1371) só são aceitas no campo que as declara, e só as da organização dele.
    this.imageOrganization = this.features.includes("image") ? textarea.dataset.markdownImageOrganization || null : null;
    this.visual = new VisualMode({ features: this.features, imageOrganization: this.imageOrganization });
    this.root = chrome.content.firstElementChild.cloneNode(true);
    this.surface = this.root.querySelector("[data-markdown-surface]");
    this.loading = this.root.querySelector("[data-markdown-loading]");
    this.failure = this.root.querySelector("[data-markdown-failure]");
    this.error = this.root.querySelector("[data-markdown-error]");
    this.buttons = [...this.root.querySelectorAll("[data-command]")];
    this.tabs = [...this.root.querySelectorAll("[data-mode]")];
    this.dialog = this.root.querySelector("[data-markdown-link-dialog]");
    // O envio de imagens (#1374): só com o recurso, a organização e a rota de envio do campo.
    this.upload = this.imageOrganization ? uploadTarget(textarea.dataset) : null;
    this.imageDialog = this.root.querySelector("[data-markdown-image-dialog]");
    this.fileInput = this.root.querySelector("[data-markdown-image-input]");
    this.status = this.root.querySelector("[data-markdown-status]");
    this.texts = this.root.dataset;
    this.uploads = new UploadQueue(pending => this.uploadsChanged(pending));
    this.uploadSeq = 0;
    this.view = null;
    this.mode = null;
    this.source = null;
    this.pending = null;

    const id = textarea.id || `markdown-${Math.random().toString(36).slice(2)}`;
    textarea.id = id;
    this.surface.id = `${id}-markdown-surface`;
    this.error.id = `${id}-markdown-error`;
    const label = document.querySelector(`label[for="${CSS.escape(id)}"]`);
    if (label && !label.id) label.id = `${id}-label`;
    this.labelId = label ? label.id : null;
    for (const tab of this.tabs) {
      tab.id = `${id}-mode-${tab.dataset.mode}`;
      tab.setAttribute("aria-controls", this.surface.id);
    }
    if (textarea.rows) this.root.style.setProperty("--markdown-rows", String(textarea.rows));
    if (MAC) for (const button of this.buttons) button.title = button.title.replace(/Ctrl\+/g, "⌘").replace(/Alt\+/g, "⌥");

    // O foco inicial da página (#1098) pode já estar no textarea: ele passa para o editor.
    const focused = document.activeElement === textarea;
    textarea.before(this.root);
    this.root.append(textarea);
    textarea.classList.add("markdown-editor-source");
    textarea.tabIndex = -1;
    textarea.dataset.markdownEnhanced = "true";

    this.wireToolbar();
    this.wireTabs();
    this.wireDialog();
    this.wireImages();
    this.wireTextarea();
    this.setMode(storedMode(), { focus: focused });
  }

  // ------------------------------------------------------------- acessibilidade do conteúdo

  contentAttributes() {
    const describedBy = [this.textarea.getAttribute("aria-describedby"), this.error.hidden ? null : this.error.id].filter(Boolean).join(" ");
    const attributes = { role: "textbox", "aria-multiline": "true", spellcheck: "true", autocorrect: "on", autocapitalize: "sentences" };
    if (this.labelId) attributes["aria-labelledby"] = this.labelId;
    if (describedBy) attributes["aria-describedby"] = describedBy;
    if (this.textarea.required) attributes["aria-required"] = "true";
    if (this.textarea.getAttribute("aria-invalid") === "true" || !this.error.hidden) attributes["aria-invalid"] = "true";
    return attributes;
  }

  // ------------------------------------------------------------- modos

  setMode(mode, { focus = true } = {}) {
    if (this.uploads.pending && this.mode) return;
    const action = modeAction(this.mode, mode, this.source);
    const waiting = action === "wait";
    this.pending = null;
    this.failure.hidden = true;
    this.loading.hidden = !waiting;
    this.surface.setAttribute("aria-busy", String(waiting));
    this.surface.inert = waiting;
    for (const button of this.buttons) button.disabled = waiting;
    this.root.dataset.mode = mode;
    for (const tab of this.tabs) {
      const selected = tab.dataset.mode === mode;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected) this.surface.setAttribute("aria-labelledby", tab.id);
    }
    if (waiting) {
      const ticket = (this.pending = {});
      loadSource().then(
        module => {
          this.source = module;
          if (this.pending === ticket) this.setMode(mode, { focus });
        },
        () => {
          if (this.pending !== ticket) return;
          storeMode("visual");
          this.setMode("visual", { focus });
          this.failure.hidden = false;
        },
      );
      return;
    }
    if (action === "keep") {
      if (focus) this.view.focus();
      return;
    }
    const markdown = this.textarea.value;
    if (this.view) this.view.destroy();
    this.surface.replaceChildren();
    this.mode = mode;
    const onChange = value => this.write(value);
    const onUpdate = () => this.refreshToolbar();
    const onFiles = this.upload ? (files, pos) => this.insertFiles(files, pos) : null;
    if (mode === "source") {
      this.view = this.source.createSourceEditor({
        parent: this.surface,
        doc: markdown,
        features: this.features,
        keys: this.sourceKeys(),
        contentAttributes: this.contentAttributes(),
        onChange,
        onUpdate,
        onFiles,
      });
    } else {
      this.view = this.visual.mount({
        parent: this.surface,
        markdown,
        keys: this.visualKeys(),
        attributes: { ...this.contentAttributes(), class: "markdown" },
        onChange,
        onUpdate,
        onFiles,
      });
    }
    this.refreshToolbar();
    if (focus) this.view.focus();
  }

  write(value) {
    if (this.textarea.value === value) return;
    this.textarea.value = value;
    this.textarea.dispatchEvent(new Event("input", { bubbles: true }));
    if (!this.error.hidden && value.trim()) this.showError("");
  }

  focus() {
    if (this.view) this.view.focus();
  }

  // ------------------------------------------------------------- comandos e atalhos

  run(id) {
    const command = COMMANDS[id];
    if (!command || !this.commands.some(([name]) => name === id)) return false;
    if (command.dialog === "image") {
      this.imageCommand();
      return true;
    }
    if (command.dialog) {
      this.openLinkDialog();
      return true;
    }
    let done;
    if (this.mode === "source") done = this.source.runSource(this.view, this.source.SOURCE_COMMANDS[id]);
    else done = command.visual(this.visual.schema)(this.view.state, this.view.dispatch);
    this.focus();
    return done;
  }

  sourceKeys() {
    const keys = [];
    for (const [id, command] of this.commands) {
      for (const key of command.keys) keys.push({ key, run: () => this.run(id), preventDefault: true });
      for (const [key, [name]] of Object.entries(command.levels || {})) {
        keys.push({ key, run: view => this.source.runSource(view, this.source.SOURCE_COMMANDS[name]), preventDefault: true });
      }
    }
    return keys;
  }

  visualKeys() {
    const keys = {};
    for (const [id, command] of this.commands) {
      for (const key of command.keys) keys[key] = () => this.run(id);
      for (const [key, [, visual]] of Object.entries(command.levels || {})) keys[key] = visual(this.visual.schema);
    }
    return keys;
  }

  refreshToolbar() {
    if (!this.view) return;
    // CodeMirror expõe `hasFocus` como propriedade; o ProseMirror, como método.
    const focused = typeof this.view.hasFocus === "function" ? this.view.hasFocus() : this.view.hasFocus;
    this.root.toggleAttribute("data-focused", focused);
    // Fora do editor nenhum botão aparece ligado: o estado é o da seleção de quem está editando.
    const active = !focused ? new Set() : this.mode === "source" ? this.source.activeSource(this.view.state) : activeVisual(this.view.state);
    for (const button of this.buttons) button.setAttribute("aria-pressed", String(active.has(button.dataset.command)));
  }

  wireToolbar() {
    const toolbar = this.root.querySelector("[role=toolbar]");
    this.buttons.forEach((button, index) => {
      button.tabIndex = index === 0 ? 0 : -1;
      // O botão não tira o foco do editor (a seleção continua lá).
      button.addEventListener("mousedown", event => event.preventDefault());
      button.addEventListener("click", () => this.run(button.dataset.command));
    });
    if (toolbar) rovingFocus(toolbar, this.buttons);
  }

  wireTabs() {
    const list = this.root.querySelector("[role=tablist]");
    for (const tab of this.tabs) {
      if (tab.dataset.mode === "source") {
        tab.addEventListener("pointerenter", preloadSource);
        tab.addEventListener("focus", preloadSource);
      }
      tab.addEventListener("click", () => {
        storeMode(tab.dataset.mode);
        this.setMode(tab.dataset.mode);
      });
    }
    if (list) {
      rovingFocus(list, this.tabs, {
        onMove: tab => {
          storeMode(tab.dataset.mode);
          this.setMode(tab.dataset.mode, { focus: false });
        },
      });
    }
  }

  // ------------------------------------------------------------- link

  wireDialog() {
    if (!this.dialog) return;
    const field = name => this.dialog.querySelector(`[data-link-${name}]`);
    this.linkText = field("text");
    this.linkHref = field("href");
    this.linkError = field("error");
    this.linkRemove = field("remove");
    field("apply").addEventListener("click", () => this.applyLink(this.linkHref.value.trim()));
    this.linkRemove.addEventListener("click", () => this.applyLink(""));
    field("cancel").addEventListener("click", () => this.dialog.close());
    for (const input of [this.linkText, this.linkHref]) {
      input.addEventListener("keydown", event => {
        if (event.key !== "Enter") return;
        event.preventDefault(); // Enter aqui não envia o formulário do registro.
        this.applyLink(this.linkHref.value.trim());
      });
    }
    this.linkHref.addEventListener("input", () => this.linkInvalid(false));
    this.dialog.addEventListener("close", () => this.focus());
  }

  linkInvalid(invalid) {
    this.linkError.hidden = !invalid;
    if (invalid) this.linkHref.setAttribute("aria-invalid", "true");
    else this.linkHref.removeAttribute("aria-invalid");
  }

  openLinkDialog() {
    if (!this.dialog) return;
    this.link = this.mode === "source" ? this.source.linkAtSource(this.view.state) : linkAtVisual(this.view.state);
    this.linkText.value = this.link.text;
    this.linkHref.value = this.link.href;
    this.linkRemove.hidden = !this.link.existing;
    this.linkInvalid(false);
    this.dialog.showModal();
    (this.link.text ? this.linkHref : this.linkText).focus();
  }

  applyLink(href) {
    if (href && !isAllowedLink(href)) {
      this.linkInvalid(true);
      this.linkHref.focus();
      return;
    }
    const text = this.linkText.value.replace(/\s+/g, " ").trim();
    if (this.mode === "source") this.view.dispatch(this.source.setLinkSource(this.view.state, this.link, href, text));
    else this.view.dispatch(setLinkVisual(this.view.state, this.link, href, text).scrollIntoView());
    this.dialog.close();
  }

  // ------------------------------------------------------------- imagens (#1374)

  wireImages() {
    if (!this.fileInput || !this.upload) return;
    this.fileInput.addEventListener("change", () => {
      const files = [...this.fileInput.files];
      this.fileInput.value = "";
      if (files.length) this.insertFiles(files, this.cursor());
    });
    if (!this.imageDialog) return;
    const field = name => this.imageDialog.querySelector(`[data-image-${name}]`);
    this.imageAlt = field("alt");
    field("apply").addEventListener("click", () => this.applyImage(this.imageAlt.value));
    field("remove").addEventListener("click", () => this.applyImage(null));
    field("cancel").addEventListener("click", () => this.imageDialog.close());
    this.imageAlt.addEventListener("keydown", event => {
      if (event.key !== "Enter") return;
      event.preventDefault(); // Enter aqui não envia o formulário do registro.
      this.applyImage(this.imageAlt.value);
    });
    this.imageDialog.addEventListener("close", () => this.focus());
  }

  cursor() {
    return this.mode === "source" ? this.view.state.selection.main.head : this.view.state.selection.from;
  }

  /** O botão Imagem: com uma imagem selecionada, o texto alternativo dela; senão, a escolha de arquivos. */
  imageCommand() {
    if (!this.upload) return;
    const image = this.selectedImage();
    if (image && this.imageDialog) {
      this.image = image;
      this.imageAlt.value = image.alt;
      this.imageDialog.showModal();
      this.imageAlt.focus();
      this.imageAlt.select();
      return;
    }
    if (this.fileInput) this.fileInput.click();
  }

  selectedImage() {
    if (!this.view) return null;
    if (this.mode !== "source") return imageAtVisual(this.view.state);
    const head = this.view.state.selection.main.head;
    const line = this.view.state.doc.lineAt(head);
    const found = imageInLine(line.text, head - line.from);
    return found ? { ...found, line: line.from } : null;
  }

  applyImage(alt) {
    const image = this.image;
    this.imageDialog.close();
    if (!image || !this.view) return;
    if (this.mode === "source") {
      const from = image.line + image.from;
      const insert = alt === null ? "" : imageMarkdown(alt, image.src);
      this.view.dispatch({ changes: { from, to: image.line + image.to, insert }, userEvent: "input" });
      return;
    }
    const { tr } = this.view.state;
    if (alt === null) tr.delete(image.pos, image.pos + image.node.nodeSize);
    else tr.setNodeMarkup(image.pos, null, { ...image.node.attrs, alt: alt.replace(/\s+/g, " ").trim() });
    this.view.dispatch(tr.scrollIntoView());
  }

  /** Envia os arquivos de imagem e os cita em `pos`, na ordem; devolve se o evento foi tratado. */
  insertFiles(list, pos) {
    if (!this.upload || !this.view) return false;
    const { files, refused } = imageFiles(list, this.upload.types);
    if (!files.length) {
      if (refused.length) this.fieldMessage(this.texts.textNotImage);
      return refused.length > 0;
    }
    if (refused.length) this.fieldMessage(this.texts.textNotImage);
    const csrf = csrfToken(this.textarea.form);
    files.forEach((file, index) => {
      const id = `upload-${(this.uploadSeq += 1)}`;
      const side = index + 1;
      const label = this.texts.textUploading;
      if (this.mode === "source") this.source.addSourceUpload(this.view, id, pos, label, side);
      else this.view.dispatch(addPlaceholder(this.view.state, id, pos, label, side));
      const alt = altFromFilename(file.name, this.texts.textDefaultAlt);
      this.uploads.add(
        async () => {
          const ready = await this.prepare(file, id);
          return sendImage(ready, this.upload, { csrf, fallback: this.texts.textFailed });
        },
        (result, error) => this.settleUpload(id, alt, result, error),
      );
    });
    this.announce(this.texts.textUploading);
    return true;
  }

  /** Reduz a imagem antes do envio (#1375), mostrando "Reduzindo imagem…" no marcador. */
  async prepare(file, id) {
    let reducing = false;
    try {
      const ready = await prepareImage(file, this.upload.limits, {
        workerUrl: IMAGE_WORKER,
        onReducing: () => {
          reducing = true;
          this.relabel(id, this.texts.textReducing);
        },
      });
      return ready;
    } catch (error) {
      const messages = { too_heavy: this.texts.textTooHeavy, animated_too_large: this.texts.textAnimated };
      throw new UploadError((error instanceof PrepareError && messages[error.code]) || this.texts.textUnreadable || this.texts.textFailed);
    } finally {
      if (reducing) this.relabel(id, this.texts.textUploading);
    }
  }

  relabel(id, label) {
    if (!this.view || !label) return;
    if (this.mode === "source") this.source.relabelSourceUpload(this.view, id, label);
    else this.view.dispatch(relabelPlaceholder(this.view.state, id, label));
  }

  settleUpload(id, alt, result, error) {
    if (!this.view) return;
    if (this.mode === "source") this.source.resolveSourceUpload(this.view, id, result ? imageMarkdown(alt, result.url) : "");
    else this.view.dispatch(resolvePlaceholder(this.view.state, id, result ? { src: result.url, alt } : null));
    if (error) this.fieldMessage(error.message || this.texts.textFailed);
    else this.announce(this.texts.textUploaded);
  }

  uploadsChanged(pending) {
    this.root.toggleAttribute("data-uploading", pending > 0);
    for (const tab of this.tabs) {
      if (pending) tab.setAttribute("aria-disabled", "true");
      else tab.removeAttribute("aria-disabled");
    }
    if (!pending && this.waiting) {
      this.waiting = false;
      this.fieldMessage("");
    }
  }

  announce(message) {
    if (!this.status || !message) return;
    // Trocar o texto (mesmo igual) faz o leitor de tela anunciar de novo.
    this.status.textContent = "";
    requestAnimationFrame(() => (this.status.textContent = message));
  }

  /** Uma mensagem no campo (recusa do servidor, espera) sem remontar o editor. */
  fieldMessage(message) {
    this.error.textContent = message || "";
    this.error.hidden = !message;
    this.root.toggleAttribute("data-invalid", Boolean(message) || this.textarea.getAttribute("aria-invalid") === "true");
    this.refreshAttributes();
    if (message) this.announce(message);
  }

  refreshAttributes() {
    if (!this.view) return;
    if (this.mode === "source") this.source.setSourceAttributes(this.view, this.contentAttributes());
    else this.view.setProps({ attributes: { ...this.contentAttributes(), class: "markdown" } });
  }

  // ------------------------------------------------------------- formulário

  showError(message) {
    this.fieldMessage(message);
    if (message) this.focus();
  }

  wireTextarea() {
    const textarea = this.textarea;
    this.root.toggleAttribute("data-invalid", textarea.getAttribute("aria-invalid") === "true");
    // O rótulo e a validação do navegador focam o textarea escondido: o foco vai para o editor.
    textarea.addEventListener("focus", () => this.focus());
    textarea.addEventListener("invalid", event => {
      event.preventDefault();
      this.showError(textarea.validationMessage);
      this.root.scrollIntoView({ block: "center" });
    });
    const form = textarea.form;
    if (form && this.upload) {
      // Com envio em andamento o formulário espera: a imagem ainda não está no texto.
      form.addEventListener(
        "submit",
        event => {
          if (!this.uploads.pending) return;
          event.preventDefault();
          event.stopImmediatePropagation();
          this.waiting = true;
          this.fieldMessage(this.texts.textWait);
          this.root.scrollIntoView({ block: "center" });
        },
        true,
      );
    }
    if (form) {
      form.addEventListener("reset", () =>
        setTimeout(() => {
          const mode = this.root.dataset.mode;
          this.mode = null;
          this.setMode(mode, { focus: false });
        }),
      );
    }
  }
}

function enhance(root = document) {
  for (const textarea of root.querySelectorAll("textarea[data-markdown-editor]")) {
    if (textarea.dataset.markdownEnhanced || textarea.disabled || textarea.readOnly) continue;
    const chrome = textarea.parentElement.querySelector(`template[data-markdown-chrome="${CSS.escape(textarea.id)}"]`);
    if (!chrome) continue;
    new MarkdownEditor(textarea, chrome);
  }
}

enhance();
