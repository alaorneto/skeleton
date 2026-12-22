"""The shared SSR editor of block pages (#619): add, edit, move, delete and publish, without JavaScript.

A concrete page (the platform home, the organization's public page and internal home) declares a
``PageEditor`` with its *store* (``load() -> PageState`` and ``save(document=, published=,
expected_revision=)``), its authorization (the decorators of the view) and its base template, and
routes the operations with ``editor_urls``. Every change is a POST with CSRF and the revision the
person read: an old revision answers 409 and writes nothing; a validation error answers 400 with the
``error-summary``. The store validates with ``skeleton.common.page_blocks.validate_page``; this
module only turns forms into documents and documents into screens.

An editor with a ``scope`` (``platform`` or ``organization``) also offers the landing pages made for
it (#1472): ``landing`` chooses one, or goes back to blocks, and ``fields`` fills what the page
declares. The blocks stay in the document, to be shown if the landing page is ever gone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.csrf import csrf_protect

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.page_blocks import BLOCK_LABELS, BLOCK_TYPES, FIELDS, PageState

__all__ = [
    "OPERATIONS",
    "PageEditor",
    "PageStanding",
    "PageStore",
    "dispatch",
    "editor_page",
    "editor_route_names",
    "editor_urls",
]

OPERATIONS = ("index", "preview", "publish", "landing", "fields", "add", "edit", "move", "delete")
STALE = gettext_lazy("Esta página foi alterada por outra pessoa. Recarregue para ver a versão atual.")
CSRF = "csrfmiddlewaretoken"
SAFE = ("GET", "HEAD")


class PageStore(Protocol):
    def load(self) -> PageState: ...

    def save(self, *, document: dict[str, Any], published: bool, expected_revision: int) -> PageState: ...


@dataclass(frozen=True)
class PageStanding:
    """Where the page stands for its readers (#1489): the badge, the next step and the address it is on.

    ``badge`` is a code of ``status_badge``, ``now`` the context of
    ``now-panel.html`` and ``address`` the URL that already shows the page.
    """

    badge: str
    now: Mapping[str, Any] | None = None
    address: str = ""


@dataclass(frozen=True)
class PageEditor:
    """What one concrete page gives the editor; links are ``reverse(f"{url_name}-<op>", kwargs=url_kwargs)``."""

    kind: str
    store: PageStore
    url_name: str
    base_template: str
    title: Any
    preview: Callable[[Any, PageState], HttpResponse]
    url_kwargs: Mapping[str, Any] = field(default_factory=dict)
    eyebrow: Any = ""
    description: Any = ""
    widget_choices: tuple[tuple[str, Any], ...] = ()
    crumbs: tuple[Mapping[str, Any], ...] = ()  # What comes before this page in the breadcrumbs of its forms.
    blocks_help: Any = ""  # What the readers see without a published page; "" keeps only the block limit.
    standing: Callable[[PageState], PageStanding] | None = None
    extra_context: Mapping[str, Any] = field(default_factory=dict)
    scope: str = ""  # The landing pages this page may use; "" for a page made only of blocks.

    def url(self, operation: str, **kwargs: Any) -> str:
        name = self.url_name if operation == "index" else f"{self.url_name}-{operation}"
        return reverse(name, kwargs={**self.url_kwargs, **kwargs})


def editor_route_names(name: str, namespace: str = "") -> tuple[str, ...]:
    """The view names ``editor_urls(..., name, ...)`` creates, with ``namespace:`` when given."""
    prefix = f"{namespace}:" if namespace else ""
    return tuple(prefix + (name if operation == "index" else f"{name}-{operation}") for operation in OPERATIONS)


def editor_urls(prefix: str, name: str, view: Callable[..., HttpResponse]) -> list[Any]:
    """The routes of one editor under ``prefix`` (ending with ``/``); ``view(request, operation=, index=)``."""
    return [
        path(prefix, view, {"operation": "index"}, name=name),
        path(f"{prefix}preview/", view, {"operation": "preview"}, name=f"{name}-preview"),
        path(f"{prefix}publish/", view, {"operation": "publish"}, name=f"{name}-publish"),
        path(f"{prefix}landing/", view, {"operation": "landing"}, name=f"{name}-landing"),
        path(f"{prefix}landing/fields/", view, {"operation": "fields"}, name=f"{name}-fields"),
        path(f"{prefix}blocks/new/", view, {"operation": "add"}, name=f"{name}-add"),
        path(f"{prefix}blocks/<int:index>/", view, {"operation": "edit"}, name=f"{name}-edit"),
        path(f"{prefix}blocks/<int:index>/move/", view, {"operation": "move"}, name=f"{name}-move"),
        path(f"{prefix}blocks/<int:index>/delete/", view, {"operation": "delete"}, name=f"{name}-delete"),
    ]


# --------------------------------------------------------------------------- forms


class _RevisionForm(forms.Form):
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)


def _pairs_text(items: Any) -> str:
    return "\n".join(f"{item.get('title', '')} | {item.get('text', '')}" for item in items or [])


def _parse_pairs(text: str) -> list[dict[str, str]]:
    return [{"title": item["label"], "text": item["url"]} for item in _parse_links(text)]


def _links_text(items: Any) -> str:
    return "\n".join(f"{item.get('label', '')} | {item.get('url', '')}" for item in items or [])


def _parse_links(text: str) -> list[dict[str, str]]:
    items = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            continue
        label, _, url = line.partition("|")
        items.append({"label": label.strip(), "url": url.strip()})
    return items


class _TelInput(forms.TextInput):
    input_type = "tel"


def block_form_class(block_type: str, widget_choices: tuple[tuple[str, Any], ...] = ()) -> type[forms.Form]:
    """A Django form with one field per ``FIELDS[block_type]``; limits stay in ``validate_page``."""
    fields: dict[str, forms.Field] = {}
    for spec in FIELDS[block_type]:
        help_text = spec.help_text
        if spec.kind == "bool":
            fields[spec.name] = forms.BooleanField(label=spec.label, required=False, help_text=help_text)
        elif spec.kind == "widget":
            fields[spec.name] = forms.ChoiceField(
                label=spec.label, choices=[("", gettext_lazy("Escolha um quadro")), *widget_choices], required=False
            )
        elif spec.kind in ("text", "links", "pairs"):
            # The limit shows as a counter (#957); validate_page still enforces it.
            area: dict[str, Any] = {"rows": 4 if spec.kind == "links" else 6, "spellcheck": "true"}
            if spec.max_length:
                area["maxlength"] = spec.max_length
            fields[spec.name] = forms.CharField(
                label=spec.label, required=False, strip=False, help_text=help_text, widget=forms.Textarea(attrs=area)
            )
        else:
            attrs: dict[str, Any] = {"maxlength": spec.max_length} if spec.max_length else {}
            widget: forms.Widget
            if spec.kind == "email":
                # The contact address of the page, not the editor's own: no autofill of the person (#957).
                attrs.update(autocomplete="off", placeholder="contato@empresa.com.br")
                widget = forms.EmailInput(attrs=attrs)
            elif spec.kind == "phone":
                attrs.update(autocomplete="off", placeholder="+55 (11) 0000-0000")
                widget = _TelInput(attrs=attrs)
            else:
                widget = forms.TextInput(attrs=attrs)
            fields[spec.name] = forms.CharField(
                label=spec.label, required=False, strip=False, help_text=help_text, widget=widget
            )
        # The * mark of the form (#474); the limits and the requirement stay in validate_page.
        fields[spec.name].marked_required = spec.required  # type: ignore[attr-defined]
    fields["revision"] = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    return type(f"{block_type.title()}BlockForm", (forms.Form,), fields)


def _initial(block: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for spec in FIELDS[block["type"]]:
        value = block.get(spec.name)
        as_text = {"links": _links_text, "pairs": _pairs_text}.get(spec.kind)
        values[spec.name] = as_text(value) if as_text is not None else value
    return values


def _block_from(block_type: str, data: Mapping[str, Any]) -> dict[str, Any]:
    block: dict[str, Any] = {"type": block_type}
    for spec in FIELDS[block_type]:
        raw = data.get(spec.name)
        if spec.kind == "bool":
            block[spec.name] = bool(raw)
        elif spec.kind == "links":
            block[spec.name] = _parse_links(raw or "")
        elif spec.kind == "pairs":
            block[spec.name] = _parse_pairs(raw or "")
        elif spec.kind == "text":
            block[spec.name] = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
        else:
            block[spec.name] = raw or ""
    return block


def _place_errors(form: forms.Form, error: ValidationError, index: int | None) -> None:
    """Put the errors of ``validate_page`` on the fields of the block being edited, the rest on top."""
    details = error.message_dict if hasattr(error, "error_dict") else {"document": error.messages}
    prefix = f"blocks.{index}." if index is not None else None
    for key, items in details.items():
        target = None
        label = ""
        if prefix is not None and key.startswith(prefix):
            rest = key[len(prefix) :].split(".")
            if rest[0] in form.fields:
                target = rest[0]
                if rest[0] == "items" and len(rest) > 1 and rest[1].isdigit():
                    label = gettext("Linha %(number)d: ") % {"number": int(rest[1]) + 1}
        for message in items:
            form.add_error(target, label + message)


# --------------------------------------------------------------------------- screens


# What a block without text of its own shows to each reader (#1489).
BLOCK_NOTES = {
    "apps": gettext_lazy("Só os aplicativos que a pessoa usa"),
    "tasks": gettext_lazy("As tarefas de cada pessoa"),
    "notifications": gettext_lazy("Os avisos de cada pessoa"),
    "plans": gettext_lazy("Os planos oferecidos no cadastro"),
}


def block_text(block: Mapping[str, Any]) -> list[str]:
    """Every text of the block, in the order of its fields: what is lost when it goes away."""
    lines: list[str] = []
    for spec in FIELDS.get(str(block.get("type", "")), ()):
        value = block.get(spec.name)
        if spec.kind in ("links", "pairs"):
            keys = ("label", "url") if spec.kind == "links" else ("title", "text")
            lines.extend(": ".join(item[key] for key in keys if item.get(key)) for item in value or [])
        elif spec.kind not in ("bool", "widget") and isinstance(value, str) and value.strip():
            lines.append(value)
    return lines


def summary(block: Mapping[str, Any], widget_labels: Mapping[str, Any]) -> str:
    """A short plain-text line that tells blocks apart in the editor list."""
    if block.get("type") == "widget":
        return str(widget_labels.get(block.get("name", ""), block.get("name", "")))
    for name in ("title", "heading", "body", "email", "phone", "address", "hours"):
        value = block.get(name)
        if isinstance(value, str) and value.strip():
            text = " ".join(value.split())
            return text if len(text) <= 80 else text[:79] + "…"
    if block.get("type") in ("features", "steps", "stats", "faq"):
        return ", ".join(item.get("title", "") for item in block.get("items", []))[:80]
    if block.get("type") == "links":
        return ", ".join(item.get("label", "") for item in block.get("items", []))[:80]
    return str(BLOCK_NOTES.get(str(block.get("type", "")), ""))


def _context(request: Any, editor: PageEditor, state: PageState, **extra: Any) -> dict[str, Any]:
    labels = dict(editor.widget_choices)
    blocks = state.blocks
    return {
        **editor.extra_context,
        "editor": editor,
        "base_template": editor.base_template,
        "state": state,
        "revision": state.revision,
        "rows": [
            {
                "index": index,
                "number": index + 1,
                "type": block.get("type"),
                "label": BLOCK_LABELS.get(str(block.get("type", "")), block.get("type")),
                "summary": summary(block, labels),
                "edit_url": editor.url("edit", index=index),
                "move_url": editor.url("move", index=index),
                "delete_url": editor.url("delete", index=index),
                "first": index == 0,
                "last": index == len(blocks) - 1,
            }
            for index, block in enumerate(blocks)
        ],
        "block_types": [{"type": name, "label": BLOCK_LABELS[name]} for name in BLOCK_TYPES[editor.kind]],
        "index_url": editor.url("index"),
        "add_url": editor.url("add"),
        "publish_url": editor.url("publish"),
        "preview_url": editor.url("preview"),
        "landing": _landing_context(editor, state) if editor.scope else None,
        "standing": editor.standing(state) if editor.standing is not None else None,
        **extra,
    }


def _landing_context(editor: PageEditor, state: PageState) -> dict[str, Any]:
    """The choice of the landing page: what is offered, what is in use and whether it still exists."""
    from skeleton.appearance.landings import get_landing, landings

    chosen = state.landing
    key = chosen["key"] if chosen is not None else ""
    current = get_landing(key, editor.scope) if key else None
    return {
        "key": key,
        "current": current,
        "missing": bool(key) and current is None,
        "options": landings(editor.scope),
        "choose_url": editor.url("landing"),
        "fields_url": editor.url("fields") if current is not None and current.fields else "",
    }


def _crumbs(editor: PageEditor, label: Any) -> list[dict[str, Any]]:
    """The way back from a form of the editor: the area, the page and this screen."""
    return [
        *({"label": item["label"], "url": item["url"]} for item in editor.crumbs),
        {"label": editor.title, "url": editor.url("index")},
        {"label": label},
    ]


def _with_blocks(state: PageState, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """The document with other blocks; whatever else it holds (the landing page) stays."""
    return {**state.document, "version": state.document.get("version", 1), "blocks": blocks}


def editor_page(request: Any, editor: PageEditor, *, error: Any, status: int) -> HttpResponse:
    """The editor as it is now with a refusal on top, for a write that lives outside ``dispatch``."""
    return _index(request, editor, editor.store.load(), error=error, status=status)


def _index(request: Any, editor: PageEditor, state: PageState, *, error: Any = "", status: int = 200) -> HttpResponse:
    return render(
        request, "skeleton/web/pages/editor.html", _context(request, editor, state, error=error), status=status
    )


def _block_page(
    request: Any,
    editor: PageEditor,
    state: PageState,
    form: forms.Form,
    *,
    block_type: str,
    index: int | None,
    status: int = 200,
) -> HttpResponse:
    if index is None:
        action = editor.url("add") + f"?type={block_type}"
        title = gettext("Novo bloco: %(label)s") % {"label": BLOCK_LABELS[block_type]}
    else:
        action = editor.url("edit", index=index)
        title = gettext("Editar bloco %(number)d: %(label)s") % {"number": index + 1, "label": BLOCK_LABELS[block_type]}
    context = _context(
        request,
        editor,
        state,
        form=form,
        block_type=block_type,
        form_action=action,
        form_title=title,
        index=index,
        breadcrumbs=_crumbs(editor, title),
    )
    return render(request, "skeleton/web/pages/editor-block.html", context, status=status)


def _revision(request: Any) -> int | None:
    form = _RevisionForm(request.POST)
    return form.cleaned_data["revision"] if form.is_valid() else None


def _unknown(request: Any, allowed: set[str]) -> bool:
    return bool(set(request.POST) - allowed - {CSRF} or request.FILES)


def _save(request: Any, editor: PageEditor, document: dict[str, Any], published: bool, revision: int) -> PageState:
    return editor.store.save(document=document, published=published, expected_revision=revision)


def _stale(request: Any, editor: PageEditor) -> HttpResponse:
    return _index(request, editor, editor.store.load(), error=STALE, status=409)


def _validation_message(error: ValidationError) -> str:
    return " ".join(error.messages)


@csrf_protect
def dispatch(request: Any, editor: PageEditor, operation: str, *, index: int | None = None) -> HttpResponse:
    """Run one editor ``operation``; the caller has already authorized the person and the organization."""
    if operation not in OPERATIONS:
        raise Http404
    if operation in ("index", "preview"):
        if request.method not in SAFE:
            return HttpResponseNotAllowed(SAFE)
        state = editor.store.load()
        return _index(request, editor, state) if operation == "index" else editor.preview(request, state)
    if operation == "add":
        return _add(request, editor)
    if operation == "edit":
        return _edit(request, editor, index)
    if operation == "delete":
        return _delete(request, editor, index)
    if operation in ("landing", "fields") and not editor.scope:
        raise Http404
    if operation == "fields":
        return _fields(request, editor)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if operation == "move":
        return _move(request, editor, index)
    if operation == "landing":
        return _choose_landing(request, editor)
    return _publish(request, editor)


def _add(request: Any, editor: PageEditor) -> HttpResponse:
    block_type = request.GET.get("type", "")  # In the query string for GET and POST (the form action).
    if block_type not in BLOCK_TYPES[editor.kind]:
        raise Http404
    state = editor.store.load()
    form_class = block_form_class(block_type, editor.widget_choices)
    if request.method in SAFE:
        defaults = {spec.name: True for spec in FIELDS[block_type] if spec.kind == "bool"}
        form = form_class(initial={**defaults, "revision": state.revision})
        return _block_page(request, editor, state, form, block_type=block_type, index=None)
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    if _unknown(request, {*form_class.base_fields}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = form_class(request.POST)
    if not form.is_valid():
        return _block_page(request, editor, state, form, block_type=block_type, index=None, status=400)
    revision = form.cleaned_data["revision"]
    if revision != state.revision:
        return _stale(request, editor)
    block = _block_from(block_type, form.cleaned_data)
    try:
        _save(request, editor, _with_blocks(state, [*state.blocks, block]), state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        _place_errors(form, error, len(state.blocks))
        return _block_page(request, editor, state, form, block_type=block_type, index=None, status=400)
    messages.success(request, gettext("Bloco acrescentado."), fail_silently=True)
    return redirect(editor.url("index"))


def _existing(state: PageState, index: int | None) -> tuple[int, dict[str, Any]]:
    blocks = state.blocks
    if index is None or not 0 <= index < len(blocks):
        raise Http404
    return index, blocks[index]


def _edit(request: Any, editor: PageEditor, index: int | None) -> HttpResponse:
    state = editor.store.load()
    if request.method in SAFE:
        index, block = _existing(state, index)
        form_class = block_form_class(block["type"], editor.widget_choices)
        form = form_class(initial={**_initial(block), "revision": state.revision})
        return _block_page(request, editor, state, form, block_type=block["type"], index=index)
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    index, block = _existing(state, index)
    form_class = block_form_class(block["type"], editor.widget_choices)
    if _unknown(request, {*form_class.base_fields}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = form_class(request.POST)
    if not form.is_valid():
        return _block_page(request, editor, state, form, block_type=block["type"], index=index, status=400)
    blocks = state.blocks
    blocks[index] = _block_from(block["type"], form.cleaned_data)
    try:
        _save(request, editor, _with_blocks(state, blocks), state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        _place_errors(form, error, index)
        return _block_page(request, editor, state, form, block_type=block["type"], index=index, status=400)
    messages.success(request, gettext("Bloco salvo."), fail_silently=True)
    return redirect(editor.url("index"))


def _move(request: Any, editor: PageEditor, index: int | None) -> HttpResponse:
    if _unknown(request, {"revision", "direction"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    state = editor.store.load()
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    index, _block = _existing(state, index)
    direction = request.POST.get("direction")
    target = index - 1 if direction == "up" else index + 1 if direction == "down" else None
    blocks = state.blocks
    if target is None or not 0 <= target < len(blocks):
        return _index(request, editor, state, error=gettext("Este bloco não pode ir nessa direção."), status=400)
    blocks[index], blocks[target] = blocks[target], blocks[index]
    try:
        _save(request, editor, _with_blocks(state, blocks), state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        return _index(request, editor, state, error=_validation_message(error), status=400)
    messages.success(request, gettext("Bloco movido."), fail_silently=True)
    return redirect(editor.url("index"))


def _delete(request: Any, editor: PageEditor, index: int | None) -> HttpResponse:
    state = editor.store.load()
    if request.method in SAFE:
        index, block = _existing(state, index)
        label = BLOCK_LABELS.get(block["type"], block["type"])
        about = "" if block["type"] in BLOCK_NOTES else summary(block, dict(editor.widget_choices))
        title = gettext("Excluir o bloco %(name)s") % {"name": about or label}
        context = _context(
            request,
            editor,
            state,
            form_title=title,
            block_label=label,
            block_lines=block_text(block),
            number=index + 1,
            delete_action=editor.url("delete", index=index),
            breadcrumbs=_crumbs(editor, gettext("Excluir bloco")),
        )
        return render(request, "skeleton/web/pages/editor-delete.html", context)
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    if _unknown(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    index, _block = _existing(state, index)
    blocks = state.blocks
    del blocks[index]
    try:
        _save(request, editor, _with_blocks(state, blocks), state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        return _index(request, editor, state, error=_validation_message(error), status=400)
    messages.success(request, gettext("Bloco excluído."), fail_silently=True)
    return redirect(editor.url("index"))


def _publish(request: Any, editor: PageEditor) -> HttpResponse:
    if _unknown(request, {"revision", "published"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    state = editor.store.load()
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    value = request.POST.get("published")
    if value not in ("on", "off"):
        return _index(request, editor, state, error=gettext("Escolha publicar ou despublicar."), status=400)
    published = value == "on"
    try:
        _save(request, editor, state.document, published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        return _index(request, editor, state, error=_validation_message(error), status=400)
    messages.success(
        request, gettext("Página publicada.") if published else gettext("Página despublicada."), fail_silently=True
    )
    return redirect(editor.url("index"))


# --------------------------------------------------------------------------- the landing page (#1472)

VALUE = "value_"


def _choose_landing(request: Any, editor: PageEditor) -> HttpResponse:
    if _unknown(request, {"revision", "key"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    state = editor.store.load()
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    key = request.POST.get("key", "")
    document = {name: value for name, value in state.document.items() if name != "landing"}
    current = state.landing
    if key:
        kept = current["values"] if current is not None and current["key"] == key else {}
        document["landing"] = {"key": key, "values": kept}
    try:
        saved = _save(request, editor, document, state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        return _index(request, editor, state, error=_validation_message(error), status=400)
    if not key:
        messages.success(request, gettext("A página voltou a usar os blocos."), fail_silently=True)
        return redirect(editor.url("index"))
    messages.success(request, gettext("Modelo escolhido."), fail_silently=True)
    declares = bool(saved.landing and saved.landing.get("values"))
    return redirect(editor.url("fields" if declares else "index"))


def _package_field(spec: Any, value: str, scope: str) -> forms.Field:
    """The package a landing page highlights: one of the signup's, or its code while none is offered."""
    from skeleton.tenancy.signup_offers import offers

    found = offers() if scope == "platform" else None
    if found is None:
        return forms.CharField(label=spec.label, required=False, max_length=64)
    choices = [(item.code, item.label) for item in (*found.bases, *found.addons)]
    if value and value not in dict(choices):
        choices.append((value, gettext("%(code)s (não oferecido agora)") % {"code": value}))
    return forms.ChoiceField(label=spec.label, required=False, choices=[("", gettext("Nenhum")), *choices])


def landing_form_class(landing: Any, values: Mapping[str, Any], scope: str) -> type[forms.Form]:
    """One field per value the page declares; the rules stay in ``skeleton.appearance.landings``."""
    fields: dict[str, forms.Field] = {}
    for spec in landing.fields:
        attrs: dict[str, Any] = {"maxlength": spec.max_length} if spec.max_length else {}
        made: forms.Field
        if spec.kind == "bool":
            made = forms.BooleanField(label=spec.label, required=False)
        elif spec.kind == "package":
            made = _package_field(spec, str(values.get(spec.name, "")), scope)
        elif spec.kind == "text":
            area = forms.Textarea(attrs={**attrs, "rows": 4, "spellcheck": "true"})
            made = forms.CharField(label=spec.label, required=False, strip=False, widget=area)
        else:
            widget: forms.Widget = forms.TextInput(attrs=attrs)
            if spec.kind == "email":
                widget = forms.EmailInput(attrs={**attrs, "autocomplete": "off"})
            elif spec.kind == "phone":
                widget = _TelInput(attrs={**attrs, "autocomplete": "off"})
            made = forms.CharField(label=spec.label, required=False, strip=False, widget=widget)
        made.help_text = spec.help_text
        fields[VALUE + spec.name] = made
    fields["revision"] = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    return type("LandingForm", (forms.Form,), fields)


def _fields_page(request: Any, editor: PageEditor, state: PageState, form: Any, status: int = 200) -> HttpResponse:
    context = _context(
        request,
        editor,
        state,
        form=form,
        form_action=editor.url("fields"),
        breadcrumbs=_crumbs(editor, gettext("Conteúdo da página pronta")),
    )
    return render(request, "skeleton/web/pages/editor-landing.html", context, status=status)


def _fields(request: Any, editor: PageEditor) -> HttpResponse:
    from skeleton.appearance.landings import effective_values, get_landing

    state = editor.store.load()
    chosen = state.landing
    landing = get_landing(chosen["key"], editor.scope) if chosen is not None else None
    if chosen is None or landing is None or not landing.fields:
        if request.method in SAFE:
            raise Http404
        return _stale(request, editor)
    values = effective_values(landing, chosen.get("values"))
    form_class = landing_form_class(landing, values, editor.scope)
    if request.method in SAFE:
        initial = {VALUE + name: value for name, value in values.items()}
        return _fields_page(request, editor, state, form_class(initial={**initial, "revision": state.revision}))
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    if _unknown(request, {*form_class.base_fields}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    revision = _revision(request)
    if revision is None or revision != state.revision:
        return _stale(request, editor)
    form = form_class(request.POST)
    if not form.is_valid():
        return _fields_page(request, editor, state, form, status=400)
    typed = {spec.name: form.cleaned_data[VALUE + spec.name] for spec in landing.fields}
    document = {**state.document, "landing": {"key": landing.key, "values": typed}}
    try:
        _save(request, editor, document, state.published, revision)
    except ConcurrentUpdate:
        return _stale(request, editor)
    except ValidationError as error:
        details = error.message_dict if hasattr(error, "error_dict") else {"document": error.messages}
        for key, items in details.items():
            name = VALUE + key.removeprefix("landing.values.")
            for message in items:
                form.add_error(name if name in form.fields else None, message)
        return _fields_page(request, editor, state, form, status=400)
    messages.success(request, gettext("Conteúdo salvo."), fail_silently=True)
    return redirect(editor.url("index"))
