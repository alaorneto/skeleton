"use strict";

// Native sections are the no-JavaScript interface; tabs are progressive only.
for (const navigation of document.querySelectorAll("[data-tabs]")) {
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
      target.focus();
      target.scrollIntoView({block: "center"});
    }
  });
}

for (const field of document.querySelectorAll(".field")) {
  const checkbox = field.querySelector(".change-control input[type='checkbox']");
  const input = [...field.querySelectorAll("input,textarea,select")].find(element => element !== checkbox);
  if (!checkbox || !input) continue;
  const update = () => { input.disabled = !checkbox.checked; };
  checkbox.addEventListener("change", update);
  update();
}

const summary = document.querySelector("[data-error-summary]");
if (summary) summary.focus();

let picker = null;
for (const link of document.querySelectorAll("[data-reference-picker]")) {
  link.addEventListener("click", event => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const popup = window.open(link.href, "skeleton-reference", "popup,width=760,height=650");
    if (!popup) return; // Normal navigation remains the fallback.
    picker = {popup, tableKey: link.dataset.tableKey, fieldName: link.dataset.fieldName,
              record: link.dataset.record || null, inputId: link.dataset.inputId};
    event.preventDefault();
  });
}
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
  input.focus();
  picker.popup.close();
  picker = null;
});

// Link tabs (e.g. update steps) scroll horizontally on narrow screens: keep the current one visible.
for (const current of document.querySelectorAll(".link-tabs [aria-current]")) {
  const strip = current.parentElement;
  strip.scrollLeft = Math.max(0, current.offsetLeft - strip.offsetLeft - 16);
}

// Web push opt-in (#56): the section stays hidden without JavaScript or browser support.
for (const section of document.querySelectorAll("[data-push-optin]")) {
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
}

// Colour swatches: applied through the CSSOM, which a strict style-src allows (inline style attributes are not, #266).
for (const swatch of document.querySelectorAll("[data-swatch]")) {
  swatch.style.background = swatch.dataset.swatch;
}

// Double-submit guard (#474): a second submit of the same POST form is ignored until the page
// changes. Buttons are marked aria-disabled, never disabled: a disabled button would not send its
// name/value (forms with several actions). A form that answers with a file on the same page opts
// out with data-allow-resubmit.
// The button that sent the form also shows it is working (#817): aria-busy draws a spinning ring
// in place of its icon (site.css), and data-busy-label, when present, replaces its text.
const submitButtons = "button[type=submit], button:not([type]), input[type=submit]";
for (const form of document.querySelectorAll("form")) {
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
}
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

// Organization identifier availability while the person types (#765). Only guidance: the server
// checks again when the form is saved, and without JavaScript the form works the same. One request
// per pause in typing; a newer request aborts the previous one.
for (const input of document.querySelectorAll("input[data-slug-check]")) {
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
}

// Show/hide a secret (#952): data-reveal on a password input (skeleton.web.form_widgets.SecretInput).
// The labels come from the server (data-reveal-show/-hide); without JavaScript it is a plain password.
for (const input of document.querySelectorAll("input[type=password][data-reveal]")) {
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
  button.textContent = show;
  const conceal = () => {
    input.type = "password";
    button.textContent = show;
    button.setAttribute("aria-pressed", "false");
  };
  button.addEventListener("click", () => {
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    button.textContent = visible ? hide : show;
    button.setAttribute("aria-pressed", String(visible));
    input.focus();
  });
  // Never leave a secret readable when the form is sent or the page comes back from the cache.
  if (input.form) input.form.addEventListener("submit", conceal);
  window.addEventListener("pageshow", conceal);
  wrapper.append(button);
}

// Long lists (#953): a box above a select[data-combobox] filters its options as one types. The
// select stays the real control (keyboard, submission, validation); Enter goes to the list.
const fold = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
for (const select of document.querySelectorAll("select[data-combobox]")) {
  const filter = document.createElement("input");
  filter.type = "search";
  filter.className = "combobox-filter";
  filter.autocomplete = "off";
  const prompt = select.dataset.comboboxLabel || "Filtrar as opções";
  const label = select.id ? document.querySelector("label[for='" + CSS.escape(select.id) + "']") : null;
  const name = label ? label.textContent.replace(/\s*\(opcional\)\s*$/, "").trim() : "";
  filter.setAttribute("aria-label", name ? prompt + ": " + name : prompt);
  filter.placeholder = prompt;
  if (select.id) filter.setAttribute("aria-controls", select.id);
  const status = document.createElement("span");
  status.className = "combobox-status";
  status.setAttribute("aria-live", "polite");
  status.id = (select.id || select.name) + "_filter_status";
  filter.setAttribute("aria-describedby", status.id);
  select.before(filter);
  select.after(status);
  const options = [...select.options];
  const apply = () => {
    const query = fold(filter.value.trim());
    let shown = 0;
    let first = null;
    for (const option of options) {
      const match = !query || option.value === "" || fold(option.textContent).includes(query);
      option.hidden = !match;
      option.disabled = !match && !option.selected;
      if (match && option.value !== "") {
        shown += 1;
        first = first || option;
      }
    }
    status.textContent = query && !shown ? (select.dataset.comboboxEmpty || "Nenhuma opção encontrada.") : "";
    if (select.multiple || !first) return;
    const current = select.selectedOptions[0];
    if (!current || current.hidden || current.value === "") {
      select.value = first.value;
      select.dispatchEvent(new Event("change", {bubbles: true}));
    }
  };
  filter.addEventListener("input", apply);
  filter.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === "ArrowDown") {
      event.preventDefault();
      select.focus();
    }
  });
  // A filtered-out option is only disabled while filtering: re-enable them before the form is sent.
  if (select.form) select.form.addEventListener("submit", () => {
    for (const option of options) option.disabled = false;
  });
}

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
for (const control of document.querySelectorAll("[data-show-when]")) {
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
}

// Character counter (#954) for every textarea with a limit; without JavaScript the help says it.
for (const area of document.querySelectorAll("textarea[maxlength]")) {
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
}

// Validation when leaving a field (#944): the browser's own format checks (type, pattern, min/max,
// length) shown under the field when the person leaves it, never while typing and never for an
// empty field on the way past. Once shown, it is checked on every key and goes away when fixed.
// The server still validates everything on submit.
const checkable = "input:not([type=hidden], [type=checkbox], [type=radio], [type=submit], [type=button], [type=file], [type=search]), textarea";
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
for (const form of document.querySelectorAll("form[data-warn-unsaved]")) {
  let dirty = false;
  const touch = () => { dirty = true; };
  form.addEventListener("input", touch);
  form.addEventListener("change", touch);
  form.addEventListener("submit", () => { dirty = false; });
  window.addEventListener("beforeunload", event => {
    if (!dirty) return;
    event.preventDefault();
    event.returnValue = "";
  });
}
