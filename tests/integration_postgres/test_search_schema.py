"""The deployed-schema check pins the search infrastructure (#180)."""

import pytest

from skeleton.system.checks import check_deployed_schema
from tools.integration_database import disposable_database_pair

pytestmark = pytest.mark.needs_example_app


def _owner_execute(statement):
    import psycopg

    pair = disposable_database_pair()
    with psycopg.connect(pair.owner, autocommit=True) as owner:
        owner.execute(statement)


@pytest.fixture
def pristine(skeleton_db):
    from django.db import connection

    assert connection.vendor == "postgresql"
    assert check_deployed_schema() == []


def test_missing_search_index_fails_the_schema_check(pristine):
    _owner_execute("DROP INDEX skeleton.example_notes_note_sk_search")
    assert any("example_notes_note: search index" in error for error in check_deployed_schema())


def test_missing_unaccent_function_fails_the_schema_check(pristine):
    _owner_execute("DROP FUNCTION skeleton.immutable_unaccent(text) CASCADE")
    assert any("immutable_unaccent" in error for error in check_deployed_schema())


def test_fragment_search_schema_warning_and_mismatch(pristine):
    from skeleton.system.search import search_problems

    _owner_execute("DROP INDEX skeleton.example_notes_note_sk_fragment")
    from uuid import uuid4

    from skeleton.system.registry import get_spec
    from skeleton.system.search import apply_search
    from skeleton.tenancy.context import system_context

    spec = get_spec("example_notes.note")
    with system_context(reason="fixture:search-fallback", organization_id=uuid4()):
        rows = apply_search(spec.model.objects.all(), spec, "contr")
        sql, _ = rows.query.sql_with_params()
        assert "LIKE" not in sql and "to_tsvector" in sql
        assert not list(rows)
    errors, warnings = search_problems()
    assert not errors and any("InstallSearchFragmentIndex" in w for w in warnings)
    _owner_execute("CREATE INDEX example_notes_note_sk_fragment ON skeleton.example_notes_note (title)")
    assert any("fragment index" in error for error in check_deployed_schema())


def test_pg_trgm_required_by_migration_and_check(pristine):
    from importlib import import_module
    from types import SimpleNamespace

    from django.db import connection

    migration = import_module("skeleton.system.migrations.0025_require_pg_trgm")

    def absent(execute, sql, params, many, context):
        # Simula uma base sem a extensão sem removê-la nem invalidar os GIN de outras tabelas.
        return execute(sql.replace("extname = 'pg_trgm'", "extname = 'missing_for_test'"), params, many, context)

    with connection.execute_wrapper(absent):
        with pytest.raises(RuntimeError, match="pg_trgm.*bootstrap.sql"):
            migration.require_pg_trgm(None, SimpleNamespace(connection=connection))
        assert any("pg_trgm is required" in error for error in check_deployed_schema())
