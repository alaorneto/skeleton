"""Managed events without calendar pages (#540, #1111): link to the source app, nothing of the source in ICS.

The calendar is a library: its notifications lead to the page of the event in the app that manages
it, and the export and the feed never carry anything of the source.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.contrib.calendar.attendees import event_url
from skeleton.contrib.calendar.models import Calendar
from skeleton.contrib.calendar.service_api import CalendarService
from skeleton.service_api import Conflict
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.applications import activate_app, open_app
from tools.security_fixtures import actor_tenant

pytestmark = pytest.mark.needs_example_app
SOURCE = "example_notes"
PATH = f"apps/{SOURCE}/appointments/42/"
START = (datetime.now(UTC) + timedelta(days=2)).replace(hour=13, minute=0, second=0, microsecond=0)


@pytest.fixture
def managed(agenda):
    open_app(SOURCE)
    activate_app(SOURCE, agenda.a.pk)
    with actor_tenant(agenda.alice, agenda.a):
        calendar = Calendar(
            organization_id=agenda.a.pk,
            owner=agenda.alice,
            name="Atendimentos",
            kind="shared",
            visibility="organization",
        )
        calendar.save()
    with system_context(reason="test:managed-views", organization_id=agenda.a.pk):
        event = CalendarService().put_managed_event(
            actor=None,
            source_app=SOURCE,
            source_key="appointment-42",
            calendar_id=calendar.pk,
            data={
                "title": "Atendimento",
                "starts_at": START,
                "ends_at": START + timedelta(hours=1),
                "is_private": False,
            },
            attendee_user_ids=(agenda.bob.pk,),
            source_path=PATH,
        )
    return calendar, event


def notification(agenda, event):
    return SimpleNamespace(organization_id=agenda.a.pk, payload={"event": str(event.sysid)})


def test_the_notification_of_a_managed_event_leads_to_its_source(agenda, managed):
    _, event = managed
    origin = reverse("web:dashboard", kwargs={"organization_id": agenda.a.pk}) + PATH
    with actor_tenant(agenda.alice, agenda.a):
        assert event_url(agenda.alice, notification(agenda, event)) == origin


def test_with_the_source_app_disabled_the_link_disappears(agenda, managed):
    from skeleton.testing.service_api import _set_enabled

    _, event = managed
    with actor_tenant(agenda.admin, agenda.a) as admin:
        _set_enabled(SOURCE, admin or agenda.admin, enabled=False)
    with actor_tenant(agenda.alice, agenda.a):
        assert event_url(agenda.alice, notification(agenda, event)) is None


def test_cancelling_a_managed_event_outside_its_app_is_a_conflict(agenda, managed):
    _, event = managed
    with actor_tenant(agenda.alice, agenda.a), pytest.raises(Conflict):
        CalendarService().cancel_event(actor=agenda.alice, event_id=event.sysid, expected_revision=event.revision)


def test_ics_and_feed_carry_nothing_of_the_source(agenda, managed):
    from django.utils import timezone

    from skeleton.service_api.tokens import FeedTokenService

    calendar, _ = managed
    with actor_tenant(agenda.alice, agenda.a):
        download = CalendarService().export_calendar(actor=agenda.alice, calendar_id=calendar.pk).encode()
    assert b"Atendimento" in download
    assert PATH.encode() not in download and SOURCE.encode() not in download
    with request_context(actor=agenda.bob, request_id=uuid4(), source="test:feed"):
        issued = FeedTokenService().issue(
            actor=agenda.bob, name="Feed", scope="calendar.feed", expires_at=timezone.now() + timedelta(days=30)
        )
    feed = Client().get(f"/me/apps/skeleton_calendar/feed/{issued.text}.ics").content
    assert b"Atendimento" in feed and PATH.encode() not in feed and SOURCE.encode() not in feed
