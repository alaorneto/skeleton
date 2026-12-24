"use strict";

// Every enhancement below runs on the page and again on each part inserted later, such as a deferred
// region (#1162): enhancer(root => ...) registers one, within(root, selector) finds its elements in
// that part only (the root itself included), and enhance(root) runs them all on it.
const enhancers = [];
const enhancer = run => enhancers.push(run);
const within = (root, selector) =>
  [...(root instanceof Element && root.matches(selector) ? [root] : []), ...root.querySelectorAll(selector)];
const enhance = root => {
  for (const run of enhancers) run(root);
};

// Segmented views (#1258): the arrow keys move between the options of the same <nav>.
enhancer(root => { for (const navigation of within(root, "[data-segmented]")) {
  const links = [...navigation.querySelectorAll("a")];
  for (const link of links) {
    link.addEventListener("keydown", event => {
      const index = links.indexOf(link);
      let next;
      if (event.key === "ArrowRight") next = (index + 1) % links.length;
      else if (event.key === "ArrowLeft") next = (index + links.length - 1) % links.length;
      else return;
      event.preventDefault();
      links[next].focus();
    });
  }
} });

// Copy buttons (#1483): shown only where the browser can write to the clipboard; the label says when it did.
enhancer(root => { for (const button of within(root, "[data-copy]")) {
  if (!navigator.clipboard) continue;
  const label = button.querySelector("[data-copy-label]");
  const original = label?.textContent;
  let timer;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
    } catch {
      // Refused by the browser: the value stays on the page, selected when the button names it (#1492).
      const source = document.getElementById(button.dataset.copySource || "");
      if (source) getSelection().selectAllChildren(source);
      return;
    }
    if (!label) return;
    label.textContent = button.dataset.copied;
    clearTimeout(timer);
    timer = setTimeout(() => { label.textContent = original; }, 2000);
  });
} });

// Native sections are the no-JavaScript interface; tabs are progressive only.
enhancer(root => { for (const navigation of within(root, "[data-tabs]")) {
  const container = navigation.parentElement;
  const buttons = [...navigation.querySelectorAll("[data-tab]")];
  const panels = new Map();
  for (const button of buttons) {
    const id = button.dataset.tab;
    const sections = [...container.querySelectorAll("[data-tab-section]")].filter(section => section.dataset.tabSection === id);
    if (!sections.length) continue;
    const panel = document.createElement("div");
    panel.id = "panel-" + id;
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", button.id);
    panel.tabIndex = 0;
    sections[0].before(panel);
    for (const section of sections) panel.append(section);
    button.setAttribute("role", "tab");
    button.setAttribute("aria-controls", panel.id);
    panels.set(id, panel);
  }
  const select = (id, focus = false) => {
    for (const button of buttons) {
      const active = button.dataset.tab === id;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      const panel = panels.get(button.dataset.tab);
      if (panel) panel.hidden = !active;
      if (active && focus) button.focus();
    }
  };
  navigation.hidden = false;
  navigation.setAttribute("role", "tablist");
  select(panels.has(navigation.dataset.activeTab) ? navigation.dataset.activeTab : buttons[0].dataset.tab);
  for (const button of buttons) {
    button.addEventListener("click", () => select(button.dataset.tab));
    button.addEventListener("keydown", event => {
      const index = buttons.indexOf(button);
      let next;
      if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
      else if (event.key === "ArrowLeft") next = (index + buttons.length - 1) % buttons.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = buttons.length - 1;
      else return;
      event.preventDefault();
      select(buttons[next].dataset.tab, true);
    });
  }
  const reveal = target => {
    for (const [id, panel] of panels) if (panel.contains(target)) select(id);
  };
  let revealingInvalid = false;
  container.addEventListener("invalid", event => {
    if (revealingInvalid) return;
    revealingInvalid = true;
    reveal(event.target);
    setTimeout(() => { revealingInvalid = false; }, 0);
  }, true);
  container.addEventListener("click", event => {
    const link = event.target.closest("[data-error-summary] a[href^='#']");
    if (!link) return;
    const target = document.getElementById(link.hash.slice(1));
    if (target) {
      reveal(target);
      event.preventDefault();
      (comboboxes.get(target) || target).focus();
      target.scrollIntoView({block: "center"});
    }
  });
} });

enhancer(root => { for (const field of within(root, ".field")) {
  const checkbox = field.querySelector(".change-control input[type='checkbox']");
  const input = [...field.querySelectorAll("input,textarea,select")].find(element => element !== checkbox);
  if (!checkbox || !input) continue;
  const update = () => { input.disabled = !checkbox.checked; };
  checkbox.addEventListener("change", update);
  update();
} });

const summary = document.querySelector("[data-error-summary]");
if (summary) summary.focus();

let picker = null;
enhancer(root => { for (const link of within(root, "[data-reference-picker]")) {
  link.addEventListener("click", event => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const popup = window.open(link.href, "skeleton-reference", "popup,width=760,height=650");
    if (!popup) return; // Normal navigation remains the fallback.
    picker = {popup, tableKey: link.dataset.tableKey, fieldName: link.dataset.fieldName,
              record: link.dataset.record || null, inputId: link.dataset.inputId};
    event.preventDefault();
  });
} });
window.addEventListener("message", event => {
  if (!picker || event.origin !== location.origin || event.source !== picker.popup) return;
  const message = event.data;
  if (!message || message.type !== "skeleton-reference" || message.table_key !== picker.tableKey ||
      message.field_name !== picker.fieldName || message.record !== picker.record ||
      typeof message.sysid !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(message.sysid)) return;
  const input = document.getElementById(picker.inputId);
  if (!input) return;
  const checkbox = input.closest(".field")?.querySelector(".change-control input[type='checkbox']");
  if (checkbox) { checkbox.checked = true; checkbox.dispatchEvent(new Event("change", {bubbles: true})); }
  input.value = message.sysid;
  input.dispatchEvent(new Event("change", {bubbles: true}));
  (comboboxes.get(input) || input).focus();
  picker.popup.close();
  picker = null;
});

// Link tabs (e.g. update steps) scroll horizontally on narrow screens: keep the current one visible.
enhancer(root => { for (const current of within(root, ".link-tabs [aria-current]")) {
  const strip = current.parentElement;
  strip.scrollLeft = Math.max(0, current.offsetLeft - strip.offsetLeft - 16);
} });

// Web push opt-in (#56): the section stays hidden without JavaScript or browser support.
enhancer(root => { for (const section of within(root, "[data-push-optin]")) {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !window.isSecureContext) continue;
  const enable = section.querySelector("[data-push-enable]");
  const disable = section.querySelector("[data-push-disable]");
  const status = section.querySelector("[data-push-status]");
  const token = document.querySelector("input[name=csrfmiddlewaretoken]")?.value || "";
  const post = (url, body) => fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-CSRFToken": token},
    body: JSON.stringify(body),
  });
  const key = section.dataset.pushKey.replace(/-/g, "+").replace(/_/g, "/");
  const applicationServerKey = Uint8Array.from(atob(key + "=".repeat((4 - key.length % 4) % 4)), c => c.charCodeAt(0));
  const show = subscribed => {
    enable.hidden = subscribed;
    disable.hidden = !subscribed;
  };
  section.hidden = false;
  navigator.serviceWorker.register(section.dataset.worker, {scope: "/"}).then(registration => {
    registration.pushManager.getSubscription().then(current => show(Boolean(current)));
    enable.addEventListener("click", async () => {
      try {
        const subscription = await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey});
        const response = await post(section.dataset.subscribeUrl, subscription.toJSON());
        if (!response.ok) throw new Error(String(response.status));
        status.textContent = "Push ativado neste navegador.";
        show(true);
      } catch (error) {
        status.textContent = "Não foi possível ativar o push neste navegador.";
      }
    });
    disable.addEventListener("click", async () => {
      const current = await registration.pushManager.getSubscription();
      if (current) {
        await post(section.dataset.unsubscribeUrl, {endpoint: current.endpoint});
        await current.unsubscribe();
      }
      status.textContent = "Push desativado neste navegador.";
      show(false);
    });
  });
} });

// Colour swatches: applied through the CSSOM, which a strict style-src allows (inline style attributes are not, #266).
enhancer(root => { for (const swatch of within(root, "[data-swatch]")) {
  swatch.style.background = swatch.dataset.swatch;
} });

// Double-submit guard (#474): a second submit of the same POST form is ignored until the page
// changes. Buttons are marked aria-disabled, never disabled: a disabled button would not send its
// name/value (forms with several actions). A form that answers with a file on the same page opts
// out with data-allow-resubmit.
// The button that sent the form also shows it is working (#817): aria-busy draws a spinning ring
// in place of its icon (site.css), and data-busy-label, when present, replaces its text.
const submitButtons = "button[type=submit], button:not([type]), input[type=submit]";
enhancer(root => { for (const form of within(root, "form")) {
  if ((form.getAttribute("method") || "get").toLowerCase() !== "post") continue;
  if (form.hasAttribute("data-allow-resubmit")) continue;
  form.addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    if (form.dataset.submitted === "1") {
      event.preventDefault();
      return;
    }
    form.dataset.submitted = "1";
    const sender = event.submitter || form.querySelector(submitButtons);
    // Disable after the browser has collected the form data, or the clicked button's value is lost.
    setTimeout(() => {
      for (const button of form.querySelectorAll(submitButtons)) {
        button.setAttribute("aria-disabled", "true");
        button.classList.add("is-submitting");
      }
      if (sender && sender.tagName === "BUTTON") {
        sender.setAttribute("aria-busy", "true");
        const label = sender.dataset.busyLabel;
        if (label) {
          sender.idleContent = [...sender.childNodes];
          sender.replaceChildren(document.createTextNode(label));
        }
      }
    }, 0);
  });
} });
// The follow-up of an update in the same click that approves it (#1492). The browser only lets a
// click open a window, and the agent's private address exists only after the approval: the button
// marked data-follow-up opens the window at once, and the page that comes next sends its
// form[data-follow-up-open] there. A refused approval has no such form, and the window closes.
// With the window blocked, or without JavaScript, that form is a button the person can press.
const followUpWindow = "skeleton-follow-up";
document.addEventListener("submit", event => {
  if (event.defaultPrevented || !event.submitter?.matches("[data-follow-up]")) return;
  try {
    sessionStorage.setItem(followUpWindow, "1");
    const opened = window.open("", followUpWindow);
    if (opened) opened.document.body.textContent = event.submitter.dataset.followUp;
  } catch { /* Storage or windows blocked, or the window of an earlier follow-up: the button remains. */ }
});
try {
  if (sessionStorage.getItem(followUpWindow)) {
    sessionStorage.removeItem(followUpWindow);
    const form = document.querySelector(`form[data-follow-up-open][target="${followUpWindow}"]`);
    if (form) HTMLFormElement.prototype.submit.call(form);
    else window.open("", followUpWindow)?.close();
  }
} catch { /* Without storage the page works the same, with its button. */ }
window.addEventListener("pageshow", () => {
  for (const form of document.querySelectorAll("form[data-submitted]")) {
    delete form.dataset.submitted;
    for (const button of form.querySelectorAll("[aria-disabled=true].is-submitting")) {
      button.removeAttribute("aria-disabled");
      button.removeAttribute("aria-busy");
      button.classList.remove("is-submitting");
      if (button.idleContent) {
        button.replaceChildren(...button.idleContent);
        delete button.idleContent;
      }
    }
  }
});

// An action confirmed by MFA or password (#1116): the confirmation page only confirms and comes
// back here; this page sends the action, under its notice "Concluindo a ação…". The form carries
// only a single-use token (the server keeps the fields). Without JavaScript, its "Continuar" button.
for (const form of document.querySelectorAll("form[data-resume-action]")) {
  if (typeof form.requestSubmit === "function") form.requestSubmit();
  else form.submit();
}

// Result messages (#1120): each one closes on its "X" and leaves by itself after 30 seconds. The
// count waits while the pointer or the focus is on the message, so it can be read to the end
// (WCAG 2.2.1). Closing it on the button puts the focus on the content.
// A message with "Desfazer" (#1260) becomes a toast at the bottom of the screen and leaves after 8 seconds;
// while it is on screen, Ctrl Z (Cmd Z on a Mac) presses its button, unless the focus is in a field (#1275).
const flashDelay = 30000;
const undoDelay = 8000;
document.addEventListener("keydown", (event) => {
  if (event.key.toLowerCase() !== "z" || !(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey) return;
  if (event.target.closest("input, textarea, select, [contenteditable]")) return;
  const toast = document.querySelector("[data-flash][data-undo]");
  const submit = toast && toast.querySelector("form button[type=submit], form button:not([type])");
  if (!submit) return;
  event.preventDefault();
  submit.click();
});
for (const message of document.querySelectorAll("[data-flash]")) {
  const undo = message.hasAttribute("data-undo");
  if (undo) message.classList.add("toast");
  let left = undo ? undoDelay : flashDelay;
  let started = Date.now();
  let timer = null;
  const close = () => {
    clearTimeout(timer);
    const list = message.closest("[data-flash-messages]");
    message.remove();
    if (list && !list.querySelector("[data-flash]")) list.remove();
  };
  const run = () => {
    if (timer || !message.isConnected || message.matches(":hover, :focus-within")) return;
    started = Date.now();
    timer = setTimeout(close, Math.max(left, undo ? 1500 : 3000));
  };
  const wait = () => {
    if (!timer) return;
    clearTimeout(timer);
    timer = null;
    left -= Date.now() - started;
  };
  const button = message.querySelector("[data-flash-close]");
  if (button) {
    button.addEventListener("click", () => {
      close();
      const main = document.querySelector("main");
      if (main) main.focus({preventScroll: true});
    });
  }
  message.addEventListener("mouseenter", wait);
  message.addEventListener("focusin", wait);
  message.addEventListener("mouseleave", run);
  message.addEventListener("focusout", () => setTimeout(run, 0));
  run();
}

// Organization identifier availability while the person types (#765). Only guidance: the server
// checks again when the form is saved, and without JavaScript the form works the same. One request
// per pause in typing; a newer request aborts the previous one.
enhancer(root => { for (const input of within(root, "input[data-slug-check]")) {
  const status = document.createElement("p");
  status.id = input.id + "_availability";
  status.className = "helptext";
  status.setAttribute("aria-live", "polite");
  const field = input.closest(".form-field");
  const help = field ? field.querySelector(".helptext") : null;
  (help || input).after(status);
  input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), status.id].filter(Boolean).join(" "));
  const refused = new Set(["taken", "format", "reserved"]);
  const show = (state, text) => {
    status.dataset.state = state;
    status.textContent = text;
    status.classList.toggle("text-fg-success", state === "available");
    status.classList.toggle("text-fg-danger", refused.has(state));
    if (refused.has(state)) input.setAttribute("aria-invalid", "true");
    else if (!field || !field.querySelector(".errorlist")) input.removeAttribute("aria-invalid");
    markCutIn(status); // Only called after the page has loaded, once markCutIn exists.
  };
  let timer = 0;
  let controller = null;
  let last = input.value.trim();
  const check = async () => {
    const value = input.value.trim();
    if (value === last) return;
    last = value;
    if (controller) controller.abort();
    controller = null;
    if (!value) {
      show("", "");
      return;
    }
    controller = new AbortController();
    show("checking", input.dataset.slugChecking || "");
    try {
      const url = new URL(input.dataset.slugCheck, window.location.origin);
      url.searchParams.set("slug", value);
      const response = await fetch(url, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        signal: controller.signal,
      });
      const body = await response.json();
      if (value !== input.value.trim()) return;
      show(response.ok ? body.status : "", response.ok || response.status === 429 ? body.message : "");
    } catch (error) {
      if (error.name !== "AbortError") show("", "");
    }
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(check, 350);
  });
  input.addEventListener("change", () => {
    clearTimeout(timer);
    check();
  });
} });

// Show/hide a secret (#952): data-reveal on a password input (skeleton.web.form_widgets.SecretInput).
// The labels come from the server (data-reveal-show/-hide); without JavaScript it is a plain password.
enhancer(root => { for (const input of within(root, "input[type=password][data-reveal]")) {
  const wrapper = document.createElement("span");
  wrapper.className = "secret-field";
  input.before(wrapper);
  wrapper.append(input);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "reveal-toggle";
  button.setAttribute("aria-pressed", "false");
  if (input.id) button.setAttribute("aria-controls", input.id);
  const show = input.dataset.revealShow || "Mostrar";
  const hide = input.dataset.revealHide || "Ocultar";
  const label = document.createElement("span");
  button.append(label);
  prependActionIcon(button, "eye");
  label.textContent = show;
  const conceal = () => {
    input.type = "password";
    label.textContent = show;
    button.setAttribute("aria-pressed", "false");
  };
  button.addEventListener("click", () => {
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    label.textContent = visible ? hide : show;
    button.setAttribute("aria-pressed", String(visible));
    input.focus();
  });
  // Never leave a secret readable when the form is sent or the page comes back from the cache.
  if (input.form) input.form.addEventListener("submit", conceal);
  window.addEventListener("pageshow", conceal);
  wrapper.append(button);
} });

// Lists of choices (#996): every select becomes one field where one types to filter and picks from
// the list right under it (WAI-ARIA combobox with list autocomplete). The select stays the real
// control: it keeps its name, value, required and disabled, is what the form sends and what other
// scripts read and listen to (change), and is shown as it is without JavaScript. The texts come
// from the server on this script's own tag (data-combobox-*).
// Server mode (#1348): with data-combobox-source="<route>" (skeleton.web.form_widgets.LiveSearch) the
// options come from the app's route while the person types: a pause of 250 ms, from 2 characters, by
// POST with the CSRF token (the term never goes into the URL), and a newer search cancels the older.
// The answer is data ({results: [{value, label, detail}], more}); every text goes in by textContent.
// A choice found becomes an <option> of the select, which stays the control sent; the server checks
// it again. Without the attribute the list is filtered in the browser, as before.
const uiTexts = (document.currentScript && document.currentScript.dataset) || {};
const uiText = (key, fallback, values = {}) =>
  (uiTexts[key] || fallback).replace(/\{(\w+)\}/g, (match, name) => (name in values ? String(values[name]) : match));
// Case, accents and separators do not count: "sao paulo" finds America/Sao_Paulo, and every word
// typed must appear, in any order ("silva joao" finds João Silva).
const fold = value => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
  .replace(/[_/.,;:()\-]+/g, " ").replace(/\s+/g, " ").trim();
const comboboxes = new WeakMap();
let comboboxSerial = 0;
const enhanceSelect = select => {
  if (comboboxes.has(select)) return;
  comboboxSerial += 1;
  const base = "combobox-" + comboboxSerial;
  const multiple = select.multiple;
  const source = select.dataset.comboboxSource || "";
  const wrapper = document.createElement("div");
  wrapper.className = (multiple ? "combobox combobox-multiple" : "combobox") + (source ? " combobox-search" : "");
  const input = document.createElement("input");
  input.type = "text";
  input.id = select.id ? select.id + "_combobox" : base + "-input";
  input.className = "combobox-input";
  input.autocomplete = "off";
  input.spellcheck = false;
  input.setAttribute("autocapitalize", "none");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  const popup = document.createElement("div");
  popup.className = "combobox-popup";
  popup.hidden = true;
  const list = document.createElement("ul");
  list.id = base + "-list";
  list.className = "combobox-list";
  list.setAttribute("role", "listbox");
  if (multiple) list.setAttribute("aria-multiselectable", "true");
  const empty = document.createElement("p");
  empty.className = "combobox-empty";
  empty.textContent = uiText("comboboxEmpty", "Nenhuma opção encontrada.");
  empty.hidden = true;
  const more = document.createElement("p");
  more.className = "combobox-more";
  more.textContent = uiText("comboboxMore", "Há mais resultados: continue digitando.");
  more.hidden = true;
  popup.append(list, empty, more);
  input.setAttribute("aria-controls", list.id);
  const status = document.createElement("span");
  status.className = "sr-only";
  status.setAttribute("aria-live", "polite");
  const chips = multiple ? document.createElement("ul") : null;
  if (chips) {
    chips.className = "combobox-chips";
    // The list's box is left out of the layout (display: contents): the roles keep it a list.
    chips.setAttribute("role", "list");
  }
  // A multiple choice keeps its chips inside the field (#1348): one box that looks like an input.
  const control = multiple ? document.createElement("div") : null;
  if (control) {
    control.className = "combobox-control";
    control.addEventListener("click", event => {
      if (event.target === control) input.focus();
    });
  }

  // The field's label and the server's error state move to the visible field.
  const label = select.id ? document.querySelector("label[for='" + CSS.escape(select.id) + "']") : null;
  if (label) label.htmlFor = input.id;
  for (const name of ["aria-label", "aria-labelledby", "aria-describedby", "aria-invalid"]) {
    if (select.hasAttribute(name)) input.setAttribute(name, select.getAttribute(name));
  }

  const entries = [];
  const byItem = new Map();
  let itemSerial = 0;
  const addOption = (option, group) => {
    if (multiple && option.value === "") return null;
    itemSerial += 1;
    const item = document.createElement("li");
    item.id = base + "-" + itemSerial;
    item.className = "combobox-option";
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(option.selected));
    const detail = option.dataset.detail || "";
    if (detail) {
      // The detail line (#1348) under the label: a code, a date, a masked document.
      const text = document.createElement("span");
      text.className = "combobox-option-text";
      const name = document.createElement("span");
      name.textContent = option.label;
      const extra = document.createElement("span");
      extra.className = "combobox-option-detail";
      extra.textContent = detail;
      text.append(name, extra);
      item.append(text);
    } else {
      item.textContent = option.label;
    }
    // In server mode the options drawn with the page are the suggestions shown before typing.
    const entry = {option, item, group, key: fold(option.label + " " + detail), initial: true};
    entries.push(entry);
    byItem.set(item, entry);
    list.append(item);
    return entry;
  };
  for (const child of select.children) {
    if (child.tagName === "OPTGROUP") {
      const heading = document.createElement("li");
      heading.className = "combobox-group";
      heading.setAttribute("role", "presentation");
      heading.textContent = child.label;
      list.append(heading);
      for (const option of child.children) if (option.tagName === "OPTION") addOption(option, heading);
    } else if (child.tagName === "OPTION") {
      addOption(child, null);
    }
  }
  const headings = [...list.querySelectorAll(".combobox-group")];

  let active = null;
  let typed = false;
  const isOpen = () => !popup.hidden;
  const choosable = entry => !entry.option.disabled;
  const shown = () => entries.filter(entry => !entry.item.hidden && choosable(entry));
  const reveal = item => {
    const top = item.offsetTop;
    const bottom = top + item.offsetHeight;
    if (top < popup.scrollTop) popup.scrollTop = top;
    else if (bottom > popup.scrollTop + popup.clientHeight) popup.scrollTop = bottom - popup.clientHeight;
  };
  const setActive = (entry, scroll = true) => {
    if (active) delete active.item.dataset.active;
    active = entry || null;
    if (active) {
      active.item.dataset.active = "";
      input.setAttribute("aria-activedescendant", active.item.id);
      if (scroll) reveal(active.item);
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  };
  const chip = entry => {
    const item = document.createElement("li");
    item.className = "combobox-chip";
    item.setAttribute("role", "listitem");
    const name = document.createElement("span");
    name.textContent = entry.option.label;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "combobox-chip-remove";
    remove.setAttribute("aria-label", uiText("comboboxRemove", "Remover {label}", {label: entry.option.label}));
    remove.textContent = "×";
    remove.disabled = select.disabled || entry.option.disabled;
    remove.addEventListener("click", () => {
      entry.option.selected = false;
      changed();
      input.focus();
    });
    item.append(name, remove);
    return item;
  };
  // Show what the select holds: its option in the field (an empty value as the placeholder), or
  // the chips of a multiple choice.
  const showChoice = () => {
    typed = false;
    input.setCustomValidity("");
    for (const entry of entries) {
      entry.item.setAttribute("aria-selected", String(entry.option.selected));
      if (entry.option.disabled) entry.item.setAttribute("aria-disabled", "true");
      else entry.item.removeAttribute("aria-disabled");
    }
    if (multiple) {
      // While a server search is open, choosing keeps the term and its results (#1348).
      if (!(source && isOpen())) input.value = "";
      else typed = true;
      input.placeholder = uiText("comboboxPlaceholder", "Digite para buscar");
      chips.replaceChildren(...entries.filter(entry => entry.option.selected).map(chip));
      // A chip more or less changes the height of the field: the open list follows it.
      if (isOpen()) place();
      return;
    }
    const current = select.selectedOptions[0];
    const blank = !current || current.value === "";
    input.value = blank ? "" : current.label;
    input.placeholder = current && blank ? current.label : "";
  };
  const filter = query => {
    const words = query ? query.split(" ") : [];
    let count = 0;
    for (const entry of entries) {
      const match = words.every(word => entry.key.includes(word));
      entry.item.hidden = !match;
      if (match) count += 1;
    }
    for (const heading of headings) {
      heading.hidden = !entries.some(entry => entry.group === heading && !entry.item.hidden);
    }
    list.hidden = count === 0;
    empty.hidden = count > 0;
    return count;
  };
  let announcement = 0;
  const announce = count => {
    clearTimeout(announcement);
    announcement = setTimeout(() => {
      status.textContent = count === 0
        ? uiText("comboboxEmpty", "Nenhuma opção encontrada.")
        : count === 1 ? uiText("comboboxCountOne", "1 opção") : uiText("comboboxCount", "{count} opções", {count});
    }, 500);
  };
  // The list floats over the page (fixed), so a table or panel that scrolls never cuts it.
  const place = () => {
    const box = (control || input).getBoundingClientRect();
    const below = window.innerHeight - box.bottom - 8;
    const above = box.top - 8;
    const up = below < 200 && above > below;
    popup.style.left = box.left + "px";
    popup.style.width = box.width + "px";
    popup.style.maxHeight = Math.max(120, Math.min(320, up ? above : below)) + "px";
    popup.style.top = up ? "" : box.bottom + 4 + "px";
    popup.style.bottom = up ? window.innerHeight - box.top + 4 + "px" : "";
  };
  const open = () => {
    if (isOpen() || input.disabled) return;
    popup.hidden = false;
    input.setAttribute("aria-expanded", "true");
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
  };
  const close = () => {
    if (!isOpen()) return;
    popup.hidden = true;
    input.setAttribute("aria-expanded", "false");
    setActive(null);
    window.removeEventListener("scroll", place, true);
    window.removeEventListener("resize", place);
  };
  const showAll = () => {
    if (source) {
      suggestions("");
      open();
      setActive(shown()[0]);
      return;
    }
    filter("");
    open();
    const current = multiple ? null : entries.find(entry => entry.option.selected && choosable(entry));
    setActive(current || shown()[0]);
  };
  const changed = () => {
    select.dispatchEvent(new Event("input", {bubbles: true}));
    select.dispatchEvent(new Event("change", {bubbles: true}));
  };
  const choose = entry => {
    if (!entry || !choosable(entry)) return;
    if (multiple) {
      entry.option.selected = !entry.option.selected;
      changed();
      if (!source) filter("");
      setActive(entry, false);
      return;
    }
    const before = select.value;
    entry.option.selected = true;
    close();
    if (select.value !== before) changed();
    else showChoice();
  };
  // Leaving the field never sends typed text: it goes back to the choice, or, when the text was
  // erased, to the empty option if the list has one.
  const leave = () => {
    close();
    if (!typed) return;
    if (!multiple && input.value.trim() === "") {
      const blank = entries.find(entry => entry.option.value === "" && choosable(entry));
      if (blank && !blank.option.selected) {
        choose(blank);
        return;
      }
    }
    showChoice();
  };

  select.addEventListener("change", showChoice);
  if (select.form) select.form.addEventListener("reset", () => setTimeout(showChoice, 0));
  input.addEventListener("click", () => {
    if (!isOpen()) showAll();
  });
  // Server mode (#1348). The suggestions drawn with the page answer a term shorter than 2
  // characters; a longer one goes to the route after a pause.
  const suggestions = query => {
    more.hidden = true;
    let count = filter(fold(query));
    for (const entry of entries) {
      if (!entry.initial && !entry.item.hidden) {
        entry.item.hidden = true;
        count -= 1;
      }
    }
    list.hidden = count === 0;
    empty.textContent = query.trim().length
      ? uiText("comboboxShort", "Digite ao menos 2 caracteres para buscar.")
      : uiText("comboboxPlaceholder", "Digite para buscar");
    empty.hidden = count > 0;
    return count;
  };
  const csrfToken = () => {
    const field = (select.form && select.form.querySelector("input[name=csrfmiddlewaretoken]"))
      || document.querySelector("input[name=csrfmiddlewaretoken]");
    return field ? field.value : "";
  };
  // Show the results in their order. The options of an earlier search that are neither chosen nor
  // suggestions leave the select; a result already there (a current choice) is reused.
  const showResults = results => {
    const wanted = new Set(results.map(result => result.value));
    for (let index = entries.length - 1; index >= 0; index -= 1) {
      const entry = entries[index];
      if (entry.initial || entry.option.selected || wanted.has(entry.option.value)) continue;
      byItem.delete(entry.item);
      entry.item.remove();
      entry.option.remove();
      entries.splice(index, 1);
    }
    for (const entry of entries) entry.item.hidden = true;
    const order = [];
    for (const result of results) {
      let entry = entries.find(item => item.option.value === result.value);
      if (!entry) {
        const option = new Option(result.label, result.value);
        if (result.detail) option.dataset.detail = result.detail;
        select.append(option);
        entry = addOption(option, null);
        if (!entry) continue;
        entry.initial = false;
      }
      entry.item.hidden = false;
      list.append(entry.item);
      order.push(entry);
    }
    list.hidden = order.length === 0;
    empty.textContent = uiText("comboboxEmpty", "Nenhuma opção encontrada.");
    empty.hidden = order.length > 0;
    return order.length;
  };
  let pending = null;
  let pause = 0;
  const ask = async query => {
    if (pending) pending.abort();
    const request = new AbortController();
    pending = request;
    const body = new FormData();
    body.append("q", query);
    const token = csrfToken();
    if (token) body.append("csrfmiddlewaretoken", token);
    wrapper.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(source, {
        method: "POST",
        body,
        credentials: "same-origin",
        headers: {Accept: "application/json"},
        signal: request.signal,
      });
      if (!response.ok) throw new Error("search " + response.status);
      const data = await response.json();
      if (pending !== request || input.value.trim() !== query) return;
      const results = (Array.isArray(data.results) ? data.results : [])
        .filter(result => result && result.value !== undefined && result.value !== null)
        .map(result => ({value: String(result.value), label: String(result.label ?? result.value), detail: String(result.detail ?? "")}));
      const count = showResults(results);
      more.hidden = !data.more;
      setActive(shown()[0]);
      announce(count);
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (pending !== request) return;
      list.hidden = true;
      more.hidden = true;
      empty.textContent = uiText("comboboxFailed", "Não foi possível buscar agora. Tente de novo.");
      empty.hidden = false;
      setActive(null);
    } finally {
      if (pending === request) {
        pending = null;
        wrapper.removeAttribute("aria-busy");
      }
    }
  };
  const search = () => {
    typed = true;
    if (source) {
      const query = input.value.trim();
      clearTimeout(pause);
      open();
      if (query.length < 2) {
        if (pending) pending.abort();
        pending = null;
        wrapper.removeAttribute("aria-busy");
        const count = suggestions(query);
        setActive(shown()[0]);
        announce(count);
        return;
      }
      empty.textContent = uiText("comboboxSearching", "Buscando…");
      empty.hidden = !list.hidden;
      pause = setTimeout(() => ask(query), 250);
      return;
    }
    const count = filter(fold(input.value));
    open();
    setActive(shown()[0]);
    announce(count);
  };
  input.addEventListener("input", search);
  // The text of the current choice is not a search: the first key typed replaces it, and the
  // first deletion clears it.
  const startTyping = event => {
    if (typed || multiple || input.value === "") return;
    input.value = "";
    if (event.type === "beforeinput" && event.inputType.startsWith("delete")) {
      event.preventDefault();
      search();
    }
  };
  input.addEventListener("beforeinput", event => {
    if (event.inputType !== "insertCompositionText") startTyping(event);
  });
  input.addEventListener("compositionstart", startTyping);
  input.addEventListener("keydown", event => {
    const move = step => {
      const items = shown();
      if (!items.length) return;
      const index = active ? items.indexOf(active) : -1;
      const next = index < 0 ? (step > 0 ? 0 : items.length - 1) : Math.min(items.length - 1, Math.max(0, index + step));
      setActive(items[next]);
    };
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        if (!isOpen()) {
          if (typed) open();
          else showAll();
        } else if (!event.altKey) move(1);
        break;
      case "ArrowUp":
        event.preventDefault();
        if (!isOpen()) showAll();
        else if (event.altKey) close();
        else move(-1);
        break;
      case "PageDown":
      case "PageUp":
        if (isOpen()) {
          event.preventDefault();
          move(event.key === "PageDown" ? 10 : -10);
        }
        break;
      case "Enter":
        // Enter picks the highlighted option; it only sends the form once nothing is pending.
        if (isOpen()) {
          event.preventDefault();
          if (active) choose(active);
        } else if (typed) {
          event.preventDefault();
          open();
        }
        break;
      case "Escape":
        if (isOpen() || typed) {
          event.preventDefault();
          event.stopPropagation();
          clearTimeout(pause);
          if (pending) pending.abort();
          close();
          showChoice();
        }
        break;
      case "Backspace":
        if (multiple && input.value === "") {
          const last = entries.filter(entry => entry.option.selected && choosable(entry)).pop();
          if (last) {
            event.preventDefault();
            last.option.selected = false;
            changed();
          }
        }
        break;
      case "Tab":
        close();
        break;
    }
  });
  wrapper.addEventListener("focusout", event => {
    if (!wrapper.contains(event.relatedTarget)) leave();
  });
  popup.addEventListener("mousedown", event => event.preventDefault());
  list.addEventListener("click", event => {
    const item = event.target.closest("[role=option]");
    if (item) choose(byItem.get(item));
  });
  list.addEventListener("mousemove", event => {
    const item = event.target.closest("[role=option]");
    const entry = item && byItem.get(item);
    if (entry && entry !== active && choosable(entry)) setActive(entry, false);
  });

  // disabled and required stay on the select (bulk edit's "change" box, show_when): follow them.
  const sync = () => {
    input.disabled = select.disabled;
    if (select.required) input.setAttribute("aria-required", "true");
    else input.removeAttribute("aria-required");
    if (!select.required) input.setCustomValidity("");
    if (select.disabled) close();
    if (chips) for (const button of chips.querySelectorAll("button")) button.disabled = select.disabled;
  };
  new MutationObserver(sync).observe(select, {attributes: true, attributeFilter: ["disabled", "required"]});
  // The browser checks the hidden select on submit; its message is shown on the visible field.
  select.addEventListener("invalid", event => {
    event.preventDefault();
    // Only the first invalid field of the form speaks, as the browser does.
    const form = select.form;
    const first = form && [...form.elements].find(element => element.willValidate && !element.validity.valid);
    input.setCustomValidity(select.validationMessage);
    if (!form || first === select) setTimeout(() => input.reportValidity(), 0);
  });

  select.before(wrapper);
  if (control) {
    control.append(chips, input);
    wrapper.append(control, popup, status);
  } else {
    wrapper.append(input, popup, status);
  }
  wrapper.append(select);
  select.hidden = true;
  select.tabIndex = -1;
  comboboxes.set(select, input);
  sync();
  showChoice();
};
enhancer(root => { for (const select of within(root, "select")) enhanceSelect(select); });
// A link to a field (error summary, #id) lands on the visible field of a list of choices.
document.addEventListener("click", event => {
  const link = event.target instanceof Element && event.target.closest("a[href^='#']");
  if (!link || event.defaultPrevented || link.hash.length < 2) return;
  const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
  const input = target && comboboxes.get(target);
  if (!input) return;
  event.preventDefault();
  input.focus();
  input.scrollIntoView({block: "center"});
});

// Filtering a list while typing (#1348): <form method="post" data-live-search="<id of a region>">
// with the field of components/search-field.html (data-live-search-input). The form is sent as the
// person types (a pause of 300 ms, from 2 characters or with the field emptied) by POST with its own
// CSRF token, so the term never goes into the URL; the page that comes back is the one the form
// would give, and its region with that id replaces this one (and is enhanced again). A select or a date of the same form
// sends it as soon as it changes. Without JavaScript, Enter or the magnifier sends the form.
// From the field, ↓ goes to the first link or button of the region, ↑/↓ move between them and
// Esc goes back to the field (a second Esc empties it). The status line under the field says
// "Resultados atualizados." to screen readers, never the term.
const liveSearchItems = form => {
  const region = document.getElementById(form.dataset.liveSearch);
  if (!region) return [];
  return [...region.querySelectorAll("[data-live-option], tbody a[href], tbody button:not([disabled]), li a[href]")]
    .filter(element => element.getClientRects().length);
};
const liveSearchForms = new WeakSet();
const wireLiveSearch = form => {
  if (liveSearchForms.has(form)) return;
  liveSearchForms.add(form);
  const input = form.querySelector("[data-live-search-input]");
  if (!input || !window.fetch || !window.DOMParser) return;
  const status = form.querySelector("[data-live-search-status]");
  let timer = 0;
  let pending = null;
  let last = input.value.trim();
  const send = async () => {
    const term = input.value.trim();
    if (term.length === 1) return;
    last = term;
    if (pending) pending.abort();
    const request = new AbortController();
    pending = request;
    const region = document.getElementById(form.dataset.liveSearch);
    if (region) region.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(form.getAttribute("action") || window.location.href, {
        method: "POST",
        body: new FormData(form),
        credentials: "same-origin",
        headers: {Accept: "text/html"},
        signal: request.signal,
      });
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const fresh = page.getElementById(form.dataset.liveSearch);
      const current = document.getElementById(form.dataset.liveSearch);
      if (fresh && current && pending === request) {
        const copy = document.importNode(fresh, true);
        copy.dataset.liveRegion = "";
        current.replaceWith(copy);
        enhance(copy);
        if (status) {
          status.textContent = "";
          setTimeout(() => { status.textContent = status.dataset.done || ""; }, 50);
        }
      }
    } catch (error) {
      // Offline, aborted or the session ended: Enter still sends the form.
    } finally {
      if (pending === request) {
        pending = null;
        const now = document.getElementById(form.dataset.liveSearch);
        if (now) now.removeAttribute("aria-busy");
      }
    }
  };
  const region = document.getElementById(form.dataset.liveSearch);
  if (region) region.dataset.liveRegion = "";
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (input.value.trim() !== last) send();
    }, 300);
  });
  for (const other of form.querySelectorAll("select, input[type=date]")) other.addEventListener("change", () => send());
  input.addEventListener("keydown", event => {
    if (event.key === "ArrowDown") {
      const first = liveSearchItems(form)[0];
      if (first) {
        event.preventDefault();
        first.focus();
      }
    } else if (event.key === "Escape" && input.value) {
      event.preventDefault();
      input.value = "";
      clearTimeout(timer);
      send();
    } else if (event.key === "Enter" && !event.isComposing) {
      // Enter searches at once, in place; data-live-search-enter="submit" lets it send the form.
      clearTimeout(timer);
      if (form.dataset.liveSearchEnter !== "submit") {
        event.preventDefault();
        send();
      }
    }
  });
  document.addEventListener("keydown", event => {
    if (event.target === input || event.defaultPrevented) return;
    const items = liveSearchItems(form);
    const index = items.indexOf(document.activeElement);
    if (index === -1) return;
    if (event.key === "ArrowDown" && index < items.length - 1) {
      event.preventDefault();
      items[index + 1].focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      (index === 0 ? input : items[index - 1]).focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      input.focus();
    }
  });
};
enhancer(root => { for (const form of within(root, "form[data-live-search]")) wireLiveSearch(form); });

// Conditional fields (#953): data-show-when="controller=value|value" on a control shows its field
// only while the controller (another field of the same form) has one of the values. A hidden field
// loses `required` while hidden; the server decides what each field means for each choice.
const controllerValues = (form, name) => {
  const controls = [...form.elements].filter(element => element.name === name);
  if (!controls.length) return null;
  const values = [];
  for (const control of controls) {
    if (control.type === "radio" || control.type === "checkbox") {
      if (control.checked) values.push(control.value);
    } else if (control.tagName === "SELECT" && control.multiple) {
      values.push(...[...control.selectedOptions].map(option => option.value));
    } else {
      values.push(control.value);
    }
  }
  return values;
};
enhancer(root => { for (const control of within(root, "[data-show-when]")) {
  const form = control.form;
  const field = control.closest(".form-field, .field");
  const rule = control.dataset.showWhen;
  const separator = rule.indexOf("=");
  if (!form || !field || separator < 1) continue;
  const name = rule.slice(0, separator);
  const accepted = rule.slice(separator + 1).split("|");
  const inputs = [...field.querySelectorAll("input, select, textarea")];
  const update = () => {
    const current = controllerValues(form, name);
    if (current === null) return;
    const visible = current.some(value => accepted.includes(value));
    field.hidden = !visible;
    // A section whose fields are all hidden goes away with its legend.
    const section = field.parentElement && field.parentElement.closest("fieldset.form-section");
    if (section && section !== field) {
      const fields = [...section.querySelectorAll(".form-field, .field")].filter(item => item !== section);
      section.hidden = fields.length > 0 && fields.every(item => item.hidden);
    }
    for (const input of inputs) {
      if (!visible && input.required) {
        input.dataset.requiredWhenShown = "";
        input.required = false;
      } else if (visible && "requiredWhenShown" in input.dataset) {
        input.required = true;
        delete input.dataset.requiredWhenShown;
      }
    }
  };
  form.addEventListener("change", event => {
    if (event.target.name === name) update();
  });
  update();
} });

// Character counter (#954) for every textarea with a limit; without JavaScript the help says it.
enhancer(root => { for (const area of within(root, "textarea[maxlength]")) {
  const limit = Number(area.getAttribute("maxlength"));
  if (!limit) continue;
  const counter = document.createElement("span");
  counter.className = "char-counter";
  counter.id = (area.id || area.name) + "_counter";
  area.after(counter);
  area.setAttribute("aria-describedby", [area.getAttribute("aria-describedby"), counter.id].filter(Boolean).join(" "));
  const update = () => {
    const used = area.value.length;
    counter.textContent = used.toLocaleString("pt-BR") + " de " + limit.toLocaleString("pt-BR") + " caracteres";
    // Read out only near the limit, not on every key.
    counter.setAttribute("aria-live", used >= limit * 0.9 ? "polite" : "off");
    if (used > limit) counter.dataset.over = "";
    else delete counter.dataset.over;
  };
  area.addEventListener("input", update);
  update();
} });

// Text cut to one line (#1097): in a field that shares its row with others, the label, help and
// error stay on one line (site.css) and end in an ellipsis when they do not fit. The whole text goes
// to the title, so it shows on hover; screen readers read the text itself, which the page keeps
// whole. A ResizeObserver catches every change of width, including a section shown by show_when.
const sharedRowField = ":where(.form-grid, .section-fields) > [class*='field-span-']:not(.field-span-12)";
const cutParts = ".field-label, label, legend, dt, .read-only-label, .helptext, .help, .errorlist > li";
const markCut = element => {
  if (element.clientWidth && element.scrollWidth > element.clientWidth + 1) {
    if (element.hasAttribute("title") && element.dataset.cut === undefined) return;
    element.title = element.textContent.replace(/\s+/g, " ").trim();
    element.dataset.cut = "";
  } else if (element.dataset.cut !== undefined) {
    element.removeAttribute("title");
    delete element.dataset.cut;
  }
};
const markFieldCut = field => {
  for (const part of field.querySelectorAll(cutParts)) markCut(part);
};
const cutObserver = "ResizeObserver" in window
  ? new ResizeObserver(entries => { for (const entry of entries) markFieldCut(entry.target); })
  : null;
enhancer(root => { for (const field of within(root, sharedRowField)) {
  if (cutObserver) cutObserver.observe(field);
  else markFieldCut(field);
} });
const markCutIn = element => {
  const field = element && element.closest(sharedRowField);
  if (field) markFieldCut(field);
};

// Validation when leaving a field (#944): the browser's own format checks (type, pattern, min/max,
// length) shown under the field when the person leaves it, never while typing and never for an
// empty field on the way past. Once shown, it is checked on every key and goes away when fixed.
// The server still validates everything on submit.
const checkable = "input:not([type=hidden], [type=checkbox], [type=radio], [type=submit], [type=button], [type=file], [type=search], [role=combobox]), textarea";
const clientList = input => {
  const field = input.closest(".form-field, .field");
  return field ? field.querySelector("ul.errorlist[data-client]") : null;
};
const helpOf = field => field.querySelector(":scope > .helptext, :scope > .help, :scope > fieldset > .helptext");
const showClientError = input => {
  const field = input.closest(".form-field, .field");
  if (!field || input.validity.valid || input.validity.valueMissing) return;
  let list = clientList(input);
  if (!list) {
    list = document.createElement("ul");
    list.className = "errorlist";
    list.dataset.client = "";
    list.id = (input.id || input.name) + "_client_error";
    list.setAttribute("aria-live", "polite");
    list.append(document.createElement("li"));
    const help = helpOf(field);
    if (help) help.hidden = true;
    (help || input.closest(".secret-field") || input).after(list);
    input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), list.id].filter(Boolean).join(" "));
  }
  list.firstChild.textContent = input.validationMessage;
  input.setAttribute("aria-invalid", "true");
  markCutIn(list);
};
const clearClientError = input => {
  const list = clientList(input);
  if (!list) return;
  const field = input.closest(".form-field, .field");
  const help = helpOf(field);
  if (help) help.hidden = false;
  input.setAttribute("aria-describedby", (input.getAttribute("aria-describedby") || "").split(" ").filter(id => id && id !== list.id).join(" "));
  list.remove();
  if (!field.querySelector("ul.errorlist")) input.removeAttribute("aria-invalid");
};
document.addEventListener("focusout", event => {
  const input = event.target;
  if (!(input instanceof Element) || !input.matches(checkable) || !input.form || input.value === "") return;
  showClientError(input);
});
document.addEventListener("input", event => {
  const input = event.target;
  if (!(input instanceof Element) || !input.matches(checkable) || !clientList(input)) return;
  if (input.validity.valid || input.validity.valueMissing) clearClientError(input);
  else showClientError(input);
});

// Unsaved changes (#944): a form marked data-warn-unsaved asks before the page is left with edits.
enhancer(root => { for (const form of within(root, "form[data-warn-unsaved]")) {
  let dirty = false;
  // Typing in a list of choices only filters it; the choice itself comes as the select's change.
  const touch = event => {
    if (!event.target.matches("[role=combobox]")) dirty = true;
  };
  form.addEventListener("input", touch);
  form.addEventListener("change", touch);
  form.addEventListener("submit", () => { dirty = false; });
  window.addEventListener("beforeunload", event => {
    if (!dirty) return;
    event.preventDefault();
    event.returnValue = "";
  });
} });

// One-time code of MFA (#1118): input[data-otp] is drawn as its places, two groups of three
// underlines, each digit shown as a large asterisk. The input stays the real control (read by
// screen readers, sent with the form) and lies over the drawing, transparent; only digits go in.
// It takes no digit beyond its places. Where the server also accepts a recovery code (8 digits), it sends
// data-otp-recovery/-app, the labels of a button that changes the field to two groups of four and back
// (#1523). A refused code is not sent back into the places: the field opens empty for another one, and the
// error leaves with its first digit (or with the button), since it says nothing about the new code.
// Without JavaScript, the tall field itself, with the maxlength of the longest code.
enhancer(root => { for (const input of within(root, "input[data-otp]")) {
  const size = Number(input.dataset.otp) || 6;
  const longest = Number(input.getAttribute("maxlength")) || size;
  const {otpRecovery, otpApp} = input.dataset;
  // A recovery code sent back with an error keeps its own places.
  let recovery = Boolean(otpRecovery) && input.value.replace(/\D/g, "").length > size;
  const note = input.parentElement.querySelector(":scope > .errorlist, :scope > .helptext");
  if (input.getAttribute("aria-invalid") === "true") input.value = "";
  // The message only turns invisible (site.css), so the page does not move under the person typing.
  const forgive = () => {
    if (input.getAttribute("aria-invalid") !== "true") return;
    input.removeAttribute("aria-invalid");
    input.removeAttribute("aria-describedby");
  };
  // The limit is counted in digits below: a pasted "123 456" would lose its last one to maxlength.
  input.removeAttribute("maxlength");
  const box = document.createElement("div");
  box.className = "otp";
  const slots = document.createElement("div");
  slots.className = "otp-slots";
  slots.setAttribute("aria-hidden", "true");
  input.before(box);
  box.append(slots, input);
  input.placeholder = "";
  let drawn = 0;
  const draw = () => {
    const count = recovery ? longest : size;
    const digits = input.value.replace(/\D/g, "").slice(0, count);
    if (digits !== input.value) input.value = digits;
    if (count !== drawn) {
      drawn = count;
      const half = Math.ceil(count / 2);
      slots.replaceChildren(...[0, 1].map(group => {
        const element = document.createElement("span");
        element.className = "otp-group";
        const length = group ? count - half : half;
        for (let index = 0; index < length; index++) {
          const slot = document.createElement("span");
          slot.className = "otp-slot";
          element.append(slot);
        }
        return element;
      }));
    }
    const focused = document.activeElement === input;
    slots.querySelectorAll(".otp-slot").forEach((slot, index) => {
      slot.classList.toggle("is-filled", index < digits.length);
      slot.classList.toggle("is-current", focused && index === Math.min(digits.length, count - 1));
    });
  };
  for (const name of ["input", "focus", "blur"]) input.addEventListener(name, draw);
  input.addEventListener("input", () => { if (input.value) forgive(); });
  // The caret is not drawn: it always stays at the end, where the next digit goes.
  const toEnd = () => input.setSelectionRange(input.value.length, input.value.length);
  input.addEventListener("keyup", toEnd);
  input.addEventListener("click", toEnd);
  if (otpRecovery) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "otp-switch";
    if (input.id) button.setAttribute("aria-controls", input.id);
    const name = () => { button.textContent = recovery ? otpApp : otpRecovery; };
    button.addEventListener("click", () => {
      recovery = !recovery;
      input.value = "";
      forgive();
      name();
      draw();
      input.focus();
    });
    name();
    (note || box).after(button);
  }
  draw();
} });

// Deferred regions (#1162): {% deferred_region %} draws a placeholder ("Carregando…") and this script
// puts the answer of its route in its place. The route answers only the region when asked with
// X-Skeleton-Fragment and marks the answer with the same header; anything else (an error, a full
// page) shows the error block the server left in the region's <template>, with "Tentar novamente".
// A redirect elsewhere means the session or the access changed: the page is loaded again, so its
// own guard decides (entry, MFA). Inserted HTML never runs scripts (innerHTML of a <template>), and
// the enhancements above run on it. data-deferred-refresh reloads a shown region every so often,
// only while the page is visible and the focus is not inside it.
const regions = new WeakMap();
const regionStatus = document.createElement("div");
regionStatus.className = "sr-only";
regionStatus.setAttribute("role", "status");
const announceRegions = region => {
  if (document.querySelector(".deferred-region[aria-busy=true]")) return;
  if (!regionStatus.isConnected) document.body.append(regionStatus);
  regionStatus.textContent = region.dataset.deferredDone || "";
};
const loadRegion = async (region, {quiet = false} = {}) => {
  const state = regions.get(region);
  if (!state || state.loading) return;
  state.loading = true;
  clearTimeout(state.refreshTimer);
  if (!quiet) {
    region.setAttribute("aria-busy", "true");
    region.replaceChildren(state.loading_markup.cloneNode(true));
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Number(region.dataset.deferredTimeout) || 15000);
  let shown = false;
  try {
    const url = new URL(region.dataset.deferredUrl, location.origin);
    if (url.origin !== location.origin) throw new Error("origin");
    const response = await fetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      headers: {"X-Skeleton-Fragment": "1", Accept: "text/html"},
      signal: controller.signal,
    });
    if (response.redirected && new URL(response.url).pathname !== url.pathname) {
      location.reload();
      return;
    }
    if (!response.ok || response.headers.get("X-Skeleton-Fragment") !== "1") throw new Error(String(response.status));
    const content = document.createElement("template");
    content.innerHTML = await response.text();
    const hadFocus = region.contains(document.activeElement);
    // A panel with nothing to show now (#1166) answers empty: its frame goes away with it.
    const frame = region.closest("[data-deferred-frame]");
    if (frame) frame.hidden = !content.content.textContent.trim() && !content.content.querySelector("*:not(template)");
    region.replaceChildren(content.content);
    shown = true;
    state.shown = true;
    // A region may answer with its own error (an agent that did not respond, #1165) and offer it.
    for (const button of region.querySelectorAll("[data-deferred-retry]")) {
      button.addEventListener("click", () => loadRegion(region));
    }
    enhance(region);
    if (typeof window.initFlowbite === "function") window.initFlowbite();
    if (hadFocus) {
      region.tabIndex = -1;
      region.focus({preventScroll: true});
    }
  } catch (error) {
    // A failed refresh keeps what is shown; the next one tries again.
    if (!(quiet && state.shown)) {
      region.replaceChildren(state.failure.cloneNode(true));
      for (const button of region.querySelectorAll("[data-deferred-retry]")) {
        button.addEventListener("click", () => loadRegion(region));
      }
    }
  } finally {
    clearTimeout(timer);
    state.loading = false;
    region.removeAttribute("aria-busy");
    if (shown && !quiet) announceRegions(region);
    scheduleRegion(region);
  }
};
const scheduleRegion = region => {
  const state = regions.get(region);
  const every = Number(region.dataset.deferredRefresh) || 0;
  if (!state || !state.shown || every < 5000) return;
  state.refreshTimer = setTimeout(() => {
    if (!region.isConnected) return;
    if (document.hidden || region.contains(document.activeElement)) return scheduleRegion(region);
    loadRegion(region, {quiet: true});
  }, every);
};
enhancer(root => { for (const region of within(root, ".deferred-region[data-deferred-url]")) {
  if (regions.has(region)) continue;
  const failure = region.querySelector(":scope > template[data-deferred-failure]");
  const loading = region.querySelector(":scope > .deferred-loading");
  if (!failure || !loading) continue;
  regions.set(region, {failure: failure.content, loading_markup: loading.cloneNode(true), loading: false, shown: false});
  loadRegion(region);
} });

// Long operations (#1163): {% operation_status %} draws the "em andamento" box and this script asks
// its status route for {state, message, next_url} at growing intervals (1 s up to 5 s), skipping
// while the page is hidden. Each message goes in as text, never as HTML. When the operation ends,
// the page opens next_url (a local path only) or reloads; a failure without next_url shows the
// message with "Tentar novamente". Status routes that cannot be read five times in a row stop the
// polling with the same block; a redirect (session, recent authentication) reloads the page.
const operationPath = value => typeof value === "string" && value.startsWith("/") && !value.startsWith("//") && !value.includes("\\") ? value : null;
const followOperation = box => {
  const failure = box.querySelector(":scope > template[data-operation-failure]");
  const progress = box.querySelector(":scope > .message");
  const text = progress && progress.querySelector("[data-operation-message]");
  if (!failure || !text) return;
  let delay = 1000;
  let misses = 0;
  const fail = message => {
    const block = failure.content.cloneNode(true);
    const slot = block.querySelector("[data-operation-message]");
    if (slot) slot.textContent = message || box.dataset.operationLost || "";
    for (const button of block.querySelectorAll("[data-operation-retry]")) {
      button.addEventListener("click", () => location.reload());
    }
    box.replaceChildren(progress, block);
    progress.hidden = true;
  };
  const ask = async () => {
    if (!box.isConnected) return;
    if (document.hidden) return later();
    try {
      const url = new URL(box.dataset.operationUrl, location.origin);
      if (url.origin !== location.origin) throw new Error("origin");
      const response = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        headers: {"X-Skeleton-Fragment": "1", Accept: "application/json"},
      });
      if (response.redirected) {
        location.reload();
        return;
      }
      if (response.status === 503 && box.dataset.operationMaintenance) {
        // The operation itself keeps the site in maintenance (#1492): it goes on, so keep asking.
        text.textContent = box.dataset.operationMaintenance;
        misses = 0;
        return later();
      }
      if (!response.ok) throw new Error(String(response.status));
      const status = await response.json();
      if (typeof status.message === "string" && status.message) text.textContent = status.message;
      misses = 0;
      if (status.state === "done" || status.state === "failed") {
        const next = operationPath(status.next_url);
        if (next) {
          const target = new URL(next, location.origin);
          if (target.pathname + target.search === location.pathname + location.search) location.reload();
          else location.assign(target);
        } else if (status.state === "failed") fail(status.message);
        else location.reload();
        return;
      }
    } catch (error) {
      misses += 1;
      if (misses >= 5) return fail("");
    }
    later();
  };
  const later = () => {
    setTimeout(ask, delay);
    delay = Math.min(5000, Math.round(delay * 1.5));
  };
  later();
};
const operations = new WeakSet();
enhancer(root => { for (const box of within(root, ".operation-status[data-operation-url]")) {
  if (operations.has(box)) continue;
  operations.add(box);
  followOperation(box);
} });

enhance(document);

// Initial focus (#1098): a page opens with the focus where the person starts. In this order: the
// error summary (above), a #fragment in the address (the browser's own), an element of the content
// marked autofocus, the first field of the first form one fills in (a POST form, or a GET form with
// a single field, such as a search) and, when the content has only buttons, its action button
// (Cancel, when the action is the final, irreversible one of a confirmation).
// Only what shows on the first screen counts, so a form at the end of a page never pulls it down;
// a focus already placed is kept; forms in table rows and data-no-initial-focus regions are left out.
(() => {
  const main = document.querySelector("main");
  const current = document.activeElement;
  if (!main || summary || location.hash.length > 1) return;
  if (current && current !== document.body && current !== document.documentElement) return;
  const excluded = "[data-no-initial-focus]";
  // A select is shown as its field with search (#996).
  const shown = element => comboboxes.get(element) || element;
  const onScreen = element => {
    if (!element.getClientRects().length || element.closest(excluded)) return false;
    const box = element.getBoundingClientRect();
    return box.bottom > 0 && box.top < window.innerHeight;
  };
  const place = element => shown(element).focus({preventScroll: true});

  const marked = main.querySelector("[autofocus]");
  if (marked && !marked.disabled && shown(marked).getClientRects().length) return place(marked);

  const fillable = "input:not([type=hidden], [type=submit], [type=button], [type=reset], [type=image], [role=combobox]), textarea, select";
  for (const form of main.querySelectorAll("form")) {
    if (form.closest("table") || form.closest(excluded)) continue;
    const fields = [...form.querySelectorAll(fillable)].filter(field => !field.disabled && !field.readOnly && onScreen(shown(field)));
    if (!fields.length) continue;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post" && fields.length !== 1) continue;
    let field = fields[0];
    // In a group of options, the chosen one (ChoiceCards).
    if (field.type === "radio") field = form.querySelector(`input[type=radio][name="${CSS.escape(field.name)}"]:checked`) || field;
    return place(field);
  }

  // Only buttons: every visible control of the content, breadcrumbs aside, is a button.
  const controls = [...main.querySelectorAll("a[href], button, input, select, textarea, [contenteditable=true]")]
    .filter(element => element.getClientRects().length && !element.closest(".breadcrumbs") && !element.closest(excluded));
  if (!controls.length || !controls.every(element => element.matches(".btn, .button"))) return;
  let action = controls.find(element => element.matches(".btn-primary, .button, .btn-danger"));
  // An irreversible action is never one key away: its confirmation opens on Cancel.
  if (action && action.matches(".btn-danger")) action = (action.closest(".form-actions, form") || main).querySelector(".btn-secondary");
  if (action && onScreen(action)) place(action);
})();

// Short dialog (#1279, level 2): a form with data-confirm-title asks once, in a dialog, before it
// posts: the title, data-confirm-text, "Cancelar" and the verb of data-confirm-submit (never "OK").
// Only for what is costly to redo; what cannot be undone has its own confirmation page. Without
// JavaScript the form posts as it would, and the server validates it the same way.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || !form.dataset.confirmTitle || form.dataset.confirmed === "1") return;
  if (typeof HTMLDialogElement !== "function") return;
  event.preventDefault();
  const submitter = event.submitter;
  const dialog = document.createElement("dialog");
  dialog.className = "confirm-dialog";
  const title = document.createElement("h2");
  title.id = "confirm-dialog-title";
  title.textContent = form.dataset.confirmTitle;
  dialog.setAttribute("aria-labelledby", title.id);
  dialog.append(title);
  if (form.dataset.confirmText) {
    const text = document.createElement("p");
    text.textContent = form.dataset.confirmText;
    dialog.append(text);
  }
  const actions = document.createElement("div");
  actions.className = "confirm-dialog-actions";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "btn btn-secondary";
  cancel.textContent = form.dataset.confirmCancel || "Cancelar";
  const confirm = document.createElement("button");
  confirm.type = "button";
  confirm.className = form.dataset.confirmTone === "danger" ? "btn btn-danger" : "btn btn-primary";
  confirm.textContent = form.dataset.confirmSubmit || (submitter && submitter.textContent.trim()) || title.textContent;
  prependActionIcon(cancel, "close");
  prependActionIcon(confirm, form.dataset.confirmTone === "danger" ? "warning" : "check");
  actions.append(cancel, confirm);
  dialog.append(actions);
  cancel.addEventListener("click", () => dialog.close());
  confirm.addEventListener("click", () => {
    form.dataset.confirmed = "1";
    dialog.close();
    form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
  });
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (form.dataset.confirmed !== "1" && submitter) submitter.focus();
  });
  document.body.append(dialog);
  dialog.showModal();
  cancel.focus();
});

// Mobile drawer (#1276): the menu button of the header opens the trilho, and the X inside it and Esc
// close it, all through the trilho's own collapse toggle, so Flowbite keeps a single state; the
// header's button mirrors that state and gets the focus back. Without a trilho the button hides.
const drawerToggle = id => document.querySelector(`[data-collapse-toggle="${CSS.escape(id)}"]`);
const drawerOpener = id => document.querySelector(`[data-drawer-open="${CSS.escape(id)}"]`);
const drawerSync = id => {
  const toggle = drawerToggle(id);
  const opener = drawerOpener(id);
  if (toggle && opener) opener.setAttribute("aria-expanded", toggle.getAttribute("aria-expanded") || "false");
};
for (const opener of document.querySelectorAll("[data-drawer-open]")) {
  if (!drawerToggle(opener.dataset.drawerOpen)) opener.hidden = true;
}
const drawerClose = id => {
  const toggle = drawerToggle(id);
  if (!toggle) return;
  toggle.click();
  drawerSync(id);
  (drawerOpener(id) || toggle).focus();
};
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-drawer-open]");
  if (opener) {
    const toggle = drawerToggle(opener.dataset.drawerOpen);
    if (!toggle) return;
    toggle.click();
    drawerSync(opener.dataset.drawerOpen);
    const panel = document.getElementById(opener.dataset.drawerOpen);
    const first = panel && panel.querySelector("button, a[href], summary");
    if (first && toggle.getAttribute("aria-expanded") === "true") first.focus();
    return;
  }
  const close = event.target.closest("[data-drawer-close]");
  if (close) drawerClose(close.dataset.drawerClose);
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || window.matchMedia("(min-width: 64rem)").matches) return;
  for (const close of document.querySelectorAll("[data-drawer-close]")) {
    const toggle = drawerToggle(close.dataset.drawerClose);
    if (toggle && toggle.getAttribute("aria-expanded") === "true") drawerClose(close.dataset.drawerClose);
  }
});

// Side panel (#1279): a link with data-side-panel opens, over the page, the part of its target page
// marked data-side-panel-content (a short form: adjust a limit). Only a path of this same site is
// fetched; the form inside posts as usual, with its own CSRF token and revision, and the answer is a
// normal page. Without JavaScript, or if the fetch fails, the link simply opens the page.
const panelPath = value => typeof value === "string" && value.startsWith("/") && !value.startsWith("//") && !value.includes("\\");
document.addEventListener("click", async (event) => {
  const link = event.target.closest("a[data-side-panel]");
  if (!link || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const href = link.getAttribute("href") || "";
  const url = new URL(href, location.href);
  if (url.origin !== location.origin || !panelPath(url.pathname) || typeof HTMLDialogElement !== "function") return;
  event.preventDefault();
  try {
    const response = await fetch(url, {credentials: "same-origin", headers: {Accept: "text/html"}});
    if (!response.ok || response.redirected) throw new Error(String(response.status));
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const content = page.querySelector("[data-side-panel-content]");
    if (!content) throw new Error("content");
    const dialog = document.createElement("dialog");
    dialog.className = "side-panel";
    const heading = content.querySelector("h2, h1");
    dialog.setAttribute("aria-label", heading ? heading.textContent.trim() : link.textContent.trim());
    const close = document.createElement("button");
    close.type = "button";
    close.className = "side-panel-close";
    close.setAttribute("aria-label", link.dataset.sidePanelClose || "Fechar");
    close.textContent = "\u00d7";
    close.addEventListener("click", () => dialog.close());
    content.removeAttribute("data-side-panel-content");
    content.classList.remove("card", "mt-5");
    dialog.append(close, document.importNode(content, true));
    dialog.addEventListener("close", () => { dialog.remove(); link.focus(); });
    document.body.append(dialog);
    dialog.showModal();
    for (const cancel of dialog.querySelectorAll("[data-side-panel-cancel]")) {
      cancel.addEventListener("click", (e) => { e.preventDefault(); dialog.close(); });
    }
  } catch {
    location.assign(url.href);
  }
});

// Command palette (#1257, #1384): Ctrl K / Cmd K opens the dialog over the global search. The term goes by
// POST with CSRF to the fragment route and never reaches an address; the server renders the list.
// Opened without a term (in an organization), it loads recent accesses by POST with CSRF.
(() => {
  const dialog = document.getElementById("search-palette");
  if (!dialog || typeof dialog.showModal !== "function") return;
  const form = dialog.querySelector("form");
  const input = dialog.querySelector("input[name=q]");
  const results = dialog.querySelector(".palette-results");
  const recentUrl = dialog.dataset.paletteRecentUrl || "";
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  for (const hint of document.querySelectorAll("[data-palette-hint]")) {
    if (mac) hint.textContent = "⌘ K";  // Elsewhere the translated "Ctrl K" of the template.
    hint.hidden = false;
  }
  let opener = null;
  let timer = 0;
  let undoTimer = 0;
  let controller = null;
  let active = -1;
  const options = () => [...results.querySelectorAll("[role=option]")];
  const mark = index => {
    const list = options();
    active = list.length ? (index + list.length) % list.length : -1;
    list.forEach((option, position) => option.setAttribute("aria-selected", String(position === active)));
    if (active >= 0) {
      input.setAttribute("aria-activedescendant", list[active].id);
      list[active].scrollIntoView({block: "nearest"});
    } else input.removeAttribute("aria-activedescendant");
  };
  const armUndoTimer = () => {
    clearTimeout(undoTimer);
    const notice = results.querySelector("[data-palette-undo]");
    if (!notice) return;
    undoTimer = setTimeout(() => {
      notice.remove();
      if (!results.children.length) input.setAttribute("aria-expanded", "false");
    }, undoDelay);
  };
  const renderFragment = html => {
    results.replaceChildren(document.createRange().createContextualFragment(html));
    input.setAttribute("aria-expanded", options().length ? "true" : "false");
    mark(options().length ? 0 : -1);
    armUndoTimer();
  };
  const clear = () => {
    clearTimeout(undoTimer);
    results.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    mark(-1);
  };
  const csrfData = () => {
    const data = new FormData();
    const token = form.querySelector("input[name=csrfmiddlewaretoken]");
    if (token) data.append("csrfmiddlewaretoken", token.value);
    return data;
  };
  const loadRecent = async () => {
    if (!recentUrl) return clear();
    if (controller) controller.abort();
    controller = new AbortController();
    try {
      const response = await fetch(recentUrl, {
        method: "POST",
        body: csrfData(),
        credentials: "same-origin",
        headers: {"X-Requested-With": "fetch"},
        signal: controller.signal,
      });
      if (!response.ok) return clear();
      renderFragment(await response.text());
    } catch (error) {
      if (error.name !== "AbortError") clear();
    }
  };
  const search = async () => {
    const term = input.value.trim();
    if (controller) controller.abort();
    if (term.length < 2) return recentUrl ? loadRecent() : clear();
    controller = new AbortController();
    try {
      const response = await fetch(dialog.dataset.paletteUrl, {
        method: "POST",
        body: new FormData(form),
        credentials: "same-origin",
        headers: {"X-Requested-With": "fetch"},
        signal: controller.signal,
      });
      if (!response.ok) return;
      renderFragment(await response.text());
    } catch (error) {
      if (error.name !== "AbortError") clear();
    }
  };
  const open = () => {
    if (dialog.open) return;
    opener = document.activeElement;
    dialog.showModal();
    input.select();
    if (input.value.trim().length < 2 && recentUrl) loadRecent();
  };
  dialog.addEventListener("close", () => {
    if (controller) controller.abort();
    clearTimeout(undoTimer);
    input.value = "";
    clear();
    if (opener && typeof opener.focus === "function") opener.focus();
  });
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("keydown", event => {
    if (
      event.key.toLowerCase() === "z" &&
      (event.ctrlKey || event.metaKey) &&
      !event.shiftKey &&
      !event.altKey &&
      !input.value
    ) {
      const submit = results.querySelector("[data-palette-undo] form button[type=submit]");
      if (submit) {
        event.preventDefault();
        submit.click();
      }
    }
  });
  results.addEventListener("submit", async event => {
    const actionForm = event.target.closest("form[data-palette-recent-action]");
    if (!actionForm) return;
    event.preventDefault();
    try {
      const response = await fetch(actionForm.action, {
        method: "POST",
        body: new FormData(actionForm),
        credentials: "same-origin",
        headers: {"X-Requested-With": "fetch"},
      });
      if (!response.ok) return;
      renderFragment(await response.text());
      input.focus();
    } catch {
      // Ignore transient network failures; the list stays usable.
    }
  });
  document.addEventListener("keydown", event => {
    if (event.key.toLowerCase() === "k" && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey) {
      event.preventDefault();
      open();
    }
  });
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(search, 180);
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      // A search field clears itself on the first Esc; in the palette, Esc always closes.
      event.preventDefault();
      dialog.close();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      mark(active + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      window.location.assign(options()[active].href);
    }
  });
  results.addEventListener("mousemove", event => {
    const option = event.target.closest("[role=option]");
    if (option) mark(options().indexOf(option));
  });
})();

// "…" menus (#1261): a click outside or Esc closes an open <details class="more-menu">; without a
// script the menu still opens and closes by its own summary.
(() => {
  const menus = () => document.querySelectorAll("details.more-menu[open]");
  document.addEventListener("click", event => {
    for (const menu of menus()) if (!menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    for (const menu of menus()) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });
})();

// Reuse the decorative glyphs of the server-rendered controls, keeping the accessible name.
function prependActionIcon(button, name) {
  const template = document.getElementById("action-icon-" + name);
  if (template) button.prepend(template.content.cloneNode(true));
}
