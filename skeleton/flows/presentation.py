"""What a person reads about a task or a process, in words, for the lists, the home and the pages (#1484).

Reading only: nothing here authorizes, decides or changes anything. Callers pass rows they already
read through the policies or ``FlowService``; the values come from ``FlowInstance.data``, which never
carries a sensitive field, and a field the flow declares sensitive is left out again here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils import formats, timezone
from django.utils.translation import gettext, gettext_lazy

MAX_VALUE = 180
#: Types whose value says nothing without the name of the field ("Valor: 1.200,00").
LABELED = ("int", "decimal", "bool", "date", "datetime")

HISTORY = {
    "instance_started": gettext_lazy("Processo iniciado"),
    "instance_completed": gettext_lazy("Processo concluído"),
    "instance_cancelled": gettext_lazy("Processo cancelado"),
    "instance_suspended": gettext_lazy("Processo suspenso"),
    "instance_resumed": gettext_lazy("Processo retomado"),
    "instance_failed": gettext_lazy("O processo parou com falha"),
    "instance_retried": gettext_lazy("Nova tentativa depois da falha"),
    "instance_migrated": gettext_lazy("Processo passou para outra versão do fluxo"),
    "step_entered": gettext_lazy("Etapa iniciada"),
    "step_completed": gettext_lazy("Etapa concluída"),
    "task_created": gettext_lazy("Tarefa criada"),
    "task_claimed": gettext_lazy("Tarefa assumida"),
    "task_released": gettext_lazy("Tarefa devolvida à fila"),
    "task_reassigned": gettext_lazy("Tarefa passada a outra pessoa"),
    "task_completed": gettext_lazy("Tarefa concluída"),
    "task_decided": gettext_lazy("Decisão registrada"),
    "task_cancelled": gettext_lazy("Tarefa cancelada"),
    "task_overdue": gettext_lazy("Tarefa passou do prazo"),
    "task_reminded": gettext_lazy("Lembrete enviado"),
    "gateway": gettext_lazy("Caminho escolhido"),
    "join": gettext_lazy("Caminhos reunidos"),
    "signal_received": gettext_lazy("Resposta recebida"),
    "event_received": gettext_lazy("Resposta do aplicativo recebida"),
    "service_retry": gettext_lazy("Nova tentativa da etapa automática"),
    "absence_delegated": gettext_lazy("Tarefa foi para quem cobre a ausência"),
    "absence_substitute_refused": gettext_lazy("Quem cobre a ausência não pôde receber a tarefa"),
    "sla_elapsed_fallback": gettext_lazy("Prazo contado em horas corridas"),
    "subflow_started": gettext_lazy("Outro processo iniciado"),
}
RESULTS = {"approved": gettext_lazy("Aprovado"), "rejected": gettext_lazy("Recusado")}


def history_title(kind: str, step_label: str = "") -> str:
    """The title of a history entry in words; a kind added later reads as a generic one, never as a code."""
    title = str(HISTORY.get(kind) or gettext("Mudança no processo"))
    return f"{title}: {step_label}" if step_label else title


def _decimal(value: Any) -> str:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    return str(formats.number_format(number, use_l10n=True, force_grouping=True))


def value_text(field: Any, value: Any, people: Mapping[str, str] | None = None) -> str:
    """The stored value as the person reads it: "1.200,00", "Sim", "18/12/2026", the label of a choice."""
    if value is None or value == "":
        return ""
    kind = getattr(field, "type", "")
    if isinstance(value, bool):
        return gettext("Sim") if value else gettext("Não")
    if kind == "choice" and field.choice_labels:
        return str(dict(zip(field.choices, field.choice_labels, strict=False)).get(value, value))
    if kind == "decimal":
        return _decimal(value)
    if kind == "user":
        return (people or {}).get(str(value)) or gettext("Pessoa indisponível")
    if kind in ("date", "datetime"):
        try:
            moment = date.fromisoformat(value) if kind == "date" else datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return str(value)
        if isinstance(moment, datetime) and timezone.is_aware(moment):
            moment = timezone.localtime(moment)
        return str(formats.date_format(moment, "DATE_FORMAT" if kind == "date" else "DATETIME_FORMAT"))
    return str(value)


def summary_fields(spec: Any, data: Mapping[str, Any]) -> list[Any]:
    """The fields that tell one process from another: the ones marked ``summary``, else the first two."""
    filled = [item for item in spec.data_fields().values() if not item.sensitive and data.get(item.name) not in (None, "")]  # fmt: skip
    return [item for item in filled if item.summary] or filled[:2]


def summary(spec: Any, data: Mapping[str, Any], people: Mapping[str, str] | None = None) -> list[str]:
    """What the lists say about a process: texts alone, and numbers, dates and yes/no with their name."""
    found = []
    for item in summary_fields(spec, data):
        text = value_text(item, data[item.name], people)[:MAX_VALUE]
        found.append(f"{item.label or item.name}: {text}" if item.type in LABELED else text)
    return found


def summary_people(spec: Any, data: Mapping[str, Any]) -> list[str]:
    """The people the summary names, for the one lookup of the page."""
    return [str(data[item.name]) for item in summary_fields(spec, data) if item.type == "user"]


def day_words(moment: datetime, *, now: datetime | None = None) -> str:
    """ "hoje", "ontem, 20/12", "amanhã, 22/12", "sexta, 18/12" or "02/12/2026", in the active time zone."""
    today = timezone.localdate(now) if now else timezone.localdate()
    day = timezone.localdate(moment) if timezone.is_aware(moment) else moment.date()
    distance = (day - today).days
    short = formats.date_format(day, "d/m")
    if distance == 0:
        return gettext("hoje")
    if distance == -1:
        return gettext("ontem, %(day)s") % {"day": short}
    if distance == 1:
        return gettext("amanhã, %(day)s") % {"day": short}
    if abs(distance) < 7:
        return f"{formats.date_format(day, 'l').split('-')[0].lower()}, {short}"
    return short if day.year == today.year else str(formats.date_format(day, "d/m/Y"))


def due_code(due_at: datetime | None, *, now: datetime | None = None) -> str:
    """``overdue``, ``due_today``, ``due_tomorrow`` or "" (no deadline, or a later one)."""
    if due_at is None:
        return ""
    now = now or timezone.now()
    if due_at < now:
        return "overdue"
    days = (timezone.localdate(due_at) - timezone.localdate(now)).days
    return {0: "due_today", 1: "due_tomorrow"}.get(days, "")


def due_words(due_at: datetime | None, *, now: datetime | None = None) -> str:
    """ "prazo: amanhã, 22/12, às 18:00", "sem prazo" or "atrasada desde sexta, 18/12"."""
    if due_at is None:
        return gettext("sem prazo")
    now = now or timezone.now()
    if due_at < now:
        return gettext("atrasada desde %(day)s") % {"day": day_words(due_at, now=now)}
    return gettext("prazo: %(day)s, às %(time)s") % {
        "day": day_words(due_at, now=now),
        "time": formats.time_format(timezone.localtime(due_at), "H:i"),
    }


def task_state(task: Any, *, user_id: Any = None, now: datetime | None = None) -> str:
    """The one state a task shows, for ``status_badge:"tasks"``: late and near deadlines come first."""
    if task.status != "open":
        return str(task.status)
    if code := due_code(task.due_at, now=now):
        return code
    if task.assignee_id is None:
        return "queued"
    return "mine" if user_id is not None and task.assignee_id == user_id else "assigned"


def required_words(step: Any) -> str:
    """What the task asks for: the description the flow declares, else the names of what is filled in."""
    if step.description:
        return str(step.description)
    names = [item.label for item in (step.form.fields if step.form else ()) if item.label]
    if not names:
        return ""
    return gettext("Preencher: %(fields)s.") % {"fields": ", ".join(names)}


def soon(moment: datetime | None, *, days: int, now: datetime | None = None) -> bool:
    """Whether ``moment`` is within the last ``days`` days."""
    return moment is not None and moment >= (now or timezone.now()) - timedelta(days=days)


def joined(parts: Iterable[Any]) -> str:
    """The non-empty parts of a detail line, separated the same way on every screen."""
    return " · ".join(str(part) for part in parts if part)
