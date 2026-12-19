"""Edição por partes da mesma especificação usada pelo editor avançado."""

from copy import deepcopy

from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system.registry import all_specs
from skeleton.web.views import tenant_page

from . import definitions, registry
from .catalog import condition, safe_diagram
from .errors import FlowUnavailable
from .labels import LABELS
from .models import FlowDraft
from .policies import is_flow_admin, require_flow_app
from .spec import COMPARISONS, FIELD_TYPES, POLICIES, STEP_KINDS, FlowSpec
from .validation import NAME
from .views import STALE, TEMPLATES, _revision


def choices(values):
    return [(v, LABELS.get(v, v)) for v in values]


def registered(owner, kind):
    return [("", "—")] + [(n, f"{n} · {app}") for n, app in registry.registered_names()[kind] if app == owner]


def owner_enabled(owner):
    try:
        require_flow_app(owner)
    except FlowUnavailable:
        raise Http404 from None


class NewFlow(forms.Form):
    key = forms.CharField(label=_("Chave (aplicativo.nome)"), max_length=100)
    label = forms.CharField(label=_("Nome"), max_length=200)
    subject_table = forms.ChoiceField(label=_("Tabela do registro"))


@tenant_page()
@require_http_methods(["GET", "POST"])
def new(request, organization_id):
    if not is_flow_admin(request.user):
        raise Http404
    source = request.GET.get("copy")
    original = None
    if source:
        try:
            original = registry.get_flow(source)
        except KeyError:
            raise Http404 from None
        if not original.allow_copy:
            raise Http404
        owner_enabled(original.owner_app)
    form = NewFlow(request.POST if request.method == "POST" else None)
    if original:
        field = form.fields["subject_table"]
        field.disabled = True
        field.initial = original.subject_table
        field.choices = choices([original.subject_table])
    else:
        tables = []
        for spec in all_specs():
            if not spec.expose_api:
                continue
            try:
                require_flow_app(spec.model._meta.app_label)
            except FlowUnavailable:
                continue
            tables.append(spec.model._meta.label_lower)
        form.fields["subject_table"].choices = choices(sorted(tables))
    if form.is_valid():
        values = form.cleaned_data
        raw = original.to_json() if original else {"steps": [{"key": "start", "kind": "start"}], "transitions": []}
        raw.pop("allow_copy", None)
        raw.update(values, owner_app=values["subject_table"].split(".")[0])
        try:
            item = definitions.save_draft(request.user, specification=raw)
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        else:
            return redirect("flows:editor", organization_id, item.sysid)
    return render(
        request,
        TEMPLATES + "editor.html",
        dict(form=form, organization_id=organization_id),
        status=400 if form.is_bound else 200,
    )


class StepForm(forms.Form):
    sections = (
        (None, (("key", 6), ("kind", 6), "label")),
        (_("Responsáveis"), ("assignment", "value", "rule"), {"show_when": "kind=task|approval"}),
        (_("Aprovação"), ("policy", "quorum"), {"show_when": "kind=approval"}),
        (_("Serviço"), ("handler",), {"show_when": "kind=service"}),
        (_("Temporizador"), ("delay_seconds",), {"show_when": "kind=timer"}),
        (_("Espera"), ("signal", "event", "correlate"), {"show_when": "kind=wait"}),
        (_("Subfluxo"), ("flow", "flow_version"), {"show_when": "kind=subflow"}),
        (_("Retorno dos ramos"), ("join",), {"show_when": "kind=parallel|inclusive"}),
        (_("Fim"), ("outcome",), {"show_when": "kind=end"}),
    )
    key = forms.RegexField(NAME, label=_("Chave"), max_length=64)
    label = forms.CharField(label=_("Nome"), max_length=200, required=False)
    kind = forms.ChoiceField(label=_("Tipo"), choices=choices(STEP_KINDS))
    assignment = forms.ChoiceField(
        label=_("Responsável padrão"),
        required=False,
        choices=[
            ("starter", "Quem iniciou"),
            ("subject_owner", "Dono do registro"),
            ("group", "Grupo"),
            ("role", "Papel"),
            ("field", "Campo"),
            ("rule", "Regra da app"),
            ("profile", "Perfil"),
        ],
    )
    value = forms.CharField(
        label=_("Código ou campo"),
        help_text=_("Código do grupo, papel ou perfil, ou campo."),
        required=False,
        max_length=100,
    )
    rule = forms.ChoiceField(label=_("Regra de atribuição"), required=False)
    policy = forms.ChoiceField(label=_("Política"), required=False, choices=choices(POLICIES))
    quorum = forms.IntegerField(label=_("Quórum"), required=False, min_value=0)
    handler = forms.ChoiceField(label=_("Serviço da app"), required=False)
    delay_seconds = forms.IntegerField(label=_("Temporizador em segundos"), required=False, min_value=0)
    signal = forms.CharField(label=_("Sinal de espera"), required=False)
    event = forms.CharField(label=_("Evento de espera"), required=False)
    correlate = forms.CharField(label=_("Correlação"), required=False)
    flow = forms.CharField(label=_("Subfluxo"), required=False)
    flow_version = forms.IntegerField(label=_("Versão"), required=False, min_value=1)
    join = forms.CharField(label=_("Etapa de junção"), required=False)
    outcome = forms.CharField(label=_("Resultado final"), required=False)

    def __init__(self, *args, owner, initial, **kwargs):
        assignment = next(iter(initial.get("assignees", [])), {})
        super().__init__(
            *args,
            initial={
                **initial,
                "assignment": assignment.get("kind", "starter"),
                "rule": assignment.get("value") if assignment.get("kind") == "rule" else "",
                "value": assignment.get("value", ""),
            },
            **kwargs,
        )
        from skeleton.web.form_widgets import show_when

        show_when(self.fields["value"], "assignment", "group", "role", "profile", "field")
        show_when(self.fields["rule"], "assignment", "rule")
        show_when(self.fields["quorum"], "policy", "quorum")
        self.fields["handler"].choices = registered(owner, "handlers")
        self.fields["rule"].choices = registered(owner, "assignments")

    def apply(self, old):
        d = self.cleaned_data
        kind = d["kind"]
        result = dict(old) if kind == old.get("kind") else {}
        result.update(key=d["key"], kind=kind, label=d["label"])
        if kind == "end" and not d["outcome"]:
            d["outcome"] = d["key"]
        if kind in ("task", "approval"):
            target = d["assignment"] or "starter"
            value = d["rule"] if target == "rule" else "" if target in ("starter", "subject_owner") else d["value"]
            if (
                not old.get("assignees")
                or self.changed_data
                and set(self.changed_data) & {"assignment", "value", "rule"}
            ):
                result["assignees"] = [dict(kind=target, value=value)]
            elif "assignees" not in result:
                result["assignees"] = old["assignees"]
        if kind == "approval":
            result.update(policy=d["policy"] or "any", quorum=d["quorum"] or 0)
        keys = {
            "service": ["handler"],
            "timer": ["delay_seconds"],
            "wait": ["signal", "event", "correlate"],
            "subflow": ["flow", "flow_version"],
            "parallel": ["join"],
            "inclusive": ["join"],
            "end": ["outcome"],
        }
        for k in keys.get(kind, []):
            result[k] = d[k] if d[k] is not None else 0
        return result


class EdgeForm(forms.Form):
    sections = (
        (None, (("source", 6), ("target", 6), "on", "default")),
        (_("Ação da tarefa"), ("key", "label", "danger")),
        (_("Condição"), ("combine",)),
        (
            _("Expressão"),
            ("field", "operator", "value", "condition_name", "negate"),
            {"show_when": "combine=all|any|replace"},
        ),
    )
    source = forms.ChoiceField(label=_("Origem"))
    target = forms.ChoiceField(label=_("Destino"))
    key = forms.CharField(label=_("Ação"), required=False, max_length=64)
    label = forms.CharField(label=_("Nome da ação"), required=False, max_length=200)
    on = forms.CharField(
        label=_("Resultado"),
        help_text=_("Use approved para aprovação e rejected para rejeição."),
        required=False,
        max_length=64,
    )
    default = forms.BooleanField(label=_("Saída padrão"), required=False)
    danger = forms.BooleanField(label=_("Pedir confirmação"), required=False)
    combine = forms.ChoiceField(
        label=_("Condição"),
        required=False,
        choices=[("keep", "Manter"), ("replace", "Substituir"), ("all", "E"), ("any", "Ou"), ("clear", "Remover")],
    )
    field = forms.CharField(label=_("Campo"), required=False, max_length=100)
    operator = forms.ChoiceField(
        label=_("Operador"), required=False, choices=choices((*COMPARISONS, "truthy", "in", "call"))
    )
    value = forms.CharField(label=_("Valor"), help_text=_("Para in, separe os valores por vírgulas."), required=False)
    condition_name = forms.ChoiceField(label=_("Condição da app"), required=False)
    negate = forms.BooleanField(label=_("Negar a condição"), required=False)

    def __init__(self, *args, raw, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["condition_name"].choices = registered(raw["owner_app"], "conditions")
        self.fields["source"].choices = self.fields["target"].choices = [
            (s["key"], s.get("label") or s["key"]) for s in raw["steps"]
        ]

    def apply(self, old):
        d = self.cleaned_data
        result = {**old, **{k: d[k] for k in ("source", "target", "label", "key", "on", "default", "danger")}}
        mode = d["combine"]
        if mode == "clear" or d["default"]:
            result.pop("condition", None)
        elif mode in ("replace", "all", "any"):
            op = d["operator"] or "eq"
            node = {"op": op}
            if op == "call":
                node["name"] = d["condition_name"]
            else:
                node["field"] = d["field"]
                if op != "truthy":
                    node["value"] = [v.strip() for v in d["value"].split(",")] if op == "in" else d["value"]
            if d["negate"]:
                node = {"op": "not", "items": [node]}
            if mode in ("all", "any") and old.get("condition"):
                node = {"op": mode, "items": [old["condition"], node]}
            result["condition"] = node
        return result


class FieldForm(forms.Form):
    sections = (
        (None, (("name", 6), ("type", 6), "label", ("section", 8), ("width", 4))),
        (_("Propriedades"), (("required", 6), ("sensitive", 6), ("personal", 6), ("summary", 6))),
        (_("Escolha"), ("choices",), {"show_when": "type=choice"}),
    )
    name = forms.RegexField(NAME, label=_("Chave"), max_length=64)
    label = forms.CharField(label=_("Nome"), required=False, max_length=200)
    type = forms.ChoiceField(label=_("Tipo"), choices=choices(FIELD_TYPES))
    required = forms.BooleanField(label=_("Obrigatório"), required=False)
    sensitive = forms.BooleanField(label=_("Sensível"), required=False)
    personal = forms.BooleanField(label=_("Pessoal"), required=False)
    summary = forms.BooleanField(label=_("Resumo"), required=False)
    choices = forms.CharField(
        label=_("Opções (uma por linha)"), widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    section = forms.CharField(label=_("Seção"), required=False, max_length=100)
    width = forms.IntegerField(label=_("Largura (1 a 12)"), min_value=0, max_value=12, required=False)

    def apply(self, old):
        d = {**old, **self.cleaned_data}
        d["choices"] = d["choices"].splitlines()
        if d["choices"] != old.get("choices"):
            d.pop("choice_labels", None)
        d["width"] = d["width"] or 0
        return d


def parts(raw):
    result = {"steps": ("Etapas", raw["steps"]), "transitions": ("Transições", raw["transitions"])}

    def fields(key, title, parent, name):
        result[key] = (title, parent.get(name, {}).get("fields", []) if parent.get(name) else [])

    fields("start", "Formulário inicial", raw, "start_form")
    for index, step in enumerate(raw["steps"]):
        if step["kind"] in ("task", "approval", "wait", "service"):
            fields(f"s{index}", "Campos · " + step["key"], step, "outputs" if step["kind"] == "service" else "form")
    tasks = {s["key"] for s in raw["steps"] if s["kind"] == "task"}
    for index, edge in enumerate(raw["transitions"]):
        if (edge["source"] not in tasks or edge.get("on")) and not edge.get("form"):
            continue
        fields(f"t{index}", f"Campos · {edge['source']} → {edge['target']}", edge, "form")
    return result


def bind_fields(raw, part, items):
    if part in ("steps", "transitions"):
        return
    parent = raw if part == "start" else raw["steps" if part.startswith("s") else "transitions"][int(part[1:])]
    name = "start_form" if part == "start" else "outputs" if parent.get("kind") == "service" else "form"
    parent[name] = {"fields": items} if items else None


@tenant_page()
@require_http_methods(["GET", "POST"])
def editor(request, organization_id, sysid):
    if not is_flow_admin(request.user):
        raise Http404
    try:
        item = definitions.draft(request.user, sysid)
    except FlowDraft.DoesNotExist:
        raise Http404 from None
    owner_enabled(item.app_label)
    raw = deepcopy(item.specification)
    part = request.GET.get("part", "steps")
    try:
        sections = parts(raw)
        title, items = sections[part]
        index = int(request.GET.get("index", len(items)))
        if not 0 <= index <= len(items):
            raise Http404
        old = items[index] if index < len(items) else {}
        data = request.POST if request.method == "POST" else None
        if part == "steps":
            form = StepForm(data, owner=item.app_label, initial=old)
        elif part == "transitions":
            form = EdgeForm(data, raw=raw, initial=old)
        else:
            form = FieldForm(data, initial={**old, "choices": "\n".join(old.get("choices", []))})
    except (KeyError, TypeError, ValueError, AttributeError):
        return redirect("flows:draft", organization_id, sysid)
    status = 200
    if request.method == "POST":
        try:
            intent = request.POST.get("intent")
            revision = _revision(request)
            if revision != item.revision:
                raise ConcurrentUpdate("CAS")
            if intent == "publish":
                definitions.publish_draft(request.user, draft_id=sysid, expected_revision=revision)
                return redirect("flows:catalog-detail", organization_id, item.key)
            if intent == "remove" and old:
                items.pop(index)
            elif form.is_valid():
                items[index : index + 1] = [form.apply(old)]
            else:
                raise ValidationError("Revise os campos.")
            bind_fields(raw, part, items)
            definitions.save_draft(request.user, specification=raw, draft_id=sysid, expected_revision=revision)
            return redirect(request.path + "?part=" + part)
        except ConcurrentUpdate:
            form.add_error(None, STALE)
            status = 409
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
            status = 400
    try:
        spec = FlowSpec.from_json({**item.specification, "version": 1})
        diagram = safe_diagram(spec)
        for edge, parsed in zip(raw["transitions"], spec.transitions, strict=False):
            edge["description"] = condition(parsed.condition)
    except (KeyError, ValueError, TypeError, StopIteration, AttributeError):
        diagram = None
    return render(
        request,
        TEMPLATES + "editor.html",
        dict(
            form=form,
            draft=item,
            sections=sections,
            part=part,
            editing=bool(old),
            title=title,
            diagram=diagram,
            organization_id=organization_id,
            revision=_revision(request) if request.method == "POST" else item.revision,
        ),
        status=status,
    )
