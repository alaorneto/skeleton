"""Concurrency and query-count guarantees for soft delete vs child creation (D1 / #878).

Runs on PostgreSQL with the runtime role.
"""

from __future__ import annotations

import threading

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext

from skeleton.access.models import AccessGroup, GroupRole, Role
from skeleton.accounts.services import bootstrap_identity
from skeleton.common.exceptions import LiveReferencesExist
from skeleton.tenancy.context import tenant_context

pytestmark = pytest.mark.usefixtures("skeleton_db")


@pytest.fixture
def org():
    owner, organization = bootstrap_identity(
        email="sd-race@example.test",
        organization="sd-race-org",
        name="SD Race",
        password="SoftDelete-Race-Password!878",
    )
    return owner, organization


def test_parent_delete_and_child_insert_never_leave_live_child_under_tombstone(org):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-setup"):
        role = Role(organization=organization, code="sd-role", name="SD Role")
        role.save()

    for round_index in range(25):
        with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-round"):
            group = AccessGroup(organization=organization, code=f"grp-{round_index}", name=f"Group {round_index}")
            group.save()
        barrier = threading.Barrier(2)
        results: dict[str, str] = {}

        def delete_parent(group_id=group.pk, sync=barrier, out=results) -> None:
            try:
                sync.wait(timeout=5)
                with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-del"):
                    row = AccessGroup.objects.get(pk=group_id)
                    row.delete()
                out["delete"] = "deleted"
            except LiveReferencesExist:
                out["delete"] = "blocked"
            finally:
                connections.close_all()

        def insert_child(group_id=group.pk, role_id=role.pk, sync=barrier, out=results) -> None:
            try:
                sync.wait(timeout=5)
                with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-ins"):
                    GroupRole(organization=organization, group_id=group_id, role_id=role_id).save()
                out["insert"] = "inserted"
            except ValidationError:
                out["insert"] = "refused"
            finally:
                connections.close_all()

        t1 = threading.Thread(target=delete_parent)
        t2 = threading.Thread(target=insert_child)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        assert set(results) == {"delete", "insert"}, results
        assert not (results["delete"] == "deleted" and results["insert"] == "inserted")
        with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-verify"):
            parent_deleted = AccessGroup.all_objects.get(pk=group.pk).deleted_at is not None
            child_live = GroupRole.objects.filter(group_id=group.pk).exists()
            assert not (parent_deleted and child_live)


def test_soft_delete_checks_live_references_only_once(org):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-queries"):
        group = AccessGroup(organization=organization, code="single-check", name="Single Check")
        group.save()
        with CaptureQueriesContext(connection) as captured:
            group.delete()
    group_role_checks = [q["sql"] for q in captured if "sk_access_grouprole" in q["sql"]]
    assert len(group_role_checks) == 1


def test_multi_parent_saves_lock_deterministically_without_deadlock(org):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-multi"):
        group = AccessGroup(organization=organization, code="multi-parent", name="Multi Parent Group")
        group.save()
        role1 = Role(organization=organization, code="multi-r1", name="R1")
        role1.save()
        role2 = Role(organization=organization, code="multi-r2", name="R2")
        role2.save()

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def save_link(role_id) -> None:
        try:
            barrier.wait(timeout=5)
            with tenant_context(organization_id=organization.pk, actor=owner, source="test:sd-multi-run"):
                GroupRole(organization=organization, group_id=group.pk, role_id=role_id).save()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connections.close_all()

    t1 = threading.Thread(target=save_link, args=(role1.pk,))
    t2 = threading.Thread(target=save_link, args=(role2.pk,))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert errors == []
