"""Events and occurrences (#344, #929)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from skeleton.service_api import service_method
from skeleton.tenancy.context import current_context

from .service_support import (
    _aware,
    _idempotent_uid,
    _readable_calendar,
    _readable_event,
    _window,
    _writable_event,
    occurrences_in,
)
from .service_types import (
    EventInfo,
    EventOccurrence,
    event_info,
)


class EventMethods:
    """Methods of ``CalendarService`` on events and their occurrences."""

    __slots__ = ()

    @service_method(read_only=True, since="0.1.0")
    def upcoming(
        self, *, actor: Any, start: datetime, end: datetime, calendar_ids: tuple[UUID, ...] | None = None
    ) -> tuple[EventOccurrence, ...]:
        """Occurrences the actor sees in ``[start, end)`` (at most 400 days), masked.

        Autorização: leitura do calendário ou convite; eventos privados e calendários pessoais de
        outra pessoa sem delegação aparecem só como "Ocupado".
        Erros: InvalidInput para janela inválida ou acima de 400 dias; NotFound para calendário
        ilegível ou de outra organização em ``calendar_ids``.
        Efeitos: nenhum.
        """
        from .policies import readable_events

        start, end = _window(start, end)
        events = readable_events(actor)
        if calendar_ids is not None:
            events = events.filter(calendar_id__in=[_readable_calendar(actor, value).pk for value in calendar_ids])
        return tuple(occurrences_in(actor, events, start, end))

    @service_method(read_only=False, since="0.1.0")
    def create_event(
        self, *, actor: Any, calendar_id: UUID, data: dict[str, Any], idempotency_key: str | None = None
    ) -> EventInfo:
        """Create an event in a calendar the actor updates; the actor is the organizer.

        Autorização: update no calendário; no calendário pessoal de outra pessoa, só delegação.
        Erros: NotFound para calendário ilegível ou de outra organização; Forbidden se for só
        legível; InvalidInput para horários, fuso ou regra de recorrência inválidos.
        Efeitos: grava o evento na transação do chamador; uma ``idempotency_key`` repetida pelo
        mesmo ator devolve o evento existente.
        """
        from skeleton.service_api import Forbidden

        from . import services
        from .policies import can_write

        calendar = _readable_calendar(actor, calendar_id)
        if not can_write(actor, calendar):
            raise Forbidden()
        uid = None
        if idempotency_key is not None:
            uid = _idempotent_uid(actor, idempotency_key)
            existing = _idempotent_event(uid)
            if existing is not None:
                return event_info(actor, existing)
        try:
            with transaction.atomic(using=current_context().using):
                event = services.create_event(actor=actor, calendar_id=calendar.pk, data=dict(data), uid=uid)
        except (IntegrityError, ValidationError):
            # A concurrent call with the same key created it between the lookup and the insert (#344).
            existing = _idempotent_event(uid) if uid else None
            if existing is None:
                raise
            return event_info(actor, existing)
        return event_info(actor, event)

    @service_method(read_only=False, since="0.1.0")
    def update_event(self, *, actor: Any, event_id: UUID, data: dict[str, Any], expected_revision: int) -> EventInfo:
        """Change an event the actor writes, with CAS.

        Autorização: update no calendário do evento.
        Erros: NotFound para evento ilegível ou de outra organização; Forbidden se for só legível;
        Conflict com revisão desatualizada; InvalidInput.
        Efeitos: grava a alteração, incrementa ``sequence`` e notifica os participantes.
        """
        from skeleton.service_api import Forbidden

        from . import services
        from .policies import can_write

        event = _readable_event(actor, event_id)
        if not can_write(actor, event.calendar):
            raise Forbidden()
        changed = services.update_event(
            actor=actor, event_id=event.pk, data=dict(data), expected_revision=expected_revision
        )
        return event_info(actor, changed)

    @service_method(read_only=False, since="0.1.0")
    def cancel_event(self, *, actor: Any, event_id: UUID, expected_revision: int) -> EventInfo:
        """Mark an event cancelled, with CAS.

        Autorização: update no calendário do evento.
        Erros: NotFound, Forbidden e Conflict como em update_event.
        Efeitos: grava o estado cancelado e notifica os participantes.
        """
        from skeleton.service_api import Forbidden

        from . import services
        from .policies import can_write

        event = _readable_event(actor, event_id)
        if not can_write(actor, event.calendar):
            raise Forbidden()
        cancelled = services.cancel_event(actor=actor, event_id=event.pk, expected_revision=expected_revision)
        return event_info(actor, cancelled)

    # ----------------------------------------------------------- events and occurrences (#344)

    @service_method(read_only=True, since="0.1.0")
    def event(self, *, actor: Any, event_id: UUID) -> EventInfo:
        """One event as the actor may see it (a busy block for what it only sees as "Ocupado").

        Autorização: leitura do calendário ou convite.
        Erros: NotFound para evento inexistente, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        return event_info(actor, _readable_event(actor, event_id))

    @service_method(read_only=False, since="0.1.0")
    def delete_event(self, *, actor: Any, event_id: UUID, expected_revision: int) -> None:
        """Soft delete an event with its reminders, attendees and overrides, with CAS.

        Autorização: update no calendário do evento.
        Erros: NotFound; Forbidden se for só legível; Conflict("stale_revision").
        Efeitos: exclui logicamente as linhas e notifica o cancelamento aos participantes.
        """
        from . import services

        event = _writable_event(actor, event_id)
        services.delete_event(actor=actor, event_id=event.pk, expected_revision=expected_revision)

    @service_method(read_only=False, since="0.1.0")
    def edit_occurrence(
        self,
        *,
        actor: Any,
        event_id: UUID,
        recurrence_id: datetime,
        mode: str,
        data: dict[str, Any],
        expected_revision: int,
    ) -> EventInfo:
        """Change one occurrence (``this``), this and the following ones or the whole series (``all``).

        Autorização: update no calendário do evento.
        Erros: NotFound; Forbidden; Conflict("stale_revision") com a revisão da série desatualizada;
        InvalidInput para modo, instante sem fuso ou ocorrência que a série não tem.
        Efeitos: grava a substituição, a divisão ou o mestre.
        """
        from . import services

        event = _writable_event(actor, event_id)
        changed = services.edit_occurrence(
            actor=actor,
            event_id=event.pk,
            recurrence_id=_aware(recurrence_id),
            mode=mode,
            data=dict(data),
            expected_revision=expected_revision,
        )
        return event_info(actor, changed)

    @service_method(read_only=False, since="0.1.0")
    def cancel_occurrence(
        self, *, actor: Any, event_id: UUID, recurrence_id: datetime, expected_revision: int
    ) -> EventInfo:
        """Remove one occurrence of a series (EXDATE), with CAS.

        Autorização: update no calendário do evento.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); InvalidInput.
        Efeitos: acrescenta o EXDATE ao mestre.
        """
        from . import services

        event = _writable_event(actor, event_id)
        master = services.cancel_occurrence(
            actor=actor, event_id=event.pk, recurrence_id=_aware(recurrence_id), expected_revision=expected_revision
        )
        return event_info(actor, master)


def _idempotent_event(uid: str) -> Any:
    from .models import Event

    return Event.objects.filter(uid=uid, series__isnull=True).select_related("calendar").first()
