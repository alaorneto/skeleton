"""The support channel of the platform (#1283): the index, the platform's notice and ``platform:support``.

PostgreSQL with the runtime role. The example app stands in for the channel app (the caller is
patched, as the stack would name it); the real channel is ``skeleton_support`` (#1285).
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from skeleton.accounts.services import bootstrap_identity
from skeleton.service_api import applications
from skeleton.service_api.errors import Forbidden, InvalidInput, NotFound
from skeleton.service_api.platform_support import PlatformSupportService, SupportChannel, in_organization
from skeleton.support import channel as channels
from skeleton.system import availability
from skeleton.tenancy.context import current_context, request_context, system_context
from skeleton.testing.applications import activate_app
from skeleton.testing.service_api import acting_as

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.closed_app_defaults, pytest.mark.needs_example_app]
PASSWORD = "Support-channel-Password!1283"
NOTES = "example_notes"


def demote(user):
    with system_context(reason="test:support-demote"):
        user.is_staff = user.is_superuser = False
        user.save(update_fields=["is_staff", "is_superuser"])


@pytest.fixture
def channel(monkeypatch):
    channels.unregister_support_channel()
    channels.register_support_channel(SupportChannel(owner_app=NOTES, screen_id="queue"))
    monkeypatch.setattr(applications, "calling_app_label", lambda: NOTES)
    yield
    channels.unregister_support_channel()


@pytest.fixture
def setup(channel):
    platform, org_a = bootstrap_identity(
        email="support-platform@example.test", organization="support-a", name="A", password=PASSWORD
    )
    admin_b, org_b = bootstrap_identity(
        email="support-b@example.test", organization="support-b", name="B", password=PASSWORD
    )
    demote(admin_b)
    admin_b.refresh_from_db()
    with request_context(actor=platform, request_id=uuid4(), source="test:support-offer"):
        availability.set_app_availability(NOTES, user=platform, mode="all", revision=0)
    activate_app(NOTES, org_b.pk)
    return platform, org_a, admin_b, org_b


def opened(service, actor, ticket_id, *, awaiting="platform", **values):
    defaults = {"code": "CH-2026-000001", "title": "Não consigo emitir a fatura", "status": "open"}
    service.publish(
        actor=actor,
        ticket_id=ticket_id,
        awaiting=awaiting,
        opened_at=timezone.now() - timedelta(minutes=5),
        **{**defaults, **values},
    )


def notices():
    from skeleton.notifications.models import PlatformNotification

    with system_context(reason="test:support-notices"):
        return list(PlatformNotification.objects.filter(type_code="platform.support_ticket").order_by("created_at"))


def global_request(user):
    return request_context(actor=user, request_id=uuid4(), source="test:support-platform")


def test_publish_indexes_and_tells_the_platform_once_per_turn(setup):
    platform, org_a, admin_b, org_b = setup
    service, ticket = PlatformSupportService(), uuid4()
    with acting_as(admin_b, org_b) as actor:
        opened(service, actor, ticket)
    sent = notices()
    assert [notice.payload for notice in sent] == [
        {"code": "CH-2026-000001", "organization": str(org_b.pk), "ticket": str(ticket)}
    ]
    with acting_as(admin_b, org_b) as actor:  # Still the platform's turn: no second notice.
        opened(service, actor, ticket, title="Não consigo emitir a fatura de março")
    assert len(notices()) == 1
    with global_request(platform) as _, in_organization(actor=platform, organization_id=org_b.pk):
        assert current_context().organization_id == org_b.pk and current_context().source == "system:platform:support"
        opened(service, platform, ticket, awaiting="organization", status="waiting")
    with acting_as(admin_b, org_b) as actor:  # The organization answers: the platform's turn again.
        opened(service, actor, ticket, status="open")
    assert len(notices()) == 2
    with global_request(platform):
        page = service.queue(actor=platform)
        entry = service.queue_entry(actor=platform, organization_id=org_b.pk, ticket_id=ticket)
    assert [item.ticket_id for item in page.items] == [ticket]
    assert (entry.organization_name, entry.status, entry.awaiting) == ("B", "open", "platform")
    assert entry.title == "Não consigo emitir a fatura"  # Each publication carries the ticket's current values.
    with global_request(platform):
        assert service.queue(actor=platform, awaiting="organization").items == ()
        with pytest.raises(NotFound):
            service.queue_entry(actor=platform, organization_id=org_a.pk, ticket_id=ticket)


def test_publish_refuses_other_apps_tenants_and_bad_values(setup, monkeypatch):
    platform, org_a, admin_b, org_b = setup
    service, ticket = PlatformSupportService(), uuid4()
    with acting_as(admin_b, org_b) as actor:
        opened(service, actor, ticket)
    activate_app(NOTES, org_a.pk)
    with acting_as(platform, org_a) as actor, pytest.raises(Forbidden):
        opened(service, actor, ticket, title="Sequestro")  # A's request cannot touch B's ticket.
    for values in ({"awaiting": "someone"}, {"title": "a\x00b"}, {"code": ""}, {"title": "x" * 201}):
        with acting_as(admin_b, org_b) as actor, pytest.raises(InvalidInput):
            opened(service, actor, uuid4(), **values)
    with acting_as(admin_b, org_b) as actor, pytest.raises(InvalidInput):
        service.publish(
            actor=actor,
            ticket_id=uuid4(),
            code="X",
            title="Y",
            status="open",
            awaiting="platform",
            opened_at=timezone.now().replace(tzinfo=None),
        )
    monkeypatch.setattr(applications, "calling_app_label", lambda: "skeleton_calendar")
    with acting_as(admin_b, org_b) as actor, pytest.raises(Forbidden):
        opened(service, actor, uuid4())
    with global_request(platform), pytest.raises(Forbidden):
        service.queue(actor=platform)
    channels.unregister_support_channel()
    monkeypatch.setattr(applications, "calling_app_label", lambda: NOTES)
    with acting_as(admin_b, org_b) as actor, pytest.raises(Forbidden):
        opened(service, actor, uuid4())  # Without a registered channel nobody publishes.
    assert len(notices()) == 1  # Only the first, valid ticket told the platform.


def test_only_the_platform_administrator_reads_the_queue_and_enters(setup):
    platform, org_a, admin_b, org_b = setup
    service = PlatformSupportService()
    with global_request(admin_b), pytest.raises(Forbidden):
        service.queue(actor=admin_b)
    with global_request(admin_b), pytest.raises(Forbidden):
        with in_organization(actor=admin_b, organization_id=org_b.pk):
            pass
    with acting_as(platform, org_a) as actor, pytest.raises(Forbidden):
        service.queue(actor=actor)  # Inside an organization the queue is not read.
    with acting_as(platform, org_a) as actor, pytest.raises(Forbidden):
        with in_organization(actor=actor, organization_id=org_b.pk):
            pass
    with global_request(platform), pytest.raises(NotFound):
        with in_organization(actor=platform, organization_id=org_a.pk):  # The channel app is off in A.
            pass
    with global_request(platform), pytest.raises(Forbidden):
        with in_organization(actor=admin_b, organization_id=org_b.pk):  # Not the request's actor.
            pass


def test_check_e073_reports_the_channel_problems(channel):
    from skeleton.support.checks import support_channel_checks

    problems = [error.msg for error in support_channel_checks()]
    assert problems == [f"{NOTES}: queue is not a platform screen (scope platform, kind custom) of the app"]
    channels.register_support_channel(SupportChannel(owner_app="skeleton_calendar", screen_id="queue"))
    channels.register_support_channel(object())
    errors = support_channel_checks()
    assert {error.id for error in errors} == {"skeleton.E073"}
    assert any("already registered" in error.msg for error in errors)
    assert any("takes a SupportChannel" in error.msg for error in errors)
    channels.unregister_support_channel()
    channels.register_support_channel(SupportChannel(owner_app="not_installed", screen_id="queue"))
    assert [error.msg for error in support_channel_checks()] == [
        "not_installed: the owner of the support channel is not an installed app"
    ]


def test_the_queue_orders_by_who_waits_and_counts(setup):
    platform, _, admin_b, org_b = setup
    service = PlatformSupportService()
    tickets = {name: uuid4() for name in ("low", "old", "new", "urgent", "answered", "done")}
    with acting_as(admin_b, org_b) as actor:
        opened(service, actor, tickets["low"], code="T-low", priority="low")
        opened(service, actor, tickets["old"], code="T-old", priority="normal")
        opened(service, actor, tickets["new"], code="T-new", priority="normal")
        opened(service, actor, tickets["urgent"], code="T-urgent", priority="urgent")
        opened(service, actor, tickets["answered"], code="T-answered", awaiting="organization")
        opened(service, actor, tickets["done"], code="T-done", awaiting="nobody", closed_at=timezone.now())
    with global_request(platform):
        waiting = service.queue(actor=platform, awaiting="platform").items
        assert [line.code for line in waiting] == ["T-urgent", "T-old", "T-new", "T-low"]
        assert [line.code for line in service.queue(actor=platform, awaiting="organization").items] == ["T-answered"]
        assert [line.code for line in service.queue(actor=platform, only_closed=True).items] == ["T-done"]
        totals = service.queue_totals(actor=platform)
        assert (totals.waiting_platform, totals.urgent, totals.waiting_organization) == (4, 1, 1)
        assert totals.oldest_since == min(line.awaiting_since for line in waiting)
    since = {line.code: line.awaiting_since for line in waiting}
    with acting_as(admin_b, org_b) as actor:
        opened(service, actor, tickets["old"], code="T-old", priority="high")  # Another message, the same turn.
        opened(service, actor, tickets["new"], code="T-new", awaiting="organization")
    with global_request(platform):
        kept = service.queue_entry(actor=platform, organization_id=org_b.pk, ticket_id=tickets["old"])
        passed = service.queue_entry(actor=platform, organization_id=org_b.pk, ticket_id=tickets["new"])
        assert kept.awaiting_since == since["T-old"] and kept.last_activity_at > since["T-old"]
        assert passed.awaiting_since > since["T-new"]
    with global_request(admin_b), pytest.raises(Forbidden):
        service.queue_totals(actor=admin_b)
