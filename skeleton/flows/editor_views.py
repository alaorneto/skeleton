"""Creating a flow from a ready model and editing its steps, paths and forms (#1487).

Every screen reads and writes the same draft as the JSON editor, with its revision. The editor shows
one list at a time (steps, what happens next, forms) and one form for the chosen part; "Publicar"
saves what is on the screen first, as in the JSON editor (#959).
"""

from copy import deepcopy
from types import SimpleNamespace

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import Confirmation, confirmation_page
from skeleton.web.form_widgets import ChoiceCards
from skeleton.web.views import tenant_page

from . import definitions, starters, wording
from .catalog import Directory, configured_words, safe_diagram
from .editor_views_forms import (
    ADVANCED,
    EdgeForm,
    FieldForm,
    StepForm,
    clean_deadline,
    declared_fields,
    people_field,
    unit_choices,
)
from .errors import FlowUnavailable
from .labels import LABELS
from .models import FlowDraft, FlowStepAssignment
from .policies import is_flow_admin, require_flow_app
from .spec import FlowSpec, Sla
from .validation import FLOW_KEY
from .views import STALE, TEMPLATES, _draft_messages, _people_labels, _revision

__all__ = ["EdgeForm", "FieldForm", "StepForm", "editor", "new"]


def owner_enabled(owner):
    try:
        require_flow_app(owner)
    except FlowUnavailable:
        raise Http404 from None


# A new flow: how to start, then the details of that way.
STARTS = ("approval", "copy", "blank")


class StartForm(forms.Form):
    start = forms.ChoiceField(
        label=_("Como começar"),
        initial="approval",
        choices=(
            ("approval", _("Aprovação simples")),
            ("copy", _("Duplicar um fluxo")),
            ("blank", _("Começar do zero")),
        ),
        widget=ChoiceCards(
            descriptions={
                "approval": _("Alguém pede e outra pessoa aprova ou recusa."),
                "copy": _("Copia um que já funciona e muda o que precisar."),
                "blank": _("Você cria cada etapa, para casos diferentes."),
            },
            icons={"approval": "check-circle", "copy": "copy", "blank": "plus"},
        ),
    )


def key_field():
    return forms.RegexField(
        FLOW_KEY,
        label=_("Nome interno"),
        max_length=100,
        required=False,
        help_text=_("Como o aplicativo chama o fluxo (aplicativo.nome). Vazio: sai do nome."),
    )


class BlankForm(forms.Form):
    sections = (
        (None, (("label", 6), ("subject_table", 6))),
        (ADVANCED, ("key",), {"collapsed": True}),
    )
    label = forms.CharField(label=_("Nome do fluxo"), max_length=200)
    subject_table = forms.ChoiceField(label=_("O que é pedido"))
    key = key_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subject_table"].choices = starters.subject_tables()


class CopyForm(forms.Form):
    sections = ((None, ("source", "label")), (ADVANCED, ("key",), {"collapsed": True}))
    source = forms.ChoiceField(label=_("Fluxo para copiar"))
    label = forms.CharField(label=_("Nome da cópia"), max_length=200)
    key = key_field()

    def __init__(self, *args, sources, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["source"]
        if len(sources) <= 5:
            field.widget = ChoiceCards(descriptions={s.key: f"{s.steps} · {s.app}" for s in sources})
            field.choices = [(s.key, s.label) for s in sources]
        else:
            field.choices = [(s.key, f"{s.label} · {s.steps}") for s in sources]


class ApprovalForm(forms.Form):
    """Everything a simple approval needs, in one page."""

    sections = (
        (_("O pedido"), (("label", 6), ("subject_table", 6))),
        (_("A decisão"), (("groups", 6), ("people", 6), ("deadline", 3), ("deadline_unit", 3), "refusal")),
        (ADVANCED, ("key",), {"collapsed": True}),
    )
    label = forms.CharField(label=_("Nome do fluxo"), max_length=200)
    subject_table = forms.ChoiceField(label=_("O que é pedido"))
    deadline = forms.IntegerField(
        label=_("Prazo"), required=False, min_value=1, max_value=600000, help_text=_("Vazio: sem prazo.")
    )
    deadline_unit = forms.ChoiceField(label=_("Em"), required=False)
    refusal = forms.ChoiceField(
        label=_("Se for recusado"),
        initial="return",
        choices=(("return", _("Volta para quem pediu")), ("close", _("Encerra o pedido"))),
        widget=ChoiceCards(
            descriptions={
                "return": _("A pessoa corrige e pede de novo."),
                "close": _("O comentário de quem recusou fica no histórico."),
            }
        ),
    )
    key = key_field()

    def __init__(self, *args, organization_id, calendar, **kwargs):
        super().__init__(*args, **kwargs)
        self.calendar = calendar
        self.fields["subject_table"].choices = starters.subject_tables()
        self.fields["deadline_unit"].choices = unit_choices(calendar)
        for kind, label in (("groups", _("Grupos que aprovam")), ("people", _("Pessoas que aprovam"))):
            self.fields[kind] = people_field(
                kind, label, organization_id, help_text=_("Basta uma pessoa decidir.") if kind == "groups" else ""
            )

    def clean(self):
        data = super().clean()
        if not self.errors and not (data.get("groups") or data.get("people")):
            self.add_error("groups", gettext("Escolha um grupo ou uma pessoa."))
        self.deadline = clean_deadline(self, data.get("deadline"), data.get("deadline_unit"), self.calendar)
        return data

    def create(self, actor, *, publish):
        d = self.cleaned_data
        sla = Sla(due_seconds=self.deadline[0], business_hours=self.deadline[1]) if self.deadline else None
        return starters.create_simple_approval(
            actor,
            label=d["label"],
            subject_table=d["subject_table"],
            groups=d["groups"],
            people=d["people"],
            refusal=d["refusal"],
            sla=sla,
            key=d["key"],
            publish=publish,
        )


def _calendar():
    from skeleton.tenancy.business_hours import organization_calendar

    return organization_calendar()


def _start_of(request):
    """Which way the person chose; a bare POST is the blank form, as before the choice existed."""
    if request.GET.get("copy"):
        return "copy"
    start = request.GET.get("start", "")
    if start in STARTS:
        return start
    return "blank" if request.method == "POST" else ""


def _new_form(request, start, organization_id, sources):
    data = request.POST if request.method == "POST" else None
    if start == "approval":
        return ApprovalForm(data, organization_id=organization_id, calendar=_calendar())
    if start == "copy":
        source = request.GET.get("copy", "")
        if source and source not in {item.key for item in sources}:
            raise Http404
        original = next((item for item in sources if item.key == source), None)
        name = gettext("%(label)s (cópia)") % {"label": original.label} if original else ""
        initial = {"source": source, "label": name[:200]}
        if data is not None and source:
            data = {**data.dict(), "source": source}
        return CopyForm(data, sources=sources, initial=initial)
    return BlankForm(data)


@tenant_page()
@require_http_methods(["GET", "POST"])
def new(request, organization_id):
    if not is_flow_admin(request.user):
        raise Http404
    start = _start_of(request)
    url = reverse("flows:new", args=[organization_id])
    first = {"number": 1, "label": gettext("Como começar"), "current": not start, "done": bool(start), "url": url}
    steps = [first, {"number": 2, "label": gettext("Detalhes"), "current": bool(start), "done": False}]
    context = {
        "organization_id": organization_id,
        "start": start,
        "steps": steps,
        "drafts_url": _drafts_url(organization_id),
    }
    if not start:
        return render(request, TEMPLATES + "new.html", {**context, "form": StartForm()})
    sources = starters.copy_sources(request.user) if start == "copy" else ()
    form = _new_form(request, start, organization_id, sources)
    if form.is_valid():
        d = form.cleaned_data
        publish = start == "approval" and request.POST.get("intent") == "publish"
        try:
            with transaction.atomic():
                if start == "approval":
                    item = form.create(request.user, publish=publish)
                elif start == "copy":
                    item = starters.copy_flow(request.user, source=d["source"], label=d["label"], key=d["key"])
                else:
                    item = _blank(request.user, d)
        except ValidationError as error:
            form.add_error(None, " ".join(_draft_messages(error)))
        else:
            return _created(request, organization_id, item, published=publish)
    diagram = None
    if start == "approval":
        table = next(iter(form.fields["subject_table"].choices), ("app.record", ""))[0]
        refusal = form["refusal"].value()
        spec = starters.simple_approval(
            key="app.flow", label="x", subject_table=table, refusal="close" if refusal == "close" else "return"
        )
        diagram = safe_diagram(spec)
    return render(
        request,
        TEMPLATES + "new.html",
        {**context, "form": form, "sources": sources, "diagram": diagram},
        status=400 if form.is_bound else 200,
    )


def _drafts_url(organization_id):
    return reverse("flows:drafts", args=[organization_id])


def _blank(actor, values):
    app_label = values["subject_table"].split(".")[0]
    raw = {
        "key": values["key"] or starters.flow_key(app_label, values["label"]),
        "label": values["label"],
        "owner_app": app_label,
        "subject_table": values["subject_table"],
        "steps": [{"key": "start", "kind": "start", "label": gettext("Pedido")}],
        "transitions": [],
    }
    return definitions.save_draft(actor, specification=raw)


def _created(request, organization_id, item, *, published):
    if published:
        messages.success(request, gettext("Fluxo publicado. Os pedidos começam pelo aplicativo dono do fluxo."))
        return redirect("flows:catalog-detail", organization_id, item.key)
    messages.success(request, gettext("Rascunho criado. Ele só vale depois de publicar."))
    return redirect("flows:editor", organization_id, item.sysid)


# The editor.
def form_parts(raw):
    """The forms of a draft: ``{part: (title, fields)}`` for the request, the steps and the actions."""
    result = {}

    def fields(part, title, parent, name):
        result[part] = (title, (parent.get(name) or {}).get("fields", []))

    fields("start", gettext("Dados do pedido"), raw, "start_form")
    names = {step["key"]: wording.step_name(step) for step in raw["steps"]}
    for index, step in enumerate(raw["steps"]):
        if step["kind"] in ("task", "approval", "wait", "service"):
            outputs = step["kind"] == "service"
            title = gettext("Resultado de “%(step)s”") if outputs else gettext("Formulário de “%(step)s”")
            fields(f"s{index}", title % {"step": names[step["key"]]}, step, "outputs" if outputs else "form")
    tasks = {s["key"] for s in raw["steps"] if s["kind"] == "task"}
    for index, edge in enumerate(raw["transitions"]):
        if (edge["source"] not in tasks or edge.get("on")) and not edge.get("form"):
            continue
        action = edge.get("label") or gettext("seguir")
        title = gettext("Ao escolher “%(action)s” em “%(step)s”")
        fields(f"t{index}", title % {"action": action, "step": names.get(edge["source"], "")}, edge, "form")
    return result


def bind_fields(raw, part, items):
    parent = raw if part == "start" else raw["steps" if part.startswith("s") else "transitions"][int(part[1:])]
    name = "start_form" if part == "start" else "outputs" if parent.get("kind") == "service" else "form"
    parent[name] = {"fields": items} if items else None


def _replace_outcome(expr, old, new):
    if isinstance(expr, dict):
        if expr.get("field") == "@outcome." + old:
            expr["field"] = "@outcome." + new
        for item in expr.get("items") or ():
            _replace_outcome(item, old, new)


def rename_step(raw, old, new):
    """Carry a new internal name to everything of the draft that points to the step."""
    for edge in raw["transitions"]:
        for name in ("source", "target"):
            if edge.get(name) == old:
                edge[name] = new
        _replace_outcome(edge.get("condition"), old, new)
    for step in raw["steps"]:
        if step.get("join") == old:
            step["join"] = new
    chosen = raw.get(definitions.STEP_ASSIGNMENTS)
    if isinstance(chosen, dict) and old in chosen:
        chosen[new] = chosen.pop(old)


def touching(raw, key):
    """The paths that enter or leave a step: they make no sense without it."""
    return [edge for edge in raw["transitions"] if key in (edge.get("source"), edge.get("target"))]


def remove_step(raw, index):
    key = raw["steps"][index]["key"]
    gone = touching(raw, key)
    raw["transitions"] = [edge for edge in raw["transitions"] if edge not in gone]
    del raw["steps"][index]
    for step in raw["steps"]:
        if step.get("join") == key:
            step["join"] = ""
    set_people(raw, key, None)


def set_people(raw, key, entry):
    chosen = raw.get(definitions.STEP_ASSIGNMENTS)
    chosen = dict(chosen) if isinstance(chosen, dict) else {}
    chosen.pop(key, None)
    if entry is not None:
        chosen[key] = entry
    raw.pop(definitions.STEP_ASSIGNMENTS, None)
    if chosen:
        raw[definitions.STEP_ASSIGNMENTS] = chosen


class _Editor:
    """One request of the editor: the draft, the part on the screen and its form."""

    def __init__(self, request, organization_id, item):
        self.request, self.organization_id, self.item = request, organization_id, item
        self.raw = deepcopy(item.specification)
        self.spec = FlowSpec.from_json({**item.specification, "version": 1})
        self.part = request.GET.get("part", "steps")
        self.forms = form_parts(self.raw)
        if self.part in ("steps", "transitions"):
            self.items = self.raw[self.part]
        elif self.part == "forms":
            self.items = []
        else:
            self.title, self.items = self.forms[self.part]
        self.view = self.part if self.part in ("steps", "transitions") else "forms"
        given = request.GET.get("index")
        self.index = int(given) if given else len(self.items)
        if not 0 <= self.index <= len(self.items):
            raise Http404
        self.old = self.items[self.index] if self.index < len(self.items) else {}
        self.publishing = request.POST.get("intent") == "publish"
        only_publishing = self.publishing and request.POST.get("editing") != "1"
        self.editing = self.part != "forms" and not only_publishing
        if request.method == "GET":
            self.editing = self.editing and (given is not None or "new" in request.GET)
        self.form = self._form() if self.editing else None

    def _form(self):
        data = self.request.POST if self.request.method == "POST" else None
        if self.part == "steps":
            from skeleton.tenancy.setting_locks import locked_values

            key = self.old.get("key")
            self.stored = (
                FlowStepAssignment.objects.filter(flow_key=self.item.key, step_key=key).first() if key else None
            )
            pending = definitions.pending_assignments(self.raw).get(key)
            stored = self.stored
            in_use = (
                {name: getattr(stored, name) for name in ("groups", "people", "mode", "revision")} if stored else {}
            )
            return StepForm(
                data,
                owner=self.item.app_label,
                initial=self.old,
                raw=self.raw,
                organization_id=self.organization_id,
                chosen=pending or in_use,
                calendar=_calendar(),
                locked="flows.assignments" in locked_values(),
            )
        if self.part == "transitions":
            initial = self.old or {
                "source": self.request.GET.get("source", ""),
                "on": self.request.GET.get("on", ""),
            }
            return EdgeForm(data, raw=self.raw, initial=initial)
        taken = {name for name, _label, _kind in declared_fields(self.raw)}
        return FieldForm(data, taken=taken, initial={**self.old, "choices": "\n".join(self.old.get("choices", []))})

    def apply(self):
        """Put the form in the draft; ``ValidationError`` when a field was refused."""
        if not self.form.is_valid():
            raise ValidationError(gettext("Revise os campos."))
        part = self.form.apply(self.old)
        if self.part == "steps":
            if self.old and part["key"] != self.old["key"]:
                rename_step(self.raw, self.old["key"], part["key"])
            set_people(self.raw, part["key"], self.form.people_entry(self.stored))
        self.items[self.index : self.index + 1] = [part]
        if self.view == "forms":
            bind_fields(self.raw, self.part, self.items)

    def remove(self):
        if self.part == "steps":
            if self.old.get("kind") == "start":
                raise ValidationError(gettext("Todo fluxo precisa do início."))
            remove_step(self.raw, self.index)
        else:
            self.items.pop(self.index)
            if self.view == "forms":
                bind_fields(self.raw, self.part, self.items)

    def list_url(self):
        return f"{self.request.path}?part={self.view}"


def _editor(request, organization_id, sysid):
    """The editor of a draft, or ``None`` when its JSON is not whole enough for these screens."""
    if not is_flow_admin(request.user):
        raise Http404
    try:
        item = definitions.draft(request.user, sysid)
    except FlowDraft.DoesNotExist:
        raise Http404 from None
    owner_enabled(item.app_label)
    try:
        return _Editor(request, organization_id, item)
    except (KeyError, TypeError, ValueError, AttributeError, StopIteration):
        return None


def _describe_removal(page):
    """Taking a step out also takes the paths through it: said before it happens."""
    name = wording.step_name(page.old)
    count = len(touching(page.raw, page.old["key"]))
    consequences = []
    if count:
        consequences.append(
            ngettext(
                "O caminho que passa por ela também sai do rascunho.",
                "Os %(count)s caminhos que passam por ela também saem do rascunho.",
                count,
            )
            % {"count": count}
        )
    if page.item.published_version:
        consequences.append(
            gettext("Os processos em andamento e a versão publicada não mudam até você publicar outra.")
        )
    return Confirmation(
        title=gettext("Remover a etapa “%(step)s”") % {"step": name},
        subject=gettext("%(flow)s · rascunho") % {"flow": page.item.label},
        eyebrow=gettext("Fluxos"),
        message=gettext("A etapa e quem faz ela saem deste rascunho."),
        submit_label=gettext("Remover etapa"),
        cancel_url=f"{page.request.path}?part=steps&index={page.index}#edit",
        hidden={"revision": page.item.revision, "intent": "remove"},
        consequences=tuple(consequences),
        reversible=True,  # Only the draft changes: the step may be added again.
        context={"organization_id": page.organization_id},
    )


def _publish(request, organization_id, item, *, saved):
    """Publish the saved draft. What was saved stays when the publication is refused."""
    try:
        with transaction.atomic():
            done = definitions.publish_draft(request.user, draft_id=item.sysid, expected_revision=item.revision)
    except ValidationError as error:
        pending = wording.missing(item.problems, item.specification)
        why = " ".join(row.text for row in pending) or " ".join(_draft_messages(error))
        prefix = (
            gettext("Rascunho salvo; a versão não foi publicada.") if saved else gettext("Ainda não dá para publicar.")
        )
        messages.error(request, f"{prefix} {why}")
        return redirect("flows:editor", organization_id, item.sysid)
    messages.success(request, gettext("Versão %(version)s publicada.") % {"version": done.published_version})
    return redirect("flows:catalog-detail", organization_id, item.key)


@tenant_page()
@require_http_methods(["GET", "POST"])
def editor(request, organization_id, sysid):
    page = _editor(request, organization_id, sysid)
    if page is None:
        return redirect("flows:draft", organization_id, sysid)
    item, form, status = page.item, page.form, 200
    if request.method == "GET" and page.part == "steps" and page.old and "remove" in request.GET:
        if page.old.get("kind") == "start":
            raise Http404
        return confirmation_page(request, _describe_removal(page))
    if request.method == "POST":
        revision = _revision(request)
        try:
            if revision != item.revision:
                raise ConcurrentUpdate("CAS")
            if form is None:
                if not page.publishing:
                    raise Http404
                return _publish(request, organization_id, item, saved=False)
            if request.POST.get("intent") == "remove" and page.old:
                page.remove()
            else:
                page.apply()
            with transaction.atomic():
                item = definitions.save_draft(
                    request.user, specification=page.raw, draft_id=sysid, expected_revision=revision
                )
            if page.publishing:
                return _publish(request, organization_id, item, saved=True)
            messages.success(request, gettext("Rascunho salvo."))
            return redirect(page.list_url())
        except ConcurrentUpdate:
            if form is None:
                messages.error(request, STALE)
                return redirect("flows:editor", organization_id, sysid)
            form.add_error(None, STALE)
            status = 409
        except ValidationError as error:
            if not form.errors:
                form.add_error(None, " ".join(_draft_messages(error)))
            status = 400
    context = _editor_context(request, page)
    context["revision"] = _revision(request) if request.method == "POST" else item.revision
    return render(request, TEMPLATES + "editor.html", context, status=status)


def _people_of(entries):
    return [person for entry in entries for person in entry.people]


def _editor_context(request, page):
    item, spec, view = page.item, page.spec, page.view
    pending = wording.missing(item.problems, item.specification)
    base = request.path
    context = {
        "organization_id": page.organization_id,
        "draft": item,
        "form": page.form,
        "part": page.part,
        "view": view,
        "old": page.old,
        "index": page.index,
        "next_version": (item.published_version or 0) + 1,
        "missing": [{"text": row.text, "url": _missing_url(page, row)} for row in pending],
        "views": [
            {"label": label, "url": f"{base}?part={name}", "current": view == name}
            for name, label in (
                ("steps", gettext("Etapas")),
                ("transitions", gettext("O que acontece depois")),
                ("forms", gettext("Formulários")),
            )
        ],
        "breadcrumbs": [
            {"label": gettext("Fluxos"), "url": reverse("flows:catalog", args=[page.organization_id])},
            {"label": gettext("Rascunhos"), "url": _drafts_url(page.organization_id)},
            {"label": item.label or gettext("Fluxo sem nome")},
        ],
    }
    if view == "forms":
        context["forms"] = [
            {
                "part": part,
                "title": title,
                "fields": [{**field, "type_label": LABELS.get(field.get("type", "str"), "")} for field in fields],
            }
            for part, (title, fields) in page.forms.items()
        ]
        return context
    index_of = {step.key: number for number, step in enumerate(spec.steps)}
    paths = wording.paths(spec)
    steps = [{"key": step.key, "index": index_of[step.key], "name": wording.step_name(step), "detail": wording.decision_words(step), "kind": step.kind, "paths": paths[step.key]} for step in spec.steps]  # fmt: skip
    if view == "transitions":
        context["steps"] = [row for row in steps if row["kind"] != "end"]
        return context
    diagram = safe_diagram(spec)
    for node in diagram["nodes"] if diagram else ():
        node["target"] = f"?part=steps&index={index_of[node['key']]}#edit"
    context["diagram"] = diagram
    directory = Directory()
    chosen = {key: SimpleNamespace(**{"groups": [], "people": [], **entry}) for key, entry in definitions.pending_assignments(page.raw).items()}  # fmt: skip
    in_use = {step: row for (flow, step), row in directory.settings.items() if flow == item.key}
    names = _people_labels(request, _people_of([*chosen.values(), *in_use.values()]))
    incomplete = {row.step for row in pending}
    for row, step in zip(steps, spec.steps, strict=True):
        entry = chosen.get(step.key, in_use.get(step.key))
        words = configured_words(directory, entry, names) if entry is not None else ""
        row["who"] = words or wording.who_words(step, spec, directory)
        row["state"] = "step_missing" if step.key in incomplete else "step_ok"
    context["steps"] = steps
    return context


def _missing_url(page, row):
    """Where the person fixes what a draft lacks."""
    if row.part == "json":
        return reverse("flows:draft", args=[page.organization_id, page.item.sysid])
    if row.part == "steps" and row.step:
        index = next((i for i, step in enumerate(page.spec.steps) if step.key == row.step), None)
        if index is not None:
            return f"{page.request.path}?part=steps&index={index}#edit"
    return f"{page.request.path}?part={row.part}" + (f"#from-{row.step}" if row.step else "")
