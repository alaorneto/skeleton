"""Limits and internal helpers of the calendar service API (#929): lookups, windows and expansion."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext

from skeleton.tenancy.context import current_context

from .models import Calendar
from .service_types import (
    EventInfo,
    EventOccurrence,
    event_info,
)

APP_LABEL = "skeleton_calendar"
MAX_OCCURRENCES_PER_CALL = 5000  # Above it the call is InvalidInput, never cut in silence (#291).
MAX_WINDOW_DAYS = 400


MAX_LIST = 500
MAX_INVITES = 100


def _not_found() -> Any:
    from skeleton.service_api import NotFound

    return NotFound()


def _identifier(value: Any, field: str) -> UUID:
    from skeleton.service_api import as_uuid

    return as_uuid(value, field=field)


def _aware(value: Any) -> datetime:
    from skeleton.service_api import InvalidInput

    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InvalidInput({"recurrence_id": [gettext("Use data e hora com fuso.")]})
    return value


def _writable_event(actor: Any, event_id: Any) -> Any:
    """The event the actor reads (NotFound otherwise) and writes (Forbidden otherwise)."""
    from skeleton.service_api import Forbidden

    from .policies import can_write

    event = _readable_event(actor, event_id)
    if not can_write(actor, event.calendar):
        raise Forbidden()
    return event


def _readable_calendar(actor: Any, calendar_id: Any) -> Calendar:
    from skeleton.service_api import NotFound, as_uuid

    from .policies import readable_calendars

    identifier = as_uuid(calendar_id, field="calendar_id")
    calendar = readable_calendars(actor).filter(pk=identifier).first()
    if calendar is None:
        raise NotFound()
    return calendar


def _readable_event(actor: Any, event_id: Any) -> Any:
    from skeleton.service_api import NotFound, as_uuid

    from .policies import readable_events

    event = readable_events(actor).select_related("calendar").filter(pk=as_uuid(event_id, field="event_id")).first()
    if event is None:
        raise NotFound()
    return event


def _window(start: Any, end: Any) -> tuple[datetime, datetime]:
    from skeleton.service_api import InvalidInput, as_utc

    if not isinstance(start, datetime) or not isinstance(end, datetime) or start.tzinfo is None or end.tzinfo is None:
        raise InvalidInput({"start": [gettext("Use datas e horas com fuso.")]})
    start, end = as_utc(start), as_utc(end)
    if end <= start:
        raise InvalidInput({"end": [gettext("O fim precisa ser depois do início.")]})
    if end - start > timedelta(days=MAX_WINDOW_DAYS):
        raise InvalidInput(
            {"end": [gettext("Use uma janela de até %(days)s dias.") % {"days": MAX_WINDOW_DAYS}]}
        )  # Checked before any query, even without events (#291).
    return start, end


def _expanded(events: Any, start: datetime, end: datetime) -> list[Any]:
    """(master, occurrence) pairs overlapping the window, with a bounded number of queries (#291).

    A single event that starts after the window is never loaded; the overrides of every master
    come in one query; more than ``MAX_OCCURRENCES_PER_CALL`` occurrences is ``InvalidInput``.
    """
    from django.db.models import Q

    from skeleton.service_api import InvalidInput

    from .models import Event
    from .recurrence import expand

    single = Q(rrule="") & (Q(starts_at__lt=end) | Q(start_date__lte=end.date()))
    masters = list(
        events.filter(series__isnull=True)
        .filter(Q(recurrence_end__gte=start) | Q(recurrence_end__isnull=True))
        .filter(single | ~Q(rrule=""))
        .select_related("calendar")
    )
    overrides: dict[Any, list[Any]] = {}
    recurring = [master.pk for master in masters if master.rrule]
    if recurring:
        for row in Event.objects.filter(series_id__in=recurring).select_related("calendar"):
            overrides.setdefault(row.series_id, []).append(row)
    pairs: list[Any] = []
    for master in masters:
        expansion = expand(master, start, end, overrides=overrides.get(master.pk, ()))
        if expansion.truncated or len(pairs) + len(expansion.occurrences) > MAX_OCCURRENCES_PER_CALL:
            raise InvalidInput({"window": [gettext("Há ocorrências demais neste período; reduza a janela.")]})
        pairs.extend((master, occurrence) for occurrence in expansion.occurrences)
    return pairs


def occurrences_in(actor: Any, events: Any, start: datetime, end: datetime) -> list[EventOccurrence]:
    """Masked occurrences of ``events`` overlapping the window (masters expanded, overrides applied)."""
    from .policies import actor_view, sees_details

    pairs = _expanded(events, start, end)
    view = actor_view(
        actor,
        calendar_ids={occurrence.event.calendar_id for _, occurrence in pairs},
        event_ids={master.pk for master, _ in pairs},
    )
    rows = []
    for event, occurrence in pairs:
        target = occurrence.event
        details = sees_details(actor, target, view)
        rows.append(
            EventOccurrence(
                event_id=event.pk,
                calendar_id=event.calendar_id,
                recurrence_id=occurrence.recurrence_id,
                title=target.title if details else gettext("Ocupado"),
                busy_only=not details,
                all_day=target.all_day,
                starts_at=occurrence.starts_at,
                ends_at=occurrence.ends_at,
                status=target.status,
                start_date=occurrence.starts_at.date() if target.all_day else None,
                end_date=occurrence.ends_at.date() if target.all_day else None,
                source_app=event.source_app if details else "",
                source_path=event.source_path if details else "",
            )
        )
    rows.sort(key=lambda row: (row.starts_at, str(row.event_id)))
    return rows


def _idempotent_uid(actor: Any, key: str) -> str:
    import hashlib

    from skeleton.service_api import InvalidInput

    if not isinstance(key, str) or not 1 <= len(key) <= 200:
        raise InvalidInput({"idempotency_key": [gettext("Chave de 1 a 200 caracteres.")]})
    return hashlib.sha256(f"{actor.pk}:{key}".encode()).hexdigest() + "@idempotent"


def _require_source(source_app: Any, source_key: Any) -> None:
    """A registered, active app other than the calendar, and an opaque key (#537)."""
    import re

    from skeleton.service_api import InvalidInput

    _require_source_app(source_app)
    from .services import MANAGED_KEY

    if not isinstance(source_key, str) or not re.fullmatch(MANAGED_KEY, source_key):
        raise InvalidInput({"source_key": [gettext("Use de 1 a 200 letras, dígitos e : . _ -.")]})


def _require_source_app(source_app: Any) -> None:
    """A registered app other than the calendar, active in the organization (#537, #670)."""
    import re

    from skeleton.service_api import InvalidInput
    from skeleton.system.applications import application_state, require_application_enabled

    if (
        not isinstance(source_app, str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", source_app)
        or source_app == APP_LABEL
    ):
        raise InvalidInput({"source_app": [gettext("Informe o label de outra app.")]})
    try:
        application_state(source_app)
        require_application_enabled(source_app)
    except (KeyError, PermissionDenied):
        raise InvalidInput({"source_app": [gettext("A app de origem não está ativa nesta organização.")]}) from None


def _portal_app(source_app: str) -> str | None:
    """In the portal, the app whose ``allow_external`` method called (#741); ``None`` outside the portal.

    The app comes from the call chain of the service API, never from an argument, and must be the
    ``source_app`` it passes: an app writes only its own managed events.
    """
    from skeleton.service_api import Forbidden
    from skeleton.service_api.base import portal_caller_app

    if not current_context().external:
        return None
    app = portal_caller_app()
    if app is None:
        raise Forbidden(gettext("Operação indisponível no portal."), code="external_not_allowed")
    if app != source_app:
        raise Forbidden(gettext("A app só escreve os próprios eventos gerenciados."))
    return app


def _managed_by(calendar: Calendar, app: str) -> bool:
    """A live shared calendar the app manages (#670): the only one the portal writes in (#741)."""
    return calendar.kind == Calendar.Kind.SHARED and calendar.source_app == app and calendar.deleted_at is None


def _put_from_portal(
    app: str, source_key: str, calendar_id: Any, data: Any, attendee_user_ids: Any, source_path: str
) -> EventInfo:
    """``put_managed_event`` for the app's ``allow_external`` method in the portal (#741).

    The app authorized the person by its own link; the calendar is reached only because the app
    manages it, never by the person's access (an external context has none). The attendees are
    member data the portal does not resolve: they stay as they are.
    """
    from skeleton.service_api import Forbidden, InvalidInput, NotFound, as_uuid

    from . import services

    if attendee_user_ids != ():
        raise InvalidInput({"attendee_user_ids": [gettext("No portal, os participantes não mudam.")]})
    calendar = Calendar.objects.filter(pk=as_uuid(calendar_id, field="calendar_id")).first()
    if calendar is None or not _managed_by(calendar, app):
        raise NotFound()
    current = services.managed_event_row(app, source_key)
    if current is not None and not _managed_by(current.calendar, app):
        raise Forbidden()
    event = services.put_managed_event(
        actor=None,  # The organizer is the calendar's owner; the audit names the person of the context.
        calendar=calendar,
        source_app=app,
        source_key=source_key,
        source_path=source_path,
        data=dict(data) if isinstance(data, dict) else data,
        attendee_user_ids=(),
        sync_attendees=False,
    )
    return event_info(None, event)


def _managed_calendar(actor: Any, calendar_id: Any) -> Calendar:
    """The calendar a managed event goes to: writable by the actor, or any of the tenant for the system."""
    from skeleton.service_api import Forbidden, NotFound, as_uuid

    from .policies import can_write

    if actor is None:
        calendar = Calendar.objects.filter(pk=as_uuid(calendar_id, field="calendar_id")).first()
        if calendar is None:
            raise NotFound()
        return calendar
    calendar = _readable_calendar(actor, calendar_id)
    if not can_write(actor, calendar):
        raise Forbidden()
    return calendar


def _readable_ids(actor: Any, event: Any) -> bool:
    from .policies import readable_events

    return readable_events(actor).filter(pk=event.pk).exists()
