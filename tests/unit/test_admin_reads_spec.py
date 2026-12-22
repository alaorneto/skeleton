"""Unit checks for TableSpec.admin_reads (#1083) and skeleton.E058."""

import pytest
from django.db import models
from django.test.utils import isolate_apps

from skeleton.common.models import OrganizationRecord, SecuredRecord
from skeleton.system import registry
from skeleton.system.checks import record_contract_checks


@isolate_apps("skeleton.system.apps.SystemConfig")  # The model must not stay for the tests that come next.
def test_table_spec_admin_reads_defaults_true_and_rejects_non_bool():
    class Dummy(SecuredRecord):
        class Meta(SecuredRecord.Meta):
            app_label = "sk_system"

    spec = registry.TableSpec(model=Dummy, description="x", expose_api=True)
    assert spec.admin_reads is True

    restricted = registry.TableSpec(model=Dummy, description="x", expose_api=True, admin_reads=False)
    assert restricted.admin_reads is False

    with pytest.raises(TypeError, match="admin_reads"):
        registry.TableSpec(model=Dummy, description="x", expose_api=True, admin_reads=0)  # type: ignore[arg-type]


def test_check_e058_allows_exposed_secured_and_refuses_non_container(monkeypatch):
    with isolate_apps("skeleton.system.apps.SystemConfig") as isolated:

        class Container(SecuredRecord):
            title = models.CharField(max_length=50)

            class Meta(SecuredRecord.Meta):
                app_label = "sk_system"

        class Unexposed(SecuredRecord):
            title = models.CharField(max_length=50)

            class Meta(SecuredRecord.Meta):
                app_label = "sk_system"

        class Child(OrganizationRecord):
            container = models.ForeignKey(Container, on_delete=models.PROTECT)
            immutable_fields = ("container_id",)

            class Meta(OrganizationRecord.Meta):
                app_label = "sk_system"

        monkeypatch.setitem(
            registry._registry,
            Container._meta.label_lower,
            registry.TableSpec(
                model=Container,
                description="container",
                read_fields=("title",),
                write_fields=("title",),
                expose_api=True,
                admin_reads=False,
            ),
        )
        monkeypatch.setitem(
            registry._registry,
            Unexposed._meta.label_lower,
            registry.TableSpec(
                model=Unexposed,
                description="unexposed",
                read_fields=("title",),
                expose_api=False,
                admin_reads=False,
            ),
        )
        monkeypatch.setitem(
            registry._registry,
            Child._meta.label_lower,
            registry.TableSpec(
                model=Child,
                description="child",
                read_fields=("container",),
                expose_api=False,
                access_parent="container",
                admin_reads=False,
            ),
        )

        e058 = [error for error in record_contract_checks(apps_registry=isolated) if error.id == "skeleton.E058"]

    messages = {error.msg for error in e058}
    assert len(e058) == 2
    assert any("Unexposed" in msg for msg in messages)
    assert any("Child" in msg for msg in messages)
    assert not any("Container" in msg for msg in messages)
