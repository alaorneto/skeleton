"""Sharing, renaming and deleting calendars, and managed calendars (#670), through the service (#1111).

The calendar is a library without member pages: the app built on it offers these operations.
"""

import warnings
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from skeleton.contrib.calendar.models import Calendar, valid_source_path
from skeleton.contrib.calendar.service_api import CalendarService
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.access import AccessService
from skeleton.tenancy.context import system_context
from skeleton.testing.applications import activate_app, open_app
from tools.security_fixtures import actor_tenant

SOURCE = "example_notes"
PATH = f"apps/{SOURCE}/schedules/3/"
TABLE = "skeleton_calendar.calendar"


def shared(agenda, *, source_app="", source_path=""):
    with actor_tenant(agenda.admin, agenda.a):
        return CalendarService().create_shared_calendar(
            actor=agenda.admin,
            name="Equipe",
            owner_user_id=agenda.alice.pk,
            timezone="America/Sao_Paulo",
            idempotency_key=uuid4().hex,
            source_app=source_app,
            source_path=source_path,
        )


def grants(agenda, calendar_id):
    with actor_tenant(agenda.admin, agenda.a):
        rows = AccessService().record_grants(actor=agenda.admin, table_key=TABLE, record_id=calendar_id)
    return {(row.group_id or row.membership_user_id, row.action) for row in rows}


def writable(agenda, calendar):
    with actor_tenant(agenda.bob, agenda.a):
        [info] = [row for row in CalendarService().calendars(actor=agenda.bob) if row.sysid == calendar.sysid]
    return info.writable


@pytest.fixture
def source(agenda):
    open_app(SOURCE)
    for organization in (agenda.a, agenda.b):
        activate_app(SOURCE, organization.pk)
    return SOURCE


def test_source_paths_stay_inside_the_source_app():
    assert valid_source_path("med", "") and valid_source_path("med", "apps/med/schedules/1/")
    for path in ("apps/other/1/", "apps/med/../x", "https://x.test/apps/med/", "apps/med//x", "apps/med\\x"):
        assert not valid_source_path("med", path), path


@pytest.mark.needs_example_app
def test_creating_a_managed_calendar_validates_the_source(agenda, source):
    with actor_tenant(agenda.admin, agenda.a):
        for app, path in (("skeleton_calendar", ""), ("unknown_app", ""), (source, "apps/other/1/")):
            with pytest.raises(InvalidInput):
                CalendarService().create_shared_calendar(
                    actor=agenda.admin,
                    name="X",
                    owner_user_id=agenda.alice.pk,
                    timezone="UTC",
                    idempotency_key=uuid4().hex,
                    source_app=app,
                    source_path=path,
                )


@pytest.mark.needs_example_app
def test_an_app_claims_the_calendars_it_created_before_the_marker(agenda, source):
    calendar = shared(agenda)
    service = CalendarService()
    with actor_tenant(agenda.admin, agenda.a):
        with pytest.raises(Conflict) as stale:
            service.claim_calendar(
                actor=agenda.admin,
                calendar_id=calendar.sysid,
                source_app=source,
                expected_revision=calendar.revision + 1,
            )
        assert stale.value.code == "stale_revision"
        claimed = service.claim_calendar(
            actor=agenda.admin,
            calendar_id=calendar.sysid,
            source_app=source,
            source_path=PATH,
            expected_revision=calendar.revision,
        )
        assert claimed.source_app == source and claimed.revision == calendar.revision + 1
        # Idempotent: the same claim again changes nothing, whatever the revision.
        again = service.claim_calendar(
            actor=agenda.admin, calendar_id=calendar.sysid, source_app=source, source_path=PATH, expected_revision=0
        )
        assert again.revision == claimed.revision
    # Another app does not claim a calendar of someone else, not even the system.
    with system_context(reason="test:claim", organization_id=agenda.a.pk):
        with pytest.raises(Conflict) as foreign:
            service.claim_calendar(
                actor=None, calendar_id=calendar.sysid, source_app="skeleton_ledger", expected_revision=claimed.revision
            )
        assert foreign.value.code == "managed_calendar"


@pytest.mark.needs_example_app
def test_claim_is_authorized_and_only_for_shared_calendars(agenda, source):
    calendar = shared(agenda)
    service = CalendarService()
    with actor_tenant(agenda.bob, agenda.a), pytest.raises(NotFound):
        service.claim_calendar(actor=agenda.bob, calendar_id=calendar.sysid, source_app=source, expected_revision=1)
    with actor_tenant(agenda.alice, agenda.a), pytest.raises(Forbidden):
        # Alice owns and writes it, but has no access.manage.
        service.claim_calendar(actor=agenda.alice, calendar_id=calendar.sysid, source_app=source, expected_revision=1)
    with actor_tenant(agenda.admin, agenda.a):
        personal = service.my_calendars(actor=agenda.admin)[0]
        assert personal.kind == "personal"
        with pytest.raises(InvalidInput):
            service.claim_calendar(
                actor=agenda.admin, calendar_id=personal.sysid, source_app=source, expected_revision=personal.revision
            )
    with actor_tenant(agenda.bob, agenda.b), pytest.raises(NotFound):
        service.claim_calendar(actor=agenda.bob, calendar_id=calendar.sysid, source_app=source, expected_revision=1)


def test_record_grants_needs_access_manage(agenda):
    calendar = shared(agenda)
    with actor_tenant(agenda.alice, agenda.a), pytest.raises(Forbidden):
        AccessService().record_grants(actor=agenda.alice, table_key=TABLE, record_id=calendar.sysid)
    with actor_tenant(agenda.admin, agenda.a), pytest.raises(InvalidInput):
        AccessService().record_grants(actor=agenda.admin, table_key="skeleton_calendar.event", record_id=calendar.sysid)


def sharing_of(agenda, actor, calendar_id, organization=None):
    with actor_tenant(actor, organization or agenda.a):
        return CalendarService().calendar_sharing(actor=actor, calendar_id=calendar_id)


def share(agenda, actor, calendar_id, revision, **subjects):
    with actor_tenant(actor, agenda.a):
        return CalendarService().set_calendar_sharing(
            actor=actor, calendar_id=calendar_id, expected_revision=revision, **subjects
        )


def readable_by_bob(agenda, calendar):
    with actor_tenant(agenda.bob, agenda.a):
        return calendar.sysid in {row.sysid for row in CalendarService().calendars(actor=agenda.bob)}


def test_changing_the_sharing_grants_and_revokes_on_the_next_call(agenda):
    calendar = shared(agenda)
    assert not readable_by_bob(agenda, calendar)
    current = sharing_of(agenda, agenda.admin, calendar.sysid)
    assert current.calendar_id == calendar.sysid and current.reader_user_ids == () == current.writer_group_ids
    result = share(agenda, agenda.admin, calendar.sysid, current.revision, reader_user_ids=(agenda.bob.pk,))
    assert result.reader_user_ids == (agenda.bob.pk,)
    assert grants(agenda, calendar.sysid) == {(agenda.bob.pk, "read")}
    assert readable_by_bob(agenda, calendar) and not writable(agenda, calendar)
    # Promoted to writer, then left out: update and read are revoked, the calendar is gone again.
    share(agenda, agenda.admin, calendar.sysid, current.revision, writer_user_ids=(agenda.bob.pk,))
    assert grants(agenda, calendar.sysid) == {(agenda.bob.pk, "read"), (agenda.bob.pk, "update")}
    assert writable(agenda, calendar)
    share(agenda, agenda.admin, calendar.sysid, current.revision, writer_group_ids=(agenda.group.pk,))
    assert grants(agenda, calendar.sysid) == {(agenda.group.pk, "read"), (agenda.group.pk, "update")}
    assert sharing_of(agenda, agenda.admin, calendar.sysid).writer_group_ids == (agenda.group.pk,)
    share(agenda, agenda.admin, calendar.sysid, current.revision)
    assert grants(agenda, calendar.sysid) == set()


def test_sharing_needs_access_manage_a_current_revision_and_one_list_per_subject(agenda):
    calendar = shared(agenda)
    with actor_tenant(agenda.alice, agenda.a):  # Alice owns and writes it, without access.manage.
        with pytest.raises(Forbidden):
            CalendarService().calendar_sharing(actor=agenda.alice, calendar_id=calendar.sysid)
        with pytest.raises(Forbidden):
            CalendarService().set_calendar_sharing(
                actor=agenda.alice, calendar_id=calendar.sysid, expected_revision=calendar.revision
            )
    with pytest.raises(Conflict) as stale:
        share(agenda, agenda.admin, calendar.sysid, calendar.revision + 5, reader_user_ids=(agenda.bob.pk,))
    assert stale.value.code == "stale_revision"
    with pytest.raises(InvalidInput) as both:
        share(
            agenda,
            agenda.admin,
            calendar.sysid,
            calendar.revision,
            reader_user_ids=(agenda.bob.pk,),
            writer_user_ids=(agenda.bob.pk,),
        )
    assert list(both.value.errors) == ["reader_user_ids"]
    with pytest.raises(InvalidInput):
        share(agenda, agenda.admin, calendar.sysid, calendar.revision, reader_user_ids=[agenda.bob.pk])
    with actor_tenant(agenda.admin, agenda.a):
        personal = CalendarService().my_calendars(actor=agenda.admin)[0]
    with pytest.raises(InvalidInput):
        share(agenda, agenda.admin, personal.sysid, personal.revision, reader_user_ids=(agenda.bob.pk,))
    assert grants(agenda, calendar.sysid) == set()


def test_rename_and_delete_with_the_read_revision(agenda):
    calendar = shared(agenda)
    service = CalendarService()
    with actor_tenant(agenda.admin, agenda.a):
        with pytest.raises(Conflict) as stale:
            service.rename_calendar(
                actor=agenda.admin, calendar_id=calendar.sysid, name="Nova", expected_revision=calendar.revision + 5
            )
        assert stale.value.code == "stale_revision"
        for bad in ("", "x" * 151, "linha\nquebrada"):
            with pytest.raises(InvalidInput):
                service.rename_calendar(
                    actor=agenda.admin, calendar_id=calendar.sysid, name=bad, expected_revision=calendar.revision
                )
        renamed = service.rename_calendar(
            actor=agenda.admin, calendar_id=calendar.sysid, name="Central", expected_revision=calendar.revision
        )
        assert renamed.name == "Central" and renamed.revision == calendar.revision + 1
        with pytest.raises(Conflict):
            service.delete_calendar(actor=agenda.admin, calendar_id=calendar.sysid, expected_revision=calendar.revision)
        service.delete_calendar(actor=agenda.admin, calendar_id=calendar.sysid, expected_revision=renamed.revision)
        assert not Calendar.objects.filter(pk=calendar.sysid).exists()


def test_renaming_needs_writing_and_deleting_needs_an_empty_calendar(agenda):
    calendar = shared(agenda)
    start = datetime(2027, 3, 1, 9, tzinfo=UTC)
    share(agenda, agenda.admin, calendar.sysid, calendar.revision, reader_user_ids=(agenda.bob.pk,))
    with actor_tenant(agenda.bob, agenda.a), pytest.raises(Forbidden):
        CalendarService().rename_calendar(
            actor=agenda.bob, calendar_id=calendar.sysid, name="Outro", expected_revision=calendar.revision
        )
    with actor_tenant(agenda.alice, agenda.a):
        CalendarService().create_event(
            actor=agenda.alice,
            calendar_id=calendar.sysid,
            data={"title": "Reunião", "starts_at": start, "ends_at": start + timedelta(hours=1)},
        )
    with actor_tenant(agenda.admin, agenda.a):
        with pytest.raises(Conflict) as live:
            CalendarService().delete_calendar(
                actor=agenda.admin, calendar_id=calendar.sysid, expected_revision=calendar.revision
            )
        assert live.value.code == "live_references"
        assert Calendar.objects.filter(pk=calendar.sysid).exists()


@pytest.mark.needs_example_app
def test_a_managed_calendar_changes_only_in_its_app(agenda, source):
    calendar = shared(agenda, source_app=source, source_path=PATH)
    assert calendar.source_app == source and calendar.source_path == PATH
    service = CalendarService()
    with actor_tenant(agenda.admin, agenda.a):
        for change in (
            lambda: service.rename_calendar(
                actor=agenda.admin, calendar_id=calendar.sysid, name="Outro", expected_revision=calendar.revision
            ),
            lambda: service.set_calendar_sharing(
                actor=agenda.admin,
                calendar_id=calendar.sysid,
                expected_revision=calendar.revision,
                reader_user_ids=(agenda.bob.pk,),
            ),
            lambda: service.delete_calendar(
                actor=agenda.admin, calendar_id=calendar.sysid, expected_revision=calendar.revision
            ),
        ):
            with pytest.raises(Conflict) as refused:
                change()
            assert refused.value.code == "managed_calendar"
    assert grants(agenda, calendar.sysid) == set()
    # The table gateway refuses the change too: only the source app's service changes it.
    from skeleton.contrib.calendar import services

    with actor_tenant(agenda.admin, agenda.a):
        row = Calendar.objects.get(pk=calendar.sysid)
        with pytest.raises(Exception, match="gerenciado"):
            services.update_calendar_record(row, user=agenda.admin, values={"name": "Outro"})
        with pytest.raises(Exception, match="gerenciado"):
            services.delete_calendar_record(row, user=agenda.admin)
        row.refresh_from_db()
        row.source_app = "skeleton_ledger"
        with pytest.raises(Exception, match="não muda"):
            row.save(update_fields={"source_app"})
    # The deprecated links point at the source app only.
    with actor_tenant(agenda.alice, agenda.a), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        links = service.calendar_links(actor=agenda.alice, calendar_id=calendar.sysid)
    assert links.calendar_path == PATH and links.subscription_path == ""
    assert any(issubclass(item.category, DeprecationWarning) for item in caught)


def test_organization_b_does_not_reach_the_calendars_of_a(agenda):
    from skeleton.contrib.calendar.services import grant_member_access

    calendar = shared(agenda)
    with actor_tenant(agenda.bob, agenda.b):
        grant_member_access(actor=agenda.bob)
    service = CalendarService()
    with actor_tenant(agenda.bob, agenda.b):  # Bob administers B.
        assert calendar.sysid not in {row.sysid for row in service.calendars(actor=agenda.bob)}
        for call in (
            lambda: service.calendar_sharing(actor=agenda.bob, calendar_id=calendar.sysid),
            lambda: service.set_calendar_sharing(actor=agenda.bob, calendar_id=calendar.sysid, expected_revision=1),
            lambda: service.rename_calendar(
                actor=agenda.bob, calendar_id=calendar.sysid, name="X", expected_revision=1
            ),
            lambda: service.delete_calendar(actor=agenda.bob, calendar_id=calendar.sysid, expected_revision=1),
            lambda: service.export_calendar(actor=agenda.bob, calendar_id=calendar.sysid),
            lambda: service.issue_calendar_link(actor=agenda.bob, calendar_id=calendar.sysid),
        ):
            with pytest.raises(NotFound):
                call()
        with pytest.raises(NotFound):
            AccessService().record_grants(actor=agenda.bob, table_key=TABLE, record_id=calendar.sysid)
