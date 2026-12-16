"""The deployed-schema check pins the infrastructure of the document tables (#1185)."""

import pytest

from skeleton.system.checks import check_deployed_schema
from tools.integration_database import disposable_database_pair

TEMPLATE = "sk_documents_documenttemplate"
PREVIEW = "sk_documents_documentpreview"
TEXT_IMAGE = "sk_documents_documenttemplateimage"  # #1392


def _owner_execute(statement, *identifiers):
    import psycopg
    from psycopg import sql

    pair = disposable_database_pair()
    with psycopg.connect(pair.owner, autocommit=True) as owner:
        owner.execute(sql.SQL(statement).format(*map(sql.Identifier, identifiers)))


@pytest.fixture
def pristine(skeleton_db):
    from django.db import connection

    assert connection.vendor == "postgresql", "TEST_DATABASE_URL must select a real PostgreSQL fixture."
    assert check_deployed_schema() == []


@pytest.mark.parametrize(
    ("table", "triggers"),
    [(TEMPLATE, {"_sk_guard", "_sk_audit"}), (PREVIEW, {"_sk_guard"}), (TEXT_IMAGE, {"_sk_guard", "_sk_audit"})],
)
def test_tenant_policy_rls_and_triggers_are_installed(pristine, table, triggers):
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='skeleton' AND c.relname=%s",
            [table],
        )
        assert cursor.fetchone() == (True, True)
        cursor.execute("SELECT policyname FROM pg_policies WHERE schemaname='skeleton' AND tablename=%s", [table])
        assert "skeleton_tenant" in {row[0] for row in cursor.fetchall()}
        cursor.execute(
            "SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid WHERE c.relname=%s AND NOT tgisinternal",
            [table],
        )
        assert {table + suffix for suffix in triggers} <= {row[0] for row in cursor.fetchall()}


@pytest.mark.parametrize(
    ("table", "kind"),
    [(TEMPLATE, "guard"), (TEMPLATE, "audit"), (PREVIEW, "guard"), (TEXT_IMAGE, "guard"), (TEXT_IMAGE, "audit")],
)
def test_missing_trigger_fails_schema_check(pristine, table, kind):
    _owner_execute("DROP TRIGGER {} ON skeleton.{}", f"{table}_sk_{kind}", table)
    assert any(table in error for error in check_deployed_schema())


@pytest.mark.parametrize("table", [TEMPLATE, PREVIEW, TEXT_IMAGE])
def test_missing_tenant_policy_fails_schema_check(pristine, table):
    _owner_execute("DROP POLICY {} ON skeleton.{}", "skeleton_tenant", table)
    assert any(table in error for error in check_deployed_schema())


def test_a_tenant_without_context_reads_nothing(pristine):
    from skeleton.common.exceptions import MissingTenantContext
    from skeleton.documents.models import DocumentTemplate

    with pytest.raises(MissingTenantContext):
        list(DocumentTemplate.objects.all())
