"""The forms of the flow editor: a step, a path between steps and a field of a form (#1487).

Each form reads and writes one part of the draft's JSON. ``apply`` starts from the part as it is, so
what the screen does not show (a reminder, a handler retry, a nested condition) survives an edit.
The words are the ones of who asks and approves; keys, codes and rules of the app are in the
collapsed "Opções avançadas".
"""

from __future__ import annotations

from types import SimpleNamespace

from django import forms
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from skeleton.web.form_widgets import ChoiceCards, LiveMultipleChoiceField, show_when

from . import registry, wording
from .labels import LABELS
from .spec import COMPARISONS, FIELD_TYPES, STEP_KINDS
from .starters import free_key, slug
from .validation import NAME

ADVANCED = _("Opções avançadas")
HUMAN = ("task", "approval")
KINDS = ("approval", "task", "end", "service", "timer", "wait", "exclusive", "inclusive", "parallel", "join", "subflow")
OTHER_ASSIGNMENTS = ("subject_owner", "group", "role", "profile", "rule")
MAX_SECONDS = 366 * 86400
DEFAULT_APPROVER = {"kind": "role", "value": wording.ADMIN_ROLE, "expand": False}


def choices(values):
    return [(v, LABELS.get(v, v)) for v in values]


def registered(owner, kind):
    return [("", "—")] + [(n, n) for n, app in registry.registered_names()[kind] if app == owner]


class OpenChoiceField(forms.ChoiceField):
    """A select that keeps a value written elsewhere (the JSON): the draft's validator judges it."""

    def valid_value(self, value):
        return True


def people_field(kind, label, organization_id, *, disabled=False, initial=(), help_text=""):
    """Groups or people of the organization, searched while typing."""
    from .catalog_views import options

    return LiveMultipleChoiceField(
        label=label,
        source=reverse("flows:search", args=[organization_id, kind]),
        resolve=lambda values: options(kind, values),
        required=False,
        initial=list(initial),
        disabled=disabled,
        max_choices=100,
        help_text=help_text,
    )


def unit_choices(calendar, *, current="", first=""):
    """The units of a deadline; the business ones only with the organization's opening hours."""
    units = ["business_days", "business_hours"] if wording.business_day_seconds(calendar) else []
    units += ["days", "hours", "minutes"]
    if current and current not in units:
        units.insert(0, current)
    if first in units:
        units.sort(key=lambda item: item != first)
    return [(unit, wording.UNITS[unit]) for unit in units]


def clean_deadline(form, amount, unit, calendar):
    """``(seconds, business_hours)`` of the fields, or ``None`` after adding the error to the form."""
    if not amount:
        return None
    if unit == "business_days" and not wording.business_day_seconds(calendar):
        form.add_error("deadline_unit", gettext("Defina antes o horário de funcionamento."))
        return None
    seconds, business = wording.deadline_seconds(amount, unit or "days", calendar)
    if not 60 <= seconds <= MAX_SECONDS:
        form.add_error("deadline", gettext("Use um prazo de até um ano."))
        return None
    return seconds, business


class StepForm(forms.Form):
    """One step. ``chosen`` is who does it today: the draft's pending choice or the one in use."""

    label = forms.CharField(label=_("Nome da etapa"), max_length=200, required=False)
    kind = forms.ChoiceField(label=_("O que é"), choices=choices(STEP_KINDS))
    assignment = forms.ChoiceField(
        label=_("Quem faz"),
        required=False,
        widget=ChoiceCards(
            descriptions={
                "chosen": _("Grupos e pessoas da organização."),
                "starter": _("A pessoa que começou o pedido."),
                "admins": _("Quem administra a organização."),
                "field": _("Alguém indicado num formulário."),
                "other": _("Escolha nas opções avançadas."),
            }
        ),
    )
    person_field = OpenChoiceField(label=_("Campo do formulário"), required=False)
    deadline = forms.IntegerField(
        label=_("Prazo"), required=False, min_value=1, max_value=600000, help_text=_("Vazio: sem prazo.")
    )
    deadline_unit = forms.ChoiceField(label=_("Contado em"), required=False)
    policy = forms.ChoiceField(
        label=_("Quantos precisam aprovar"),
        required=False,
        choices=[
            ("any", _("Um basta")),
            ("all", _("Todos")),
            ("quorum", _("Uma quantidade")),
            ("sequential", _("Um de cada vez")),
        ],
        widget=ChoiceCards(
            descriptions={
                "any": _("Vale a decisão de quem responder primeiro."),
                "all": _("Cada pessoa decide."),
                "quorum": _("Você diz quantos."),
                "sequential": _("Na ordem em que foram escolhidas."),
            }
        ),
    )
    quorum = forms.IntegerField(label=_("Quantas pessoas"), required=False, min_value=0)
    handler = forms.ChoiceField(label=_("O que o aplicativo faz"), required=False)
    delay = forms.IntegerField(label=_("Esperar"), required=False, min_value=0)
    delay_unit = forms.ChoiceField(label=_("Contado em"), required=False)
    key = forms.RegexField(
        NAME,
        label=_("Nome interno"),
        max_length=64,
        required=False,
        help_text=_("Letras minúsculas, números e _. Vazio: sai do nome da etapa."),
    )
    other_kind = forms.ChoiceField(
        label=_("Tipo de responsável"),
        required=False,
        choices=[
            ("subject_owner", _("Quem cuida do registro")),
            ("group", _("Grupo, pelo código")),
            ("role", _("Papel, pelo código")),
            ("profile", _("Perfil do aplicativo")),
            ("rule", _("Regra do aplicativo")),
        ],
    )
    value = forms.CharField(label=_("Código"), required=False, max_length=100)
    rule = forms.ChoiceField(label=_("Regra"), required=False)
    signal = forms.CharField(label=_("Sinal que o aplicativo envia"), required=False)
    event = forms.CharField(label=_("Evento do aplicativo"), required=False)
    correlate = forms.CharField(label=_("Campo do evento"), required=False)
    flow = forms.CharField(label=_("Fluxo que começa"), required=False)
    flow_version = forms.IntegerField(label=_("Versão"), required=False, min_value=1)
    join = OpenChoiceField(label=_("Onde os caminhos se encontram"), required=False)
    outcome = forms.CharField(label=_("Resultado registrado"), required=False)

    def __init__(self, *args, owner, initial, raw, organization_id, chosen=None, calendar=None, locked=False, **kwargs):
        old, chosen = dict(initial), chosen or {}
        self.old, self.raw, self.calendar, self.locked = old, raw, calendar, locked
        self.chosen = {name: list(chosen.get(name) or ()) for name in ("groups", "people")}
        self.chosen_revision, self.chosen_mode = chosen.get("revision", 0), chosen.get("mode", "queue")
        default = next(iter(old.get("assignees") or []), {})
        assignment = default.get("kind", "chosen")
        has_people = bool(self.chosen["groups"] or self.chosen["people"])
        if has_people:
            assignment = "chosen"
        elif {"expand": False, **default} == DEFAULT_APPROVER:
            assignment = "admins"
        elif assignment in OTHER_ASSIGNMENTS:
            assignment = "other"
        sla = SimpleNamespace(**{"business_hours": False, **old["sla"]}) if old.get("sla") else None
        parts = wording.deadline_parts(sla, calendar) or (None, "")
        self.unit = parts[1]
        waiting = wording.deadline_parts(
            SimpleNamespace(due_seconds=old.get("delay_seconds") or 0, business_hours=False), None
        )
        super().__init__(
            *args,
            initial={
                "kind": "approval",
                "policy": "any",
                **old,
                "assignment": assignment,
                "person_field": default.get("value", "") if default.get("kind") == "field" else "",
                "other_kind": default.get("kind") if default.get("kind") in OTHER_ASSIGNMENTS else "group",
                "rule": default.get("value", "") if default.get("kind") == "rule" else "",
                "value": default.get("value", "") if default.get("kind") in ("group", "role", "profile") else "",
                "deadline": parts[0],
                "deadline_unit": parts[1],
                "delay": waiting[0] if old.get("delay_seconds") else None,
                "delay_unit": waiting[1] if old.get("delay_seconds") else "days",
            },
            **kwargs,
        )
        self.fields["groups"] = people_field(
            "groups", _("Grupos"), organization_id, disabled=locked, initial=self.chosen["groups"]
        )
        self.fields["people"] = people_field(
            "people", _("Pessoas"), organization_id, disabled=locked, initial=self.chosen["people"]
        )
        self._choices(owner, assignment)
        self._visibility()
        advanced = (
            ("key", 6), *((("kind", 6),) if old else ()), ("other_kind", 6), ("value", 6), ("rule", 6),
            ("signal", 6), ("event", 6), ("correlate", 6), ("flow", 8), ("flow_version", 4),
            ("join", 6), ("outcome", 6),
        )  # fmt: skip
        human = {"show_when": "kind=task|approval"}
        self.sections = (
            (None, (("label", 8), *(() if old else (("kind", 4),)))),
            (None, ("assignment", ("groups", 6), ("people", 6), ("person_field", 6)), human),
            (None, (("deadline", 4), ("deadline_unit", 4)), human),
            (None, ("policy", ("quorum", 4)), {"show_when": "kind=approval"}),
            (None, ("handler",), {"show_when": "kind=service"}),
            (None, (("delay", 4), ("delay_unit", 4)), {"show_when": "kind=timer"}),
            (ADVANCED, advanced, {"collapsed": True}),
        )

    def _choices(self, owner, assignment):
        current = self.old.get("kind")
        kinds = ["start"] if current == "start" else list(KINDS)
        self.fields["kind"].choices = choices(kinds)
        fields = [
            (name, label)
            for name, label, kind in declared_fields(self.raw)
            if kind == "user" or name == self.initial["person_field"]
        ]
        self.fields["person_field"].choices = [("", "—"), *fields]
        cards = [("chosen", _("Quem eu escolher")), ("starter", _("Quem pediu")), ("admins", _("Administradores"))]
        if fields:
            cards.append(("field", _("Pessoa do formulário")))
        cards.append(("other", _("Outro responsável")))
        self.fields["assignment"].choices = cards
        self.fields["deadline_unit"].choices = unit_choices(self.calendar, current=self.unit)
        self.fields["delay_unit"].choices = unit_choices(None)
        self.fields["handler"].choices = registered(owner, "handlers")
        self.fields["rule"].choices = registered(owner, "assignments")
        joins = [(s["key"], wording.step_name(s)) for s in self.raw["steps"] if s.get("kind") == "join"]
        self.fields["join"].choices = [("", "—"), *joins]

    def _visibility(self):
        for name in ("groups", "people"):
            show_when(self.fields[name], "assignment", "chosen")
        show_when(self.fields["person_field"], "assignment", "field")
        show_when(self.fields["other_kind"], "assignment", "other")
        show_when(self.fields["value"], "other_kind", "group", "role", "profile")
        show_when(self.fields["rule"], "other_kind", "rule")
        show_when(self.fields["quorum"], "policy", "quorum")
        for name, kind in (("signal", "wait"), ("event", "wait"), ("correlate", "wait"), ("flow", "subflow"), ("flow_version", "subflow"), ("outcome", "end")):  # fmt: skip
            show_when(self.fields[name], "kind", kind)
        show_when(self.fields["join"], "kind", "parallel", "inclusive")

    def clean(self):
        data = super().clean()
        if self.errors or data.get("kind") not in HUMAN:
            return data
        if data.get("assignment") == "chosen" and not (data.get("groups") or data.get("people")):
            self.add_error("groups", gettext("Escolha um grupo ou uma pessoa."))
        if data.get("kind") == "approval" and data.get("policy") == "quorum" and not data.get("quorum"):
            self.add_error("quorum", gettext("Diga quantas pessoas precisam aprovar."))
        self.deadline = clean_deadline(self, data.get("deadline"), data.get("deadline_unit"), self.calendar)
        return data

    def step_key(self):
        taken = {s["key"] for s in self.raw["steps"] if s.get("key") != self.old.get("key")}
        typed = self.cleaned_data["key"]
        if typed or self.old.get("key"):
            return typed or self.old["key"]
        return free_key(slug(self.cleaned_data["label"]), taken)

    def _assignees(self, old):
        d = self.cleaned_data
        target = d["assignment"] or "starter"
        if target == "chosen":
            # The people are the organization's configuration; the definition keeps its default.
            return old.get("assignees") or [dict(DEFAULT_APPROVER)]
        if target == "admins":
            return [dict(DEFAULT_APPROVER)]
        if not set(self.changed_data) & {"assignment", "value", "rule", "other_kind", "person_field"}:
            if old.get("assignees"):
                return old["assignees"]
        if target == "other":
            target = d["other_kind"] or "group"
        value = {"rule": d["rule"], "field": d["person_field"], "starter": "", "subject_owner": ""}.get(
            target, d["value"]
        )
        return [dict(kind=target, value=value)]

    def _sla(self, old):
        if not set(self.changed_data) & {"deadline", "deadline_unit"}:
            return old.get("sla")
        if self.deadline is None:
            return None
        seconds, business = self.deadline
        sla = {"on_overdue": "notify", "escalate_to": [], **(old.get("sla") or {})}
        reminders = [item for item in sla.get("remind_before_seconds", ()) if item < seconds]
        sla.update(due_seconds=seconds, business_hours=business, remind_before_seconds=reminders)
        return sla

    def apply(self, old):
        d = self.cleaned_data
        kind = d["kind"]
        result = dict(old) if kind == old.get("kind") else {}
        result.update(key=self.step_key(), kind=kind, label=d["label"])
        if kind == "end" and not d["outcome"]:
            d["outcome"] = result["key"]
        if kind in HUMAN:
            result["assignees"] = self._assignees(old)
            result["sla"] = self._sla(old)
        if kind == "approval":
            policy = d["policy"] or "any"
            result.update(policy=policy, quorum=(d["quorum"] or 0) if policy == "quorum" else 0)
        if kind == "timer" and ("delay_seconds" not in old or set(self.changed_data) & {"delay", "delay_unit"}):
            result["delay_seconds"] = wording.deadline_seconds(d["delay"] or 0, d["delay_unit"] or "days", None)[0]
        keys = {
            "service": ["handler"],
            "wait": ["signal", "event", "correlate"],
            "subflow": ["flow", "flow_version"],
            "parallel": ["join"],
            "inclusive": ["join"],
            "end": ["outcome"],
        }
        for k in keys.get(kind, []):
            result[k] = d[k] if d[k] is not None else 0
        return result

    def people_entry(self, stored):
        """What publication writes about who does the step; ``None`` leaves the choice in use as it is."""
        d = self.cleaned_data
        in_use = {name: list(getattr(stored, name, None) or ()) for name in ("groups", "people")}
        mode_in_use = getattr(stored, "mode", "queue")
        entry = {"groups": [], "people": [], "mode": "queue", "revision": getattr(stored, "revision", 0)}
        if d["kind"] in HUMAN and d["assignment"] == "chosen":
            entry.update(groups=list(d["groups"]), people=list(d["people"]))
            if d["kind"] == "approval":
                # "Todos" and the other counts need one task for each person, not one for the group.
                kept = (
                    "policy" not in self.changed_data
                    and self.old.get("kind") == "approval"
                    and any(self.chosen.values())
                )
                entry["mode"] = self.chosen_mode if kept else "queue" if d["policy"] in ("", "any") else "people"
        same = all(entry[name] == in_use[name] for name in in_use)
        if same and (entry["mode"] == mode_in_use or not any(in_use.values())):
            return None
        return entry


def declared_fields(raw):
    """``(name, label, type)`` of every field of the draft, once each."""
    forms_found = [raw.get("start_form")]
    forms_found += [s.get(name) for s in raw["steps"] for name in ("form", "outputs")]
    forms_found += [t.get("form") for t in raw["transitions"]]
    found = {}
    for form in forms_found:
        for item in (form or {}).get("fields", ()):
            found.setdefault(item["name"], (item["name"], item.get("label") or item["name"], item.get("type", "str")))
    return list(found.values())


class EdgeForm(forms.Form):
    """One path: from which step, in which case and where to."""

    sections = (
        (None, (("source", 6), ("target", 6), ("on", 6), ("result", 6), "default")),
        (None, (("label", 6), "danger")),
        (None, ("combine", ("field", 4), ("operator", 4), ("value", 4), ("condition_name", 6), "negate")),
        (ADVANCED, (("key", 6),), {"collapsed": True}),
    )
    source = forms.ChoiceField(label=_("Depois de"))
    target = forms.ChoiceField(label=_("Vai para"))
    on = forms.ChoiceField(label=_("Quando"), required=False)
    result = forms.CharField(label=_("Quando o resultado for"), required=False, max_length=64)
    default = forms.BooleanField(label=_("Usar quando nenhuma outra condição valer"), required=False)
    label = forms.CharField(
        label=_("Texto do botão"), required=False, max_length=200, help_text=_("O que a pessoa clica para seguir.")
    )
    danger = forms.BooleanField(label=_("Pedir confirmação antes"), required=False)
    combine = forms.ChoiceField(
        label=_("Condição"),
        required=False,
        choices=[
            ("keep", _("Manter como está")),
            ("clear", _("Sem condição")),
            ("replace", _("Só quando…")),
            ("all", _("A atual e também…")),
            ("any", _("A atual ou…")),
        ],
    )
    field = OpenChoiceField(label=_("Campo"), required=False)
    operator = forms.ChoiceField(
        label=_("Comparação"), required=False, choices=choices((*COMPARISONS, "truthy", "in", "call"))
    )
    value = forms.CharField(label=_("Valor"), required=False, help_text=_("Vários: separe por vírgulas."))
    condition_name = forms.ChoiceField(label=_("Regra do aplicativo"), required=False)
    negate = forms.BooleanField(label=_("Valer quando isso não acontecer"), required=False)
    key = forms.CharField(
        label=_("Nome interno"), required=False, max_length=64, help_text=_("Vazio: sai do texto do botão.")
    )

    def __init__(self, *args, raw, **kwargs):
        initial = dict(kwargs.pop("initial", None) or {})
        self.raw = raw
        initial["result"] = initial.get("on", "")
        initial["combine"] = "keep" if initial.get("condition") else "clear"
        super().__init__(*args, initial=initial, **kwargs)
        steps = raw["steps"]
        self.kinds = {s["key"]: s.get("kind", "") for s in steps}
        names = [(s["key"], wording.step_name(s) if s.get("kind") else s["key"]) for s in steps]
        self.fields["source"].choices = [item for item in names if self.kinds[item[0]] != "end"]
        self.fields["target"].choices = [item for item in names if self.kinds[item[0]] != "start"]
        self.fields["condition_name"].choices = registered(raw["owner_app"], "conditions")
        outcomes = [
            ("@outcome." + s["key"], gettext("Resultado de “%(step)s”") % {"step": wording.step_name(s)})
            for s in steps
            if s.get("kind") in ("approval", "service", "subflow")
        ]
        self.fields["field"].choices = [
            ("", "—"),
            *((name, label) for name, label, _kind in declared_fields({"transitions": [], **raw})),
            *outcomes,
        ]
        words = {
            "": _("Terminar"),
            "approved": _("For aprovada"),
            "rejected": _("For recusada"),
            "expired": _("Passar do prazo"),
            "received": _("A resposta chegar"),
            "timeout": _("A espera acabar"),
        }
        if initial.get("on") and initial["on"] not in words:
            words[initial["on"]] = initial["on"]
        self.fields["on"].choices = list(words.items())
        if not initial.get("condition"):
            self.fields["combine"].choices = [c for c in self.fields["combine"].choices if c[0] in ("clear", "replace")]
            if self.is_bound:  # A direct POST may still name every way; the server decides the same.
                self.fields["combine"].choices = type(self).base_fields["combine"].choices
        self._visibility()

    def _visibility(self):
        def of(*kinds):
            return [key for key, kind in self.kinds.items() if kind in kinds] or ["-"]

        show_when(self.fields["on"], "source", *of("approval", "wait", "task"))
        show_when(self.fields["result"], "source", *of("service", "subflow"))
        for name in ("label", "danger"):
            show_when(self.fields[name], "source", *of("task"))
        show_when(self.fields["default"], "source", *of("exclusive", "inclusive"))
        show_when(self.fields["combine"], "source", *of("exclusive", "inclusive", "task"))
        for name in ("field", "operator", "value", "condition_name", "negate"):
            show_when(self.fields[name], "combine", "replace", "all", "any")

    def _key(self, old):
        d = self.cleaned_data
        if d["key"] or self.kinds.get(d["source"]) != "task" or d["on"] or not d["label"]:
            return d["key"]
        taken = {
            t.get("key")
            for t in self.raw["transitions"]
            if t.get("source") == d["source"] and t.get("key") != old.get("key")
        }
        return old.get("key") or free_key(slug(d["label"], fallback="acao"), taken)

    def apply(self, old):
        d = self.cleaned_data
        if self.kinds.get(d["source"]) in ("service", "subflow"):
            d["on"] = d["result"] or d["on"]
        result = {**old, **{k: d[k] for k in ("source", "target", "label", "on", "default", "danger")}}
        result["key"] = self._key(old)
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
    """One field of a form of the flow."""

    sections = (
        (None, (("label", 6), ("type", 6), "choices")),
        (None, ("required", "summary", "sensitive", "personal")),
        (ADVANCED, (("name", 6), ("section", 6), ("width", 6)), {"collapsed": True}),
    )
    label = forms.CharField(label=_("Nome do campo"), required=False, max_length=200)
    type = forms.ChoiceField(label=_("Tipo de resposta"), choices=choices(FIELD_TYPES))
    choices = forms.CharField(
        label=_("Opções"), widget=forms.Textarea(attrs={"rows": 3}), required=False, help_text=_("Uma por linha.")
    )
    required = forms.BooleanField(label=_("Resposta obrigatória"), required=False)
    summary = forms.BooleanField(label=_("Mostrar na lista de tarefas"), required=False)
    sensitive = forms.BooleanField(label=_("Informação restrita a quem faz a etapa"), required=False)
    personal = forms.BooleanField(label=_("É um dado pessoal"), required=False)
    name = forms.RegexField(
        NAME, label=_("Nome interno"), max_length=64, required=False, help_text=_("Vazio: sai do nome do campo.")
    )
    section = forms.CharField(label=_("Seção"), required=False, max_length=100)
    width = forms.IntegerField(label=_("Largura (1 a 12)"), min_value=0, max_value=12, required=False)

    def __init__(self, *args, taken=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.taken = set(taken)
        show_when(self.fields["choices"], "type", "choice")

    def apply(self, old):
        d = {**old, **self.cleaned_data}
        d["name"] = (
            self.cleaned_data["name"] or old.get("name") or free_key(slug(d["label"], fallback="campo"), self.taken)
        )
        d["choices"] = d["choices"].splitlines()
        if d["choices"] != old.get("choices"):
            d.pop("choice_labels", None)
        d["width"] = d["width"] or 0
        return d
