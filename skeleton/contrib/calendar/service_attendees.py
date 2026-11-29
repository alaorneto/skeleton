"""Attendees of an event (#344, #929)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils.translation import gettext

from skeleton.service_api import service_method

from .service_support import (
    MAX_INVITES,
    MAX_LIST,
    _identifier,
    _not_found,
    _readable_event,
    _writable_event,
)
from .service_types import (
    AttendeeInfo,
    attendee_info,
)


class AttendeeMethods:
    """Methods of ``CalendarService`` on attendees."""

    __slots__ = ()

    @service_method(read_only=True, since="0.1.0")
    def attendees(self, *, actor: Any, event_id: UUID) -> tuple[AttendeeInfo, ...]:
        """Invitations of an event (at most 500); empty for an event the actor only sees as "Ocupado".

        Autorização: leitura do evento.
        Erros: NotFound para evento inexistente, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        from .models import EventAttendee
        from .policies import sees_details

        event = _readable_event(actor, event_id)
        if not sees_details(actor, event):
            return ()
        rows = (
            EventAttendee.objects.filter(event_id=event.series_id or event.pk)
            .select_related("membership")
            .order_by("created_at", "sysid")[:MAX_LIST]
        )
        return tuple(attendee_info(row) for row in rows)

    @service_method(read_only=False, since="0.1.0")
    def invite(
        self, *, actor: Any, event_id: UUID, user_ids: tuple[UUID, ...], optional: bool = False
    ) -> tuple[AttendeeInfo, ...]:
        """Invite active people of the organization; existing invitations are kept (only the new ones return).

        Autorização: update no calendário do evento.
        Erros: NotFound; Forbidden; InvalidInput para mais de 100 pessoas, pessoa de outra organização,
        inativa ou conta de serviço.
        Efeitos: grava os convites e notifica os convidados novos.
        """
        from skeleton.service_api import InvalidInput, as_uuid

        from . import attendees

        event = _writable_event(actor, event_id)
        if not isinstance(user_ids, tuple) or not 1 <= len(user_ids) <= MAX_INVITES:
            raise InvalidInput({"user_ids": [gettext("Informe de 1 a %(value1)s pessoas.") % {"value1": MAX_INVITES}]})
        identifiers = tuple(as_uuid(value, field="user_ids") for value in user_ids)
        created = attendees.invite(actor=actor, event_id=event.pk, user_ids=identifiers, optional=bool(optional))
        return tuple(attendee_info(row) for row in created)

    @service_method(read_only=False, since="0.1.0")
    def remove_attendee(self, *, actor: Any, attendee_id: UUID, expected_revision: int) -> None:
        """Remove an invitation, with CAS; the person stops reading the event.

        Autorização: update no calendário do evento.
        Erros: NotFound para convite inexistente ou de evento ilegível (a mesma resposta); Forbidden
        se o evento for só legível; Conflict("stale_revision").
        Efeitos: exclui logicamente o convite.
        """
        from . import attendees
        from .models import EventAttendee

        attendee = EventAttendee.objects.filter(pk=_identifier(attendee_id, "attendee_id")).first()
        if attendee is None:
            raise _not_found()
        _writable_event(actor, attendee.event_id)
        attendees.remove(actor=actor, attendee_id=attendee.pk, expected_revision=expected_revision)

    @service_method(read_only=False, since="0.1.0")
    def respond(self, *, actor: Any, event_id: UUID, response: str, expected_revision: int) -> AttendeeInfo:
        """RSVP of the actor's own invitation, with CAS.

        Autorização: leitura do evento; só o convite do próprio ator.
        Erros: NotFound para evento ilegível ou sem convite do ator (igual a inexistente);
        Conflict("stale_revision") com a revisão do convite; InvalidInput para resposta inválida.
        Efeitos: grava a resposta.
        """
        from . import attendees
        from .models import EventAttendee

        event = _readable_event(actor, event_id)
        target = event.series_id or event.pk
        own = EventAttendee.objects.filter(event_id=target, membership__user_id=actor.pk, membership__is_active=True)
        if not own.exists():
            raise _not_found()
        attendee = attendees.respond(
            actor=actor, event_id=target, response=response, expected_revision=expected_revision
        )
        return attendee_info(EventAttendee.objects.select_related("membership").get(pk=attendee.pk))
