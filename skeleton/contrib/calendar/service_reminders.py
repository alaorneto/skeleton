"""Reminders of an event (#344, #929)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from skeleton.service_api import service_method

from .service_support import (
    MAX_LIST,
    _identifier,
    _not_found,
    _readable_event,
    _writable_event,
)
from .service_types import (
    ReminderInfo,
    reminder_info,
)


class ReminderMethods:
    """Methods of ``CalendarService`` on reminders."""

    __slots__ = ()

    @service_method(read_only=True, since="0.1.0")
    def reminders(self, *, actor: Any, event_id: UUID) -> tuple[ReminderInfo, ...]:
        """Reminders of an event; empty for an event the actor only sees as "Ocupado".

        Autorização: leitura do evento.
        Erros: NotFound para evento inexistente, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        from .models import EventReminder
        from .policies import sees_details

        event = _readable_event(actor, event_id)
        if not sees_details(actor, event):
            return ()
        rows = EventReminder.objects.filter(event=event).order_by("minutes_before", "sysid")[:MAX_LIST]
        return tuple(reminder_info(row) for row in rows)

    @service_method(read_only=False, since="0.1.0")
    def add_reminder(self, *, actor: Any, event_id: UUID, minutes_before: int) -> ReminderInfo:
        """Add a reminder (0 to 40320 minutes); an existing one with the same lead is returned.

        Autorização: update no calendário do evento.
        Erros: NotFound; Forbidden; InvalidInput para antecedência fora da faixa.
        Efeitos: grava o lembrete.
        """
        from . import reminders

        event = _writable_event(actor, event_id)
        return reminder_info(reminders.add_reminder(actor=actor, event_id=event.pk, minutes_before=minutes_before))

    @service_method(read_only=False, since="0.1.0")
    def remove_reminder(self, *, actor: Any, reminder_id: UUID, expected_revision: int) -> None:
        """Remove a reminder, with CAS.

        Autorização: update no calendário do evento.
        Erros: NotFound para lembrete inexistente ou de evento ilegível (a mesma resposta); Forbidden;
        Conflict("stale_revision").
        Efeitos: exclui logicamente o lembrete.
        """
        from . import reminders
        from .models import EventReminder

        reminder = EventReminder.objects.filter(pk=_identifier(reminder_id, "reminder_id")).first()
        if reminder is None:
            raise _not_found()
        _writable_event(actor, reminder.event_id)
        reminders.remove_reminder(actor=actor, reminder_id=reminder.pk, expected_revision=expected_revision)
