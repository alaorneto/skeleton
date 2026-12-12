"""The database cost of writing one record (#1220): SQL statements of a create, an edit, a deletion and a restoration.

Every statement is a round trip, and a page or a job that writes many rows pays it once per row.
Before #1220 a record was validated with one statement per foreign key and uniqueness and three per
condition (a savepoint around the ``SELECT``), whatever had changed: the note of the example app
cost 22 statements to create, 21 to edit its title, 20 to delete and 23 to restore. The ceilings
below keep the cut; a write that needs more is a reason to look, not to raise them. Run with
``-s`` to see the count of each write.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from skeleton.access.models import AccessGroup
from skeleton.accounts.services import bootstrap_identity
from skeleton.common.models import SystemRecord
from skeleton.tenancy.context import tenant_context

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Write-cost-Password-2026!"

# A record with an owner, a visibility and one uniqueness among live rows (the note of the example
# app). Create: the savepoint and its release, the organization, the owner, the owner's membership,
# the uniqueness and the INSERT. Edit: the savepoint and its release, the membership and the UPDATE.
SECURED = {
    "create": 7,
    "edit a text field": 4,
    "edit the unique field": 5,  # the uniqueness is asked again
    "edit nothing": 4,
    "delete": 6,  # two savepoints, the lock of the row and the UPDATE; no table references a note
    "restore": 9,  # two savepoints and everything a create asks: a restored row is validated whole
    "queryset update of three rows": 7,  # savepoint, release, the rows, one UPDATE and one membership per row
}
# The same note under a group: one more parent.
GROUPED = {
    "create": SECURED["create"] + 1,  # the group, read once and locked
    "edit a text field": SECURED["edit a text field"],  # no parent is read again
    "move to another group": SECURED["edit a text field"] + 1,  # only the new group
}
# A record of the organization with two uniquenesses among live rows and no owner (an access group).
ORGANIZATION = {"create": 5, "edit a text field": 3, "restore": 7}


def _count(write):
    with CaptureQueriesContext(connection) as captured:
        write()
    return [query["sql"] for query in captured]


def _check(subtests, ceilings, name, write):
    statements = _count(write)
    with subtests.test(name):
        print(f"{name}: {len(statements)} statements (ceiling {ceilings[name]})")
        assert len(statements) <= ceilings[name], f"{name}: {len(statements)} statements\n" + "\n".join(statements)
    return statements


def _reads(statements, model):
    return [sql for sql in statements if sql.startswith("SELECT") and f'FROM "{model._meta.db_table}"' in sql]


@pytest.mark.needs_example_app
def test_writing_a_secured_record_stays_under_its_statements(subtests):
    from examples.notes.models import Note

    owner, organization = bootstrap_identity(
        email="write-cost@example.test", organization="write-cost", name="Write cost", password=PASSWORD
    )
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:write-cost"):
        note = Note(organization=organization, owner=owner, code="n1", title="First")
        _check(subtests, SECURED, "create", note.save)

        note.title = "First, edited"
        _check(subtests, SECURED, "edit a text field", note.save)

        note.code = "n1-renamed"
        _check(subtests, SECURED, "edit the unique field", note.save)

        _check(subtests, SECURED, "edit nothing", note.save)

        _check(subtests, SECURED, "delete", note.delete)

        _check(subtests, SECURED, "restore", note.restore)

        for code in ("n2", "n3"):
            Note(organization=organization, owner=owner, code=code, title="Another").save()
        _check(
            subtests,
            SECURED,
            "queryset update of three rows",
            lambda: Note.objects.filter(code__in=("n1-renamed", "n2", "n3")).update(body="Same text"),
        )


@pytest.mark.needs_example_app
def test_a_parent_costs_one_statement_when_it_is_set_and_none_while_it_stays(subtests):
    from examples.notes.models import Note

    owner, organization = bootstrap_identity(
        email="write-cost-parent@example.test", organization="write-cost-parent", name="Write cost", password=PASSWORD
    )
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:write-cost"):
        first = AccessGroup(organization=organization, code="g1", name="First")
        first.save()
        second = AccessGroup(organization=organization, code="g2", name="Second")
        second.save()

        note = Note(organization=organization, owner=owner, code="n1", title="First", visibility="group")
        note.owning_group = first
        created = _check(subtests, GROUPED, "create", note.save)
        with subtests.test("the group is read once, locked"):
            assert len(_reads(created, AccessGroup)) == 1, created
            assert _reads(created, AccessGroup)[0].endswith("FOR SHARE")

        note.title = "First, edited"
        edited = _check(subtests, GROUPED, "edit a text field", note.save)
        with subtests.test("an edit that keeps its parents reads none of them"):
            for parent in (AccessGroup, type(owner), type(organization)):
                assert not _reads(edited, parent), edited

        note.owning_group = second
        moved = _check(subtests, GROUPED, "move to another group", note.save)
        with subtests.test("only the new parent is read"):
            assert len(_reads(moved, AccessGroup)) == 1, moved
            assert _reads(moved, AccessGroup)[0].endswith("FOR SHARE")


def test_writing_an_organization_record_stays_under_its_statements(subtests):
    owner, organization = bootstrap_identity(
        email="write-cost-group@example.test", organization="write-cost-group", name="Write cost", password=PASSWORD
    )
    # A deletion asks every table that references the record whether a live row still does.
    referencing = [
        relation
        for relation in AccessGroup._meta.related_objects
        if isinstance(relation.related_model, type) and issubclass(relation.related_model, SystemRecord)
    ]
    ceilings = {**ORGANIZATION, "delete": 6 + len(referencing)}
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:write-cost"):
        group = AccessGroup(organization=organization, code="g1", name="First")
        _check(subtests, ceilings, "create", group.save)

        group.name = "First, edited"
        _check(subtests, ceilings, "edit a text field", group.save)

        _check(subtests, ceilings, "delete", group.delete)

        _check(subtests, ceilings, "restore", group.restore)
