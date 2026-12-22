"""What the organization's and the platform's pages of a ticket share: the actions, the milestones and
the conversation rendered from Markdown (the core's dialect, escaped and rendered on the server)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy

from skeleton.common.markdown import render_html


@dataclass(frozen=True)
class ActionLabel:
    label: Any
    done: Any
    needs_text: bool
    primary: bool = False


ACTION_LABELS = {
    "reply": ActionLabel(gettext_lazy("Responder chamado"), gettext_lazy("Resposta enviada."), True, primary=True),
    "resolve": ActionLabel(gettext_lazy("Resolver chamado"), gettext_lazy("Chamado resolvido."), True),
    "confirm": ActionLabel(gettext_lazy("Confirmar a solução"), gettext_lazy("Chamado fechado."), False, primary=True),
    "reopen": ActionLabel(gettext_lazy("Reabrir chamado"), gettext_lazy("Chamado reaberto."), True),
    "cancel": ActionLabel(gettext_lazy("Cancelar chamado"), gettext_lazy("Chamado cancelado."), False),
}

# The situation as the person who opened the ticket reads it (#1491): whose turn it is.
PERSON_STATUS = {
    "open": "waiting_support",
    "in_progress": "waiting_support",
    "waiting_requester": "waiting_you",
}


def person_status(status: str, *, opened_by_person: bool) -> str:
    """The status code to show: for who opened the ticket, "Aguardando você" or "Aguardando suporte"."""
    return PERSON_STATUS.get(status, status) if opened_by_person else status


# The engine's history, as the requester and the agents read it: the milestones only. The actions
# themselves are the conversation's messages, and the engine's other entries (signals, gateways,
# completed steps) only repeat what the next step already says.
HISTORY_LABELS = {
    "instance_started": gettext_lazy("Chamado aberto"),
    "step_entered": gettext_lazy("Passou para esta etapa"),
    "instance_completed": gettext_lazy("Chamado encerrado"),
    "instance_cancelled": gettext_lazy("Chamado cancelado"),
}


def process_history(entries: Iterable[Any]) -> list[dict[str, Any]]:
    """The milestones of the ticket's process, labelled, oldest first."""
    return [
        {"occurred_at": entry.occurred_at, "step_label": entry.step_label, "label": HISTORY_LABELS[entry.kind]}
        for entry in entries
        if entry.kind in HISTORY_LABELS
    ]


def markdown(text: str) -> SafeString:
    """The only place the text of a ticket becomes HTML: the core's renderer escapes everything else."""
    return mark_safe(render_html(text))  # noqa: S308 - render_html escapes the text and allows no raw HTML


def action_buttons(actions: Iterable[str], url: Callable[[str], str]) -> list[dict[str, Any]]:
    return [
        {
            "id": name,
            "label": ACTION_LABELS[name].label,
            "url": url(name),
            "needs_text": ACTION_LABELS[name].needs_text,
            "primary": ACTION_LABELS[name].primary,
        }
        for name in actions
    ]


def conversation(ticket: Any, messages: Iterable[Any]) -> list[dict[str, Any]]:
    """The opening text and every message, oldest first, each with its HTML."""
    from .models import TicketMessage

    kinds = dict(TicketMessage.Kind.choices)
    sides = dict(TicketMessage.Side.choices)
    entries = [
        {
            "side": "requester",
            "side_label": sides["requester"],
            "kind": "opening",
            "kind_label": gettext_lazy("Abertura"),
            "author_id": ticket.opened_by,
            "at": ticket.opened_at,
            "html": markdown(ticket.body),
        }
    ]
    entries.extend(
        {
            "side": item.side,
            "side_label": sides.get(item.side, item.side),
            "kind": item.kind,
            "kind_label": kinds.get(item.kind, item.kind),
            "author_id": item.author_id,
            "at": item.created_at,
            "html": markdown(item.body),
        }
        for item in messages
    )
    return entries
