"""``request_memo`` against real records (#1222): isolation, writes, rollback and its documented limit.

Runs on PostgreSQL with the runtime role.
"""

from uuid import uuid4

import pytest
from django.db import connection, models, transaction
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.access.policies import authorized_queryset
from skeleton.service_api import request_memo
from skeleton.tenancy.context import external_context, request_context, tenant_context
from skeleton.testing.external import external_scenario
from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

PASSWORD = "Fixture-only-password-2026!"  # noqa: S105 - disposable password of the local security fixture
TITLES = "example_notes.readable_titles"
TABLE = "example_notes.note"
pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]


@pytest.fixture
def records(skeleton_db):
    return build_security_fixture()


class Reads:
    """What an app keeps: the titles the actor may read, authorized by the service that reads them."""

    def __init__(self, actor):
        self.actor, self.loads = actor, 0

    def load(self):
        from examples.notes.models import Note

        self.loads += 1
        readable = authorized_queryset(Note, user=self.actor, action="read")
        return tuple(sorted(readable.values_list("title", flat=True)))

    def titles(self):
        return request_memo(TITLES, "all", self.load)


class Undo(Exception):
    pass


def new_note(records, title, **values):
    from examples.notes.models import Note

    return Note(organization=records.a, owner=records.alice, code=f"memo-{uuid4().hex[:12]}", title=title, **values)


def test_a_read_repeated_in_a_request_reaches_the_database_once(records):
    reads = Reads(records.alice)
    with actor_tenant(records.alice, records.a):
        with CaptureQueriesContext(connection) as first:
            titles = reads.titles()
        with CaptureQueriesContext(connection) as again:
            assert reads.titles() is titles and reads.titles() is titles
    assert "Private" in titles
    assert len(first.captured_queries) >= 1 and len(again.captured_queries) == 0 and reads.loads == 1


def test_one_person_reads_each_organization_on_its_own(records):
    """Bob belongs to both organizations: what he read in one never answers in the other."""
    reads = Reads(records.bob)
    with actor_tenant(records.bob, records.a):
        in_a = reads.titles()
    with actor_tenant(records.bob, records.b):
        in_b = reads.titles()
        assert in_b == reads.load() == ("Foreign",)
    assert in_a and "Foreign" not in in_a and reads.loads == 3


def test_two_people_of_one_organization_never_share_a_value(records):
    alice, bob = Reads(records.alice), Reads(records.bob)
    with actor_tenant(records.alice, records.a):
        of_alice = alice.titles()
    with actor_tenant(records.bob, records.a):
        of_bob = bob.titles()
        assert of_bob == bob.load()
    assert "Private" in of_alice and "Private" not in of_bob


def test_the_member_and_the_portal_of_one_person_keep_apart():
    """A person who is a member and an external person of the same organization, in the same request."""
    scenario = external_scenario("memo-app")
    with request_context(actor=scenario.dual, request_id=uuid4(), source="test:memo"):
        with tenant_context(organization_id=scenario.a.pk, actor=scenario.dual, source="test:memo"):
            assert request_memo(TITLES, "kind", lambda: "member") == "member"
        with external_context(organization_id=scenario.a.pk, actor=scenario.dual, source="http:portal"):
            assert request_memo(TITLES, "kind", lambda: "portal") == "portal"
            assert request_memo(TITLES, "kind", lambda: "never") == "portal"
        with tenant_context(organization_id=scenario.a.pk, actor=scenario.dual, source="test:memo"):
            assert request_memo(TITLES, "kind", lambda: "never") == "member"


def test_every_record_write_makes_the_next_call_read_again(records, subtests):
    from examples.notes.models import Note

    def create(_note):
        new_note(records, "Created").save()

    def edit(note):
        note.title = "Edited"
        note.save()

    def update(note):
        Note.objects.filter(pk=note.pk).update(title="Updated")

    def delete(note):
        note.delete()

    def restore(note):
        note.delete()
        Note.all_objects.get(pk=note.pk).restore()

    def delete_many(note):
        Note.objects.filter(pk=note.pk).delete()

    def bulk_create(_note):
        Note.objects.bulk_create([new_note(records, "Bulk")])

    writes = (create, edit, update, delete, restore, delete_many, bulk_create)
    for write in writes:
        with subtests.test(write.__name__):
            reads = Reads(records.alice)
            with actor_tenant(records.alice, records.a):
                note = new_note(records, f"Target of {write.__name__}")
                note.save()
            with actor_tenant(records.alice, records.a):
                before = reads.titles()
                assert reads.titles() is before and reads.loads == 1
                write(Note.objects.get(pk=note.pk))
                after = reads.titles()
                assert after == reads.load() and reads.loads == 3
                # Nothing is kept again in this request: a savepoint may still undo the write.
                assert reads.titles() == after and reads.loads == 4
            with actor_tenant(records.alice, records.a):
                # The next request keeps its reads again.
                kept = reads.titles()
                assert reads.titles() is kept and kept == after and reads.loads == 5


def test_a_value_read_inside_a_rolled_back_savepoint_is_not_answered_after_it(records):
    reads = Reads(records.alice)
    with actor_tenant(records.alice, records.a):
        before = reads.titles()
        with pytest.raises(Undo):
            with transaction.atomic():
                new_note(records, "Undone").save()
                assert "Undone" in reads.titles()
                raise Undo
        after = reads.titles()
        assert "Undone" not in after and after == before == reads.load()


def test_a_unit_of_work_without_a_request_keeps_its_reads_only_while_it_lasts(records):
    """A job opens the organization's context with no request: the memo lasts that context."""
    reads = Reads(records.alice)
    for unit in (1, 2):
        with tenant_context(organization_id=records.a.pk, actor=records.alice, source="job:test-memo"):
            titles = reads.titles()
            assert reads.titles() is titles and reads.loads == unit
    counted = []
    for _ in range(2):  # Outside any context: nothing to keep the value in.
        request_memo(TITLES, "outside", lambda: counted.append(1) or len(counted))
    assert len(counted) == 2


def test_a_model_and_a_queryset_of_the_app_are_refused(records, subtests):
    from examples.notes.models import Note

    with actor_tenant(records.alice, records.a):
        loaders = {
            "model": lambda: Note.objects.get(pk=records.private.pk),
            "queryset": lambda: Note.objects.all(),
            "list of values": lambda: list(Note.objects.values_list("title", flat=True)),
        }
        for name, loader in loaders.items():
            with subtests.test(name):
                with pytest.raises(TypeError, match="request_memo"):
                    request_memo(TITLES, name, loader)


def test_a_write_below_the_record_models_is_the_documented_limit(records):
    """Direct SQL and ``QuerySet.update`` of Django below the record layer tell the request nothing."""
    from examples.notes.models import Note

    reads = Reads(records.alice)
    with actor_tenant(records.alice, records.a):
        before = reads.titles()
        below = Note.all_objects.filter(pk=records.private.pk)
        assert models.QuerySet.update(below, title="Below", revision=F("revision") + 1) == 1
        assert reads.titles() is before and "Below" not in before  # The value kept is now old.
        assert "Below" in reads.load()


def test_a_page_that_only_reads_writes_no_record(records, monkeypatch, subtests):
    """A page's memo lasts the whole page: reading the dashboard, a list or a record writes nothing."""
    from skeleton.common import models as record_models
    from skeleton.common import querysets

    written = []
    monkeypatch.setattr(querysets, "record_written", lambda: written.append(1))
    monkeypatch.setattr(record_models, "record_written", lambda: written.append(1))
    client = support.login(records.alice, password=PASSWORD, csrf=False)
    organization = {"organization_id": records.a.pk}
    pages = {
        "dashboard": reverse("web:dashboard", kwargs=organization),
        "catalog": reverse("web:catalog", kwargs=organization),
        "records": reverse("web:records", kwargs={**organization, "table_key": TABLE}),
        "record": reverse("web:record", kwargs={**organization, "table_key": TABLE, "sysid": records.private.pk}),
        "profile": reverse("web:profile"),
    }
    for name, path in pages.items():
        with subtests.test(name):
            written.clear()
            assert client.get(path).status_code == 200
            assert written == []
    with actor_tenant(records.alice, records.a):  # The same probe sees a write.
        new_note(records, "Probe").save()
    assert written
