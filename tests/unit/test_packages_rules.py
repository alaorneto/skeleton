"""The allowance and the apps of an organization's packages (#1032), without a database.

The base package decides whether there is an allowance at all; add-ons only add to it. The
apps are the union of every package in force, never a library.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from skeleton.common import packages as hooks
from skeleton.system import product_packages
from skeleton.system.product_packages import (
    Packages,
    included_members,
    included_storage_bytes,
    package_apps,
)


def bundle(*, apps=(), members=None, storage=None):
    return SimpleNamespace(pk=uuid4(), apps=list(apps), included_members=members, included_storage_bytes=storage)


def test_without_a_base_package_nothing_is_included():
    addon = bundle(members=2, storage=512)
    assert included_members(Packages()) is None
    assert included_members(Packages(addons=(addon,))) is None
    assert included_storage_bytes(Packages(addons=(addon,))) is None


def test_a_base_package_without_an_allowance_does_not_limit_and_add_ons_do_not_create_one():
    base = bundle()
    assert included_members(Packages(base=base, addons=(bundle(members=2),))) is None
    assert included_storage_bytes(Packages(base=base, addons=(bundle(storage=1),))) is None


def test_the_allowance_is_the_base_package_plus_each_add_on():
    mb = product_packages.MB
    base = bundle(members=5, storage=1024 * mb)
    reports = bundle(members=2, storage=512 * mb)
    apps_only = bundle(apps=("acme_reports",))
    assert included_members(Packages(base=base)) == 5
    assert included_members(Packages(base=base, addons=(reports, apps_only))) == 7
    assert included_storage_bytes(Packages(base=base, addons=(reports, apps_only))) == 1_610_612_736
    assert included_members(Packages(base=bundle(members=0), addons=(reports,))) == 2


def test_package_apps_are_the_union_without_libraries(monkeypatch):
    monkeypatch.setattr(product_packages, "is_library", lambda label: label == "acme_library")
    base = bundle(apps=("acme_crm", "acme_library"))
    addon = bundle(apps=("acme_crm", "acme_reports"))
    assert package_apps(Packages()) == set()
    assert package_apps(Packages(base=base)) == {"acme_crm"}
    assert package_apps(Packages(base=base, addons=(addon,))) == {"acme_crm", "acme_reports"}
    assert package_apps(Packages(addons=(addon,))) == {"acme_crm", "acme_reports"}


class Policy:
    def change_effective_at(self, organization_id, *, old_bundle_id, new_bundle_id, now):
        return None

    def removal_effective_at(self, organization_id, *, bundle_id, now):
        return None

    def after_change(self, organization_id, change):
        pass

    def gates_apps(self):
        return True


def test_the_policy_registry_is_single_and_overridable():
    registered = hooks.package_policy()  # Billing's (#1034), whatever the settings.
    first, second = Policy(), Policy()
    with hooks.package_policy_override(None):
        assert hooks.package_policy() is None and hooks.gates_apps() is False
        hooks.register_package_policy(first)
        hooks.register_package_policy(first)  # The same one again: no-op.
        with pytest.raises(RuntimeError):
            hooks.register_package_policy(second)
        assert hooks.package_policy() is first and hooks.gates_apps() is True
    assert hooks.package_policy() is registered


def test_billing_registers_a_policy_that_does_nothing_while_billing_is_off(settings):
    from skeleton.billing.package_policy import POLICY

    settings.SKELETON_BILLING_ENABLED = False
    assert hooks.package_policy() is POLICY and hooks.gates_apps() is False
    at = datetime(2026, 12, 20, tzinfo=UTC)
    assert POLICY.change_effective_at(uuid4(), old_bundle_id=None, new_bundle_id=uuid4(), now=at) is None
    assert POLICY.removal_effective_at(uuid4(), bundle_id=uuid4(), now=at) is None
    POLICY.after_change(uuid4(), hooks.PackageChange(hooks.BASE, uuid4(), None, at))  # No context, no write.
    settings.SKELETON_BILLING_ENABLED = True
    assert hooks.gates_apps() is True


def test_a_change_has_a_known_kind():
    at = datetime(2026, 12, 20, tzinfo=UTC)
    change = hooks.PackageChange(hooks.ADDON_ADDED, uuid4(), None, at)
    assert change.applied_schedule is False
    with pytest.raises(ValueError):
        hooks.PackageChange("upgrade", uuid4(), None, at)
