"""A flow in plain words, for the configuration screens (#1487).

The definition speaks of kinds, keys, results and condition trees; the person who sets up an
approval thinks of steps, who does each one and what happens next. Everything here is reading:
no function changes a specification, and an unknown or half-written value never raises, because
the same screens show drafts that are still incomplete. Keys never appear in the texts; the
advanced options of each screen are where they are shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from django.utils.translation import gettext, gettext_lazy, ngettext

from .labels import LABELS
from .spec import OUTCOME_PREFIX, Expr, FlowSpec, Sla, Step, Transition

#: Kinds that a person reads as a step; the others only route the process.
WORK_KINDS = ("task", "approval", "service", "timer", "wait", "subflow")
#: What a step may end in, by kind: the paths an approval needs, and the ones a deadline adds.
NEEDED_RESULTS = {"approval": ("approved", "rejected"), "wait": ("received",)}
ADMIN_ROLE = "organization_admin"

RESULT_WORDS = {
    "approved": gettext_lazy("Quando for aprovada"),
    "rejected": gettext_lazy("Quando for recusada"),
    "expired": gettext_lazy("Quando passar do prazo"),
    "received": gettext_lazy("Quando a resposta chegar"),
    "timeout": gettext_lazy("Quando a espera acabar sem resposta"),
}
ALWAYS = {
    "start": gettext_lazy("Quando o pedido começar"),
    "task": gettext_lazy("Quando for concluída"),
    "service": gettext_lazy("Quando terminar"),
    "timer": gettext_lazy("Quando o tempo passar"),
    "parallel": gettext_lazy("Ao mesmo tempo"),
    "join": gettext_lazy("Quando todos os caminhos chegarem"),
}
COMPARISON_WORDS = {
    "eq": gettext_lazy("%(field)s for igual a %(value)s"),
    "ne": gettext_lazy("%(field)s for diferente de %(value)s"),
    "gt": gettext_lazy("%(field)s for maior que %(value)s"),
    "ge": gettext_lazy("%(field)s for %(value)s ou mais"),
    "lt": gettext_lazy("%(field)s for menor que %(value)s"),
    "le": gettext_lazy("%(field)s for %(value)s ou menos"),
    "in": gettext_lazy("%(field)s for um destes: %(value)s"),
}


def step_name(step: Any) -> str:
    """The name of a step (``Step`` or its JSON form), or its kind when it has none; never the key."""
    label, kind = (step.get("label"), step.get("kind")) if isinstance(step, Mapping) else (step.label, step.kind)
    return str(label or LABELS.get(str(kind), "") or gettext("Etapa sem nome"))


def _value(value: Any, field: Any = None) -> str:
    if isinstance(value, bool):
        return gettext("sim") if value else gettext("não")
    if value is None:
        return gettext("vazio")
    if isinstance(value, list | tuple):
        return ", ".join(_value(item, field) for item in value)
    if field is not None and field.choice_labels:
        return str(dict(zip(field.choices, field.choice_labels, strict=False)).get(str(value), value))
    return str(value)


def condition_words(expr: Expr | None, spec: FlowSpec) -> str:
    """The condition as the end of a sentence that starts with "Quando"."""
    if expr is None:
        return ""
    if expr.op in ("all", "any"):
        joiner = gettext(" e ") if expr.op == "all" else gettext(" ou ")
        return joiner.join(condition_words(item, spec) for item in expr.items)
    if expr.op == "not" and expr.items:
        return gettext("não valer: %(condition)s") % {"condition": condition_words(expr.items[0], spec)}
    if expr.op == "call":
        return gettext("a regra do aplicativo valer")
    if expr.field.startswith(OUTCOME_PREFIX):
        key = expr.field[len(OUTCOME_PREFIX) :]
        name = step_name(spec.step(key)) if spec.has_step(key) else gettext("etapa anterior")
        results = expr.value if isinstance(expr.value, list | tuple) else (expr.value,)
        words = {"approved": gettext("aprovada"), "rejected": gettext("recusada")}
        result = gettext(" ou ").join(words.get(str(item), str(item)) for item in results)
        text = gettext("“%(step)s” não for %(result)s") if expr.op == "ne" else gettext("“%(step)s” for %(result)s")
        return text % {"step": name, "result": result}
    field = spec.data_fields().get(expr.field)
    name = "“%s”" % ((field.label if field is not None else "") or expr.field)
    if expr.op == "truthy" and field is not None and field.type == "bool":
        return gettext("%(field)s estiver marcado") % {"field": name}
    if expr.op == "truthy":
        return gettext("%(field)s estiver preenchido") % {"field": name}
    template = COMPARISON_WORDS.get(expr.op)
    return str(template) % {"field": name, "value": _value(expr.value, field)} if template else name


def when_words(item: Transition, spec: FlowSpec) -> str:
    """When a path is taken: "Quando for aprovada", "Quando a pessoa escolher “Enviar”"…"""
    kind = spec.step(item.source).kind if spec.has_step(item.source) else ""
    if item.default:
        return gettext("Em qualquer outro caso")
    if item.on:
        known = RESULT_WORDS.get(item.on)
        return str(known) if known else gettext("Quando o resultado for “%(result)s”") % {"result": item.on}
    if kind == "task" and (item.label or item.key):
        chosen = gettext("Quando a pessoa escolher “%(action)s”") % {"action": item.label or gettext("Concluir")}
        condition = condition_words(item.condition, spec)
        return chosen + (gettext(", se %(condition)s") % {"condition": condition} if condition else "")
    if item.condition is not None:
        return gettext("Quando %(condition)s") % {"condition": condition_words(item.condition, spec)}
    return str(ALWAYS.get(kind, gettext_lazy("Sempre")))


def _depths(spec: FlowSpec) -> dict[str, int]:
    """How many steps after the start each one is, by the shortest path."""
    depths: dict[str, int] = {}
    pending = [(item.key, 0) for item in spec.steps if item.kind == "start"]
    while pending:
        key, depth = pending.pop(0)
        if key in depths:
            continue
        depths[key] = depth
        pending.extend((item.target, depth + 1) for item in spec.outgoing(key))
    return depths


@dataclass(frozen=True)
class Path:
    """One path out of a step; ``index`` is its place in the specification (``None``: still missing)."""

    index: int | None
    source: str
    on: str
    when: str
    target: str
    target_name: str
    back: bool
    ends: bool

    @property
    def sentence(self) -> str:
        if self.index is None:
            return gettext("%(when)s: falta escolher") % {"when": self.when}
        if self.ends:
            text = gettext("%(when)s, termina em “%(target)s”")
        elif self.back:
            text = gettext("%(when)s, volta para “%(target)s”")
        else:
            text = gettext("%(when)s, vai para “%(target)s”")
        return text % {"when": self.when, "target": self.target_name}


def paths(spec: FlowSpec) -> dict[str, list[Path]]:
    """The paths out of every step, in the order declared, with the ones an approval still lacks."""
    depths = _depths(spec)
    found: dict[str, list[Path]] = {item.key: [] for item in spec.steps}
    for index, item in enumerate(spec.transitions):
        if item.source not in found or not spec.has_step(item.target):
            continue
        target = spec.step(item.target)
        back = item.target in depths and depths[item.target] <= depths.get(item.source, -1)
        found[item.source].append(
            Path(
                index, item.source, item.on, when_words(item, spec), item.target,
                step_name(target), back and target.kind != "end", target.kind == "end",
            )
        )  # fmt: skip
    for step in spec.steps:
        have = {path.on for path in found[step.key]}
        needed = NEEDED_RESULTS.get(step.kind, ())
        if step.kind in ("start", "task", "timer", "join", "service") and not found[step.key]:
            needed = ("",)
        for result in needed:
            if result not in have:
                when = str(RESULT_WORDS[result] if result else ALWAYS[step.kind])
                found[step.key].append(Path(None, step.key, result, when, "", "", False, False))
    return found


def step_count_words(spec: FlowSpec) -> str:
    """ "3 etapas, com aprovação": what a list of flows says about each one."""
    count = sum(1 for item in spec.steps if item.kind in WORK_KINDS)
    text = ngettext("%(count)s etapa", "%(count)s etapas", count) % {"count": count}
    if any(item.kind == "approval" for item in spec.steps):
        text += gettext(", com aprovação")
    return text


# Who does each step.
def people_words(count: int) -> str:
    return ngettext("%(count)s pessoa", "%(count)s pessoas", count) % {"count": count}


def who_words(step: Step, spec: FlowSpec, directory: Any = None) -> str:
    """Who a step goes to by its definition, with the group or role by its name."""
    names = []
    for item in step.assignees:
        if item.kind == "starter":
            names.append(gettext("Quem pediu"))
        elif item.kind == "subject_owner":
            names.append(gettext("Quem cuida do registro"))
        elif item.kind == "field":
            field = spec.data_fields().get(item.value)
            label = (field.label if field is not None else "") or gettext("campo do formulário")
            names.append(gettext("Pessoa escolhida em “%(field)s”") % {"field": label})
        elif item.kind == "rule":
            names.append(gettext("Regra do aplicativo"))
        else:
            target = directory.targets.get((item.kind, item.value)) if directory is not None else None
            if target is not None:
                names.append(f"{target.name} ({people_words(len(directory.members[str(target.pk)]))})")
            elif directory is not None:
                names.append(gettext("Ninguém: o grupo ou papel não existe aqui"))
            elif item.kind == "role" and item.value == ADMIN_ROLE:
                names.append(gettext("Administradores da organização"))
            else:
                names.append(gettext("Grupo ou papel de cada organização"))
    return ", ".join(names)


def decision_words(step: Step) -> str:
    """The second line of a step: how an approval is decided, or what kind of step it is."""
    if step.kind != "approval":
        return str(LABELS.get(step.kind, ""))
    if step.policy == "quorum":
        return gettext("Aprovação: %(count)s precisam aprovar") % {"count": step.quorum}
    return {
        "any": gettext("Aprovação: uma decisão basta"),
        "all": gettext("Aprovação: todos decidem"),
        "sequential": gettext("Aprovação: um de cada vez"),
    }.get(step.policy, str(LABELS["approval"]))


# Deadlines. A business day is the usual open time of a day in the organization's calendar.
UNITS = {
    "business_days": gettext_lazy("dias úteis"),
    "business_hours": gettext_lazy("horas úteis"),
    "days": gettext_lazy("dias corridos"),
    "hours": gettext_lazy("horas corridas"),
    "minutes": gettext_lazy("minutos"),
}


def business_day_seconds(calendar: Any) -> int:
    """The open time of a typical day: the average of the weekdays with opening hours."""
    totals = []
    for intervals in (calendar.hours if calendar is not None else {}).values():
        seconds = 0
        for opening, closing in intervals:
            end = 86400 if closing.hour == 23 and closing.minute == 59 else closing.hour * 3600 + closing.minute * 60
            seconds += end - (opening.hour * 3600 + opening.minute * 60)
        if seconds > 0:
            totals.append(seconds)
    return round(sum(totals) / len(totals)) if totals else 0


def deadline_seconds(amount: int, unit: str, calendar: Any) -> tuple[int, bool]:
    """``(due_seconds, business_hours)`` of an amount typed in one of ``UNITS``."""
    if unit == "business_days":
        return amount * business_day_seconds(calendar), True
    if unit == "business_hours":
        return amount * 3600, True
    return amount * {"days": 86400, "hours": 3600, "minutes": 60}[unit], False


def deadline_parts(sla: Sla | None, calendar: Any) -> tuple[int, str] | None:
    """The deadline as ``(amount, unit)`` in the largest unit that keeps it exact enough to read."""
    if sla is None:
        return None
    due = sla.due_seconds
    if sla.business_hours:
        day = business_day_seconds(calendar)
        if day and due % day == 0:
            return due // day, "business_days"
        if due % 3600 == 0:
            return due // 3600, "business_hours"
        return max(1, round(due / 60)), "minutes"
    for unit, seconds in (("days", 86400), ("hours", 3600)):
        if due % seconds == 0:
            return due // seconds, unit
    return max(1, round(due / 60)), "minutes"


def deadline_words(sla: Sla | None, calendar: Any) -> str:
    parts = deadline_parts(sla, calendar)
    if parts is None:
        return ""
    amount, unit = parts
    return {
        "business_days": ngettext("%(count)s dia útil", "%(count)s dias úteis", amount),
        "business_hours": ngettext("%(count)s hora útil", "%(count)s horas úteis", amount),
        "days": ngettext("%(count)s dia corrido", "%(count)s dias corridos", amount),
        "hours": ngettext("%(count)s hora corrida", "%(count)s horas corridas", amount),
        "minutes": ngettext("%(count)s minuto", "%(count)s minutos", amount),
    }[unit] % {"count": amount}


# What a draft still lacks. The validator speaks to who writes flows in code; these are the same
# problems said to who fills in the screens. An unknown problem keeps a plain generic sentence.
@dataclass(frozen=True)
class Missing:
    text: str
    step: str = ""
    part: str = "steps"


_STEP = re.compile(r"step (?P<key>[a-z0-9_]+)(?P<rest>.*)")
_TRANSITION = re.compile(r"transition '?(?P<ident>[^:']+)")
_STEP_PROBLEMS = (
    ("an approval needs the approved and the rejected", "transitions", gettext_lazy("Diga para onde “%(step)s” vai quando for aprovada e quando for recusada.")),
    ("a task needs at least one action", "transitions", gettext_lazy("Diga o que acontece depois de “%(step)s”.")),
    ("dead end", "transitions", gettext_lazy("“%(step)s” não leva a nenhum fim. Diga o que acontece depois dela.")),
    ("unreachable", "transitions", gettext_lazy("Nenhum caminho chega a “%(step)s”.")),
    ("the start has exactly one", "transitions", gettext_lazy("Diga qual é a primeira etapa depois do início.")),
    ("exactly one plain outgoing", "transitions", gettext_lazy("Diga para onde ir depois de “%(step)s”.")),
    ("a gateway needs at least two", "transitions", gettext_lazy("“%(step)s” precisa de dois caminhos ou mais.")),
    ("a parallel fork has at least two", "transitions", gettext_lazy("“%(step)s” precisa de dois caminhos ou mais.")),
    ("a join needs at least two", "transitions", gettext_lazy("“%(step)s” precisa receber dois caminhos ou mais.")),
    ("exactly one default", "transitions", gettext_lazy("Escolha o caminho de “%(step)s” para quando nenhuma condição valer.")),
    ("needs a condition", "transitions", gettext_lazy("Um caminho de “%(step)s” está sem condição.")),
    ("a wait has the received", "transitions", gettext_lazy("Diga o que acontece quando a resposta de “%(step)s” chegar.")),
    ("the expired transition exists", "transitions", gettext_lazy("Diga para onde “%(step)s” vai quando passar do prazo.")),
    ("needs assignees", "steps", gettext_lazy("Escolha quem faz “%(step)s”.")),
    ("a quorum approval needs", "steps", gettext_lazy("Diga quantos precisam aprovar em “%(step)s”.")),
    ("the SLA is due", "steps", gettext_lazy("O prazo de “%(step)s” vai de um minuto a um ano.")),
    ("a service needs a handler", "steps", gettext_lazy("Escolha o serviço do aplicativo que “%(step)s” usa.")),
    ("a wait needs a signal", "steps", gettext_lazy("Diga o que “%(step)s” espera, nas opções avançadas.")),
    ("a subflow", "steps", gettext_lazy("Escolha o fluxo que “%(step)s” inicia, nas opções avançadas.")),
    ("form", "forms", gettext_lazy("Confira os campos do formulário de “%(step)s”.")),
)  # fmt: skip


def _missing(problem: str, names: Mapping[str, str], sources: Mapping[str, str]) -> Missing:
    if problem.startswith("a flow needs at least one end"):
        return Missing(gettext("Crie a etapa em que o pedido termina."))
    if problem.startswith("step_assignments"):
        return Missing(gettext("Confira quem faz cada etapa."))
    if "is not enabled in this organization" in problem:
        return Missing(gettext("O aplicativo dono deste fluxo não está ligado na organização."))
    if problem.startswith("field "):
        return Missing(gettext("Um campo aparece em dois formulários com tipos diferentes."), part="forms")
    if problem.startswith("start form"):
        return Missing(gettext("Confira os campos do formulário do pedido."), part="forms")
    match = _STEP.match(problem)
    if match and match["key"] in names:
        key = match["key"]
        for text, part, words in _STEP_PROBLEMS:
            if text in match["rest"]:
                return Missing(str(words) % {"step": names[key]}, key, part)
        return Missing(gettext("Confira as opções avançadas de “%(step)s”.") % {"step": names[key]}, key)
    match = _TRANSITION.match(problem)
    if match:
        key = sources.get(match["ident"], "")
        if key in names:
            return Missing(gettext("Confira os caminhos de “%(step)s”.") % {"step": names[key]}, key, "transitions")
        return Missing(gettext("Um caminho aponta para uma etapa que não existe."), part="transitions")
    return Missing(gettext("Confira a edição em JSON: há algo que esta tela não mostra."), part="json")


def missing(problems: Iterable[str], specification: Any) -> tuple[Missing, ...]:
    """What a draft lacks before it can be published, one sentence per thing to do, without repeats."""
    names: dict[str, str] = {}
    sources: dict[str, str] = {}
    raw = specification if isinstance(specification, Mapping) else {}
    for step in raw.get("steps") or ():
        if isinstance(step, Mapping) and isinstance(step.get("key"), str):
            names[step["key"]] = step_name(step)
    for item in raw.get("transitions") or ():
        if isinstance(item, Mapping):
            source, target, on = item.get("source"), item.get("target"), item.get("on")
            ident = item.get("key") or f"{source}>{target}" + (f":{on}" if on else "")
            sources[str(ident)] = str(source)
    found: dict[str, Missing] = {}
    for problem in problems:
        item = _missing(problem, names, sources)
        found.setdefault(item.text, item)
    return tuple(found.values())
