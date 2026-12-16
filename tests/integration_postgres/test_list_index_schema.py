"""The deployed-schema check pins the listing index of exposed tables (#1224)."""

import pytest

from skeleton.system.checks import check_deployed_schema
from tools.integration_database import disposable_database_pair

pytestmark = pytest.mark.needs_example_app

TABLE = "example_notes_note"


def _owner_execute(statement):
    import psycopg

    pair = disposable_database_pair()
    with psycopg.connect(pair.owner, autocommit=True) as owner:
        owner.execute(statement)


def _list_indexes():
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'skeleton' AND indexname LIKE %s",
            ["%\\_sk\\_list"],
        )
        return dict(cursor.fetchall())


@pytest.fixture
def pristine(skeleton_db):
    from django.db import connection

    assert connection.vendor == "postgresql"
    assert check_deployed_schema() == []


def test_only_exposed_tables_have_the_listing_index(pristine):
    from skeleton.system.registry import all_specs

    exposed = {spec.model._meta.db_table for spec in all_specs() if spec.expose_api}
    indexes = _list_indexes()
    assert TABLE in exposed
    # Negative: no table that is not exposed (derived, global, operational, core) has it.
    assert set(indexes) == exposed
    assert indexes[TABLE].endswith("(organization_id, created_at, sysid) WHERE (deleted_at IS NULL)")


def test_the_generic_list_walks_the_index_instead_of_sorting(pristine):
    from uuid import uuid4

    from django.db import connection

    from examples.notes.models import Note
    from skeleton.tenancy.context import system_context

    # Without rows the planner may prefer reading the empty table, or another index of the same
    # cost followed by a sort: the sequential scan and the sort are turned off, so the plan says
    # only that the index serves this order (a plan that still needs a sort keeps its Sort node).
    # The volume measurement is in docs/testing-evidence.md.
    with connection.cursor() as cursor:
        cursor.execute("SET enable_seqscan = off")
        cursor.execute("SET enable_sort = off")
    try:
        with system_context(reason="test:list-index", organization_id=uuid4()):
            plan = Note.objects.order_by("created_at", "sysid")[:25].explain()
    finally:
        with connection.cursor() as cursor:
            cursor.execute("RESET enable_seqscan")
            cursor.execute("RESET enable_sort")
    assert f"{TABLE}_sk_list" in plan
    assert "Sort" not in plan


def test_missing_listing_index_fails_the_schema_check(pristine):
    _owner_execute(f"DROP INDEX skeleton.{TABLE}_sk_list")
    assert any(f"{TABLE}: listing index missing" in error for error in check_deployed_schema())


def test_listing_index_of_another_shape_fails_the_schema_check(pristine):
    _owner_execute(f"DROP INDEX skeleton.{TABLE}_sk_list")
    _owner_execute(f"CREATE INDEX {TABLE}_sk_list ON skeleton.{TABLE} (organization_id, created_at)")
    assert any(f"{TABLE}: listing index missing or different" in error for error in check_deployed_schema())


def test_listing_index_on_a_table_that_is_not_exposed_fails_the_schema_check(pristine):
    table = "example_notes_notecategory"
    _owner_execute(f"CREATE INDEX {table}_sk_list ON skeleton.{table} (created_at, sysid) WHERE deleted_at IS NULL")
    assert any(f"{table}: listing index present" in error for error in check_deployed_schema())
