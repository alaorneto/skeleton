"""Persistence guards: RecordQuerySet.update pk pinning, OperationalRecord force_update, seal_record and deferred revision (D2 / #879).

Runs on PostgreSQL with the runtime role.
"""

from __future__ import annotations

import threading

import pytest
from django.db import connections

from skeleton.access.models import AccessGroup
from skeleton.accounts.services import bootstrap_identity
from skeleton.common.exceptions import ConcurrentUpdate, RecordSealed
from skeleton.files.models import StorageUsage
from skeleton.records.sealing import seal_record, verify_seal
from skeleton.tenancy.context import system_context, tenant_context

pytestmark = pytest.mark.usefixtures("skeleton_db")


@pytest.fixture
def org():
    owner, organization = bootstrap_identity(
        email="d2-guards@example.test",
        organization="d2-guards-org",
        name="D2 Guards",
        password="Persistence-Guards-Password!879",
    )
    return owner, organization


def test_queryset_update_only_updates_locked_and_validated_pks(org, monkeypatch):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:d2-setup"):
        matching = AccessGroup(organization=organization, code="m1", name="alpha")
        matching.save()
        phantom = AccessGroup(organization=organization, code="p1", name="other")
        phantom.save()

    entered = threading.Event()
    proceed = threading.Event()
    orig_full_clean = AccessGroup.full_clean

    def pausing_clean(self, *args, **kwargs):
        orig_full_clean(self, *args, **kwargs)
        if self.pk == matching.pk:
            entered.set()
            proceed.wait(timeout=5)

    monkeypatch.setattr(AccessGroup, "full_clean", pausing_clean)
    updated_count: list[int] = []

    def updater() -> None:
        try:
            with tenant_context(organization_id=organization.pk, actor=owner, source="test:d2-update"):
                updated_count.append(AccessGroup.objects.filter(name="alpha").update(name="beta"))
        finally:
            connections.close_all()

    t = threading.Thread(target=updater)
    t.start()
    assert entered.wait(timeout=5)
    # Concurrently mutate phantom so it now matches name="alpha" AFTER select_for_update() already ran.
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:d2-phantom"):
        row = AccessGroup.objects.get(pk=phantom.pk)
        row.name = "alpha"
        row.save(update_fields={"name"})
    proceed.set()
    t.join(timeout=15)

    assert updated_count == [1]
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:d2-check"):
        assert AccessGroup.objects.get(pk=matching.pk).name == "beta"
        assert AccessGroup.objects.get(pk=phantom.pk).name == "alpha"


def test_operational_record_save_does_not_resurrect_purged_row(org):
    _, organization = org
    with system_context(reason="test:d2-op", organization_id=organization.pk):
        usage = StorageUsage(organization=organization, bytes_used=10)
        usage.save()
        loaded = StorageUsage.all_objects.get(pk=usage.pk)
        StorageUsage.all_objects.filter(pk=usage.pk).delete()
        loaded.bytes_used = 20
        with pytest.raises(ConcurrentUpdate):
            loaded.save(update_fields={"bytes_used"})
        assert not StorageUsage.all_objects.filter(pk=usage.pk).exists()


def test_deferred_revision_refuses_save(org):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:d2-defer"):
        group = AccessGroup(organization=organization, code="def1", name="Deferred")
        group.save()
        deferred = AccessGroup.objects.defer("revision").get(pk=group.pk)
        deferred.name = "Changed"
        with pytest.raises(ConcurrentUpdate):
            deferred.save(update_fields={"name"})


@pytest.mark.needs_example_app
def test_queryset_update_on_sealed_record_and_seal_record_callable_extra(owner_schema_editor):
    from skeleton.testing.service_api import acting_as, build_service_scenario
    from tests.integration.derived_support import child, derived_tables

    with derived_tables(owner_schema_editor, sealable=True) as tables:
        scenario = build_service_scenario(tables.workspace, slug="d2seal")
        ws = scenario.create(scenario.a, owner=scenario.admin_a, visibility="organization", title="WS")
        item = child(tables.item, scenario.a, workspace=ws, title="Initial")

        with acting_as(scenario.admin_a, scenario.a):
            with pytest.raises(TypeError):
                seal_record(item, user=scenario.admin_a, expected_revision=True)  # type: ignore[arg-type]

            observed_titles: list[str] = []

            def build_extra(locked_row):
                observed_titles.append(locked_row.title)
                return {"locked_title": locked_row.title}

            sealed = seal_record(item, user=scenario.admin_a, expected_revision=item.revision, extra=build_extra)
            assert observed_titles == ["Initial"]
            assert verify_seal(sealed, extra=lambda row: {"locked_title": row.title}) is True
            with pytest.raises(RecordSealed):
                tables.item.objects.filter(pk=sealed.pk).update(title="Tampered")
