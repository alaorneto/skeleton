"""Service API of the calendar (docs/service-api.md): the only module other apps may import.

The methods live in one module per subject (``service_calendars``, ``service_management``, ``service_events``,
``service_attendees``, ``service_reminders``, ``service_managed`` and ``service_availability``),
the DTOs in ``service_types`` and the limits and internal helpers in ``service_support`` (#929).
This module composes ``CalendarService`` and re-exports every public name it had.
"""

from __future__ import annotations

from skeleton.service_api import ServiceAPI

from .service_attendees import AttendeeMethods
from .service_availability import AvailabilityMethods
from .service_calendars import CalendarMethods
from .service_events import EventMethods
from .service_managed import ManagedEventMethods
from .service_management import CalendarManagementMethods
from .service_reminders import ReminderMethods
from .service_support import APP_LABEL as APP_LABEL
from .service_support import MAX_INVITES as MAX_INVITES
from .service_support import MAX_LIST as MAX_LIST
from .service_support import MAX_OCCURRENCES_PER_CALL as MAX_OCCURRENCES_PER_CALL
from .service_support import MAX_WINDOW_DAYS as MAX_WINDOW_DAYS
from .service_support import occurrences_in as occurrences_in
from .service_types import AttendeeInfo as AttendeeInfo
from .service_types import BusyBlock as BusyBlock
from .service_types import CalendarBusyBlock as CalendarBusyBlock
from .service_types import CalendarInfo as CalendarInfo
from .service_types import CalendarLinks as CalendarLinks
from .service_types import CalendarSharing as CalendarSharing
from .service_types import EventInfo as EventInfo
from .service_types import EventOccurrence as EventOccurrence
from .service_types import FeedLink as FeedLink
from .service_types import ReminderInfo as ReminderInfo
from .service_types import attendee_info as attendee_info
from .service_types import calendar_info as calendar_info
from .service_types import event_info as event_info
from .service_types import reminder_info as reminder_info


class CalendarService(
    CalendarMethods,
    CalendarManagementMethods,
    EventMethods,
    AttendeeMethods,
    ReminderMethods,
    ManagedEventMethods,
    AvailabilityMethods,
    ServiceAPI,
):
    """Calendars and events of the current organization, authorized for the actor."""

    app_label = APP_LABEL
