"""DTOs of the calendar service API and the converters from rows (#929).

Imported by other apps only through ``skeleton.contrib.calendar.service_api``, which re-exports them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from .models import Calendar


@dataclass(frozen=True, slots=True)
class CalendarInfo:
    sysid: UUID
    name: str
    kind: str
    is_default: bool
    color: str
    timezone: str
    owner_id: UUID
    revision: int
    writable: bool = False  # Whether create_event would accept this calendar for the actor (#344).
    # Managed calendars (#670): the app that owns it and its page there, empty otherwise.
    source_app: str = ""
    source_path: str = ""


@dataclass(frozen=True, slots=True)
class CalendarLinks:
    """Paths of the pages of a calendar, relative to the organization (#670).

    Prefix them with the organization address (``/o/<org>/`` or the organization host) to link.
    """

    calendar_path: str
    subscription_path: str


def calendar_info(calendar: Calendar, *, writable: bool = False) -> CalendarInfo:
    return CalendarInfo(
        sysid=calendar.pk,
        name=calendar.name,
        kind=calendar.kind,
        is_default=calendar.is_default,
        color=calendar.color,
        timezone=calendar.timezone,
        owner_id=calendar.owner_id,
        revision=calendar.revision,
        writable=writable,
        source_app=calendar.source_app,
        source_path=calendar.source_path,
    )


@dataclass(frozen=True, slots=True)
class EventInfo:
    """An event as the actor may see it: a busy block hides title, description and location."""

    sysid: UUID
    calendar_id: UUID
    title: str
    description: str
    location: str
    busy_only: bool
    all_day: bool
    starts_at: datetime | None
    ends_at: datetime | None
    start_date: date | None
    end_date: date | None
    tzid: str
    status: str
    organizer_id: UUID
    revision: int
    # Managed events (#537): the owning app and the path of its record, empty for a busy block.
    source_app: str = ""
    source_path: str = ""


def event_info(actor: Any, event: Any) -> EventInfo:
    from .policies import BUSY_TITLE, sees_details

    # ``actor=None`` is the owning app in a system context (#537): it wrote the content.
    details = actor is None or sees_details(actor, event)
    return EventInfo(
        sysid=event.pk,
        calendar_id=event.calendar_id,
        title=event.title if details else str(BUSY_TITLE),
        description=event.description if details else "",
        location=event.location if details else "",
        busy_only=not details,
        all_day=event.all_day,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        start_date=event.start_date,
        end_date=event.end_date,
        tzid=event.tzid,
        status=event.status,
        organizer_id=event.organizer_id,
        revision=event.revision,
        source_app=event.source_app if details else "",
        source_path=event.source_path if details else "",
    )


@dataclass(frozen=True, slots=True)
class EventOccurrence:
    """One occurrence in a window, already masked for the actor."""

    event_id: UUID
    calendar_id: UUID
    recurrence_id: datetime | None
    title: str
    busy_only: bool
    all_day: bool
    starts_at: datetime
    ends_at: datetime
    status: str
    start_date: date | None = None  # All-day only: the first day (#312).
    end_date: date | None = None  # All-day only: the day after the last one (exclusive).
    source_app: str = ""  # Managed events (#537); empty for a busy block.
    source_path: str = ""


@dataclass(frozen=True, slots=True)
class AttendeeInfo:
    """One invitation: who, the RSVP and whether it is optional (#344)."""

    sysid: UUID
    event_id: UUID
    user_id: UUID
    response: str
    optional: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ReminderInfo:
    """One reminder of an event (#344)."""

    sysid: UUID
    event_id: UUID
    minutes_before: int
    channel_hint: str
    revision: int


def attendee_info(row: Any) -> AttendeeInfo:
    return AttendeeInfo(row.pk, row.event_id, row.membership.user_id, row.response, row.optional, row.revision)


def reminder_info(row: Any) -> ReminderInfo:
    return ReminderInfo(row.pk, row.event_id, row.minutes_before, row.channel_hint, row.revision)


@dataclass(frozen=True, slots=True)
class BusyBlock:
    user_id: UUID
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True, slots=True)
class CalendarBusyBlock:
    """A busy interval of a calendar (#538): never a title or a detail."""

    calendar_id: UUID
    starts_at: datetime
    ends_at: datetime
