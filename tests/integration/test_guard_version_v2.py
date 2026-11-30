"""guard_version=2: immutable created_at/created_by, gen_random_uuid() audit PKs, W052 (#880)."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from skeleton.access.models import Role
from skeleton.accounts.models import User
from skeleton.audit.models import AuditEvent
from skeleton.common.migration_operations import UpgradeRecordGuards
from skeleton.jobs.models import Job
from skeleton.system.checks import Capture, check_deployed_schema, frozen_operations, guard_version_checks
from skeleton.tenancy.context import system_context
from skeleton.tenancy.services import create_organization

pytestmark = pytest.mark.usefixtures("skeleton_db")


def _owner(email: str) -> User:
    with system_context(reason="test:guard-v2-owner"):
        return User.objects.create_user(email=email, password="StrongPassword123!")


def test_guard_v2_blocks_direct_sql_mutation_of_created_at_and_created_by():
    org = create_organization(name="Guard Org", slug="guard-org", owner=_owner("guard-owner@example.com"))
    with system_context(reason="test:guard-v2", organization_id=org.pk):
        role = Role.objects.create(organization=org, code="auditor-v2", name="Auditor v2")
        past = timezone.now() - timedelta(days=365)
        with pytest.raises(DatabaseError, match="immutable record identity"):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE skeleton.sk_access_role SET created_at = %s, revision = revision + 1 WHERE sysid = %s",
                        [past, role.pk],
                    )
        with pytest.raises(DatabaseError, match="immutable record identity"):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE skeleton.sk_access_role SET created_by = %s, revision = revision + 1 WHERE sysid = %s",
                        [uuid.uuid4(), role.pk],
                    )

        # Audit event emitted on creation uses PostgreSQL gen_random_uuid() -> UUID version 4.
        events = list(AuditEvent.objects.filter(record_sysid=role.pk, model_label="sk_access.role"))
        assert events
        assert all(event.sysid.version == 4 for event in events)


def test_guard_v2_blocks_created_at_mutation_on_operational_table():
    org = create_organization(name="Guard Op Org", slug="guard-op-org", owner=_owner("guard-op-owner@example.com"))
    with system_context(reason="test:guard-v2-op", organization_id=org.pk):
        job = Job.objects.create(
            job_organization=org,
            job_type="system.ping",
            payload={},
            run_after=timezone.now(),
        )
        past = timezone.now() - timedelta(days=30)
        with pytest.raises(DatabaseError, match="immutable record identity"):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE skeleton.sk_jobs_job SET created_at = %s WHERE sysid = %s",
                        [past, job.pk],
                    )


def test_deployed_schema_and_guard_version_check(monkeypatch):
    assert check_deployed_schema() == []
    assert guard_version_checks() == []

    # Simulate an older frozen infrastructure (guard_version=1): W052 is emitted.
    ops, technical, lifecycle = frozen_operations(from_migrations=True)
    downgraded = dict(ops)
    downgraded["sk_access.role"] = ops["sk_access.role"].with_guard_version(1)
    monkeypatch.setattr(
        "skeleton.system.checks.extensions._frozen_operations",
        lambda *, from_migrations=False: (downgraded, technical, lifecycle),
    )
    warnings = guard_version_checks()
    assert [w.id for w in warnings] == ["skeleton.W052"]
    assert "sk_access.Role" in warnings[0].msg


def test_upgrade_record_guards_backwards_reinstalls_v1():
    operation = UpgradeRecordGuards(
        app_label="sk_access",
        models=[("Role", ("sk_audit", "0002_record_infrastructure"))],
        guard_version=2,
    )
    operation.allow_migrate_model = lambda alias, model: True
    from django.db.migrations.loader import MigrationLoader

    # The model as that migration saw it: later columns (#1059) are not in the frozen 0002 specification.
    historical = (
        MigrationLoader(connection)
        .project_state(("sk_access", "0002_upgrade_record_guards_v2"))
        .apps.get_model("sk_access", "Role")
    )
    state = SimpleNamespace(apps=SimpleNamespace(get_model=lambda app, name: historical))
    forwards, backwards = Capture(connection), Capture(connection)
    operation.database_forwards("sk_access", forwards, state, state)
    operation.database_backwards("sk_access", backwards, state, state)
    assert any("gen_random_uuid()" in stmt for stmt in forwards.statements)
    assert any('"created_at"' in stmt and '"created_by"' in stmt for stmt in forwards.statements)
    assert any("md5(random()::text" in stmt for stmt in backwards.statements)
    assert not any('"created_by"' in stmt and "immutable record identity" in stmt for stmt in backwards.statements)
