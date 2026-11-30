"""Quotas (#398, #1034): the packages' storage allowance, daily snapshots and limits on registered metrics.

Runs on PostgreSQL with the runtime role, with billing on. Storage and members come from the
packages (``make_package``); these prices sell no extra member or MB, so the allowance refuses
(the extras are ``test_billing_extras.py``, #1037).
"""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.common.exceptions import QuotaLimitExceeded
from skeleton.system import product_packages
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 92  # 100 bytes


@pytest.fixture
def billing(skeleton_db, settings, monkeypatch):
    key = "example_notes.note"
    with table_spec_override(key, attachments=AttachmentPolicy(max_bytes=1000, types=("image/png",))):
        settings.SKELETON_FILES_ORG_QUOTA_BYTES = 10_000
        settings.SKELETON_BILLING_FREE_MONTHS = 0
        scenario = build_service_scenario(Note, slug="billing-quota")
        settings.SKELETON_BILLING_ENABLED = True
        monkeypatch.setattr(engine, "clock", lambda: MAR1)
        packages = {
            "block": make_package("bloco", price=1000, storage_bytes=150),
            "members": make_package("membros", price=1000, members=4),
            "seats": make_package("assento", kind="addon", price=100, members=1),
        }
        yield scenario, packages


def subscribe(organization, bundle):
    from skeleton.tenancy.models import Organization

    with system_context(reason="test:quota-subscribe", organization_id=organization.pk):
        product_packages.change_base(Organization.objects.get(pk=organization.pk), bundle, now=MAR1)
        engine.settle_invoice(engine.current_subscription().invoices.get(), now=MAR1)


def upload(scenario, organization, note):
    client = support.login(scenario.member, password=scenario.password)
    target = reverse(
        "api:attachments",
        kwargs={"organization_id": organization.pk, "table_key": "example_notes.note", "sysid": note.pk},
    )
    return client.post(
        target, {"file": SimpleUploadedFile("f.png", PNG)}, HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
    )


def test_the_package_allowance_refuses_above_it_and_the_platform_override_wins(billing):
    from skeleton.files.models import StorageQuota

    scenario, packages = billing
    subscribe(scenario.a, packages["block"])
    note = scenario.create(scenario.a, code="Q-1", title="Q")
    assert upload(scenario, scenario.a, note).status_code == 201
    refused = upload(scenario, scenario.a, note)
    assert (refused.status_code, refused.json()["code"]) == (409, "quota_exceeded")
    with system_context(reason="test:quota-override"):
        StorageQuota(quota_organization=scenario.a, quota_bytes=None).save()
    assert upload(scenario, scenario.a, note).status_code == 201


def test_storage_above_the_allowance_without_a_mb_price_is_never_billed(billing):
    from skeleton.billing.models import UsageSnapshot

    scenario, packages = billing
    subscribe(scenario.a, packages["block"])
    with system_context(reason="test:quota-snapshot", organization_id=scenario.a.pk):
        UsageSnapshot(organization=scenario.a, day=date(2026, 3, 20), bytes_used=9000).save()
        invoice = engine.renew_due(now=APR1)
        assert [line.kind for line in invoice.lines.all()] == ["subscription"] and invoice.total == 1000


def test_snapshots_are_per_organization_and_expire(billing, settings):
    from skeleton.billing.models import UsageSnapshot
    from skeleton.billing.quota import purge_snapshots, snapshot_usage

    scenario, _ = billing
    note = scenario.create(scenario.a, code="Q-3", title="Q")
    assert upload(scenario, scenario.a, note).status_code == 201
    with system_context(reason="test:quota-b", organization_id=scenario.b.pk):
        assert snapshot_usage(now=MAR1).bytes_used == 0  # A's attachment is not B's usage.
    settings.SKELETON_BILLING_USAGE_RETENTION_DAYS = 31
    with system_context(reason="test:quota-a", organization_id=scenario.a.pk):
        UsageSnapshot(organization=scenario.a, day=date(2026, 1, 1), bytes_used=1).save()
        snapshot_usage(now=MAR1)
        assert purge_snapshots(now=MAR1) == 1
        assert list(UsageSnapshot.objects.values_list("day", flat=True)) == [date(2026, 3, 1)]


def test_member_limit_counts_the_base_package_and_the_addons(billing):
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership, update_membership
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.models import Membership, Organization

    scenario, packages = billing
    subscribe(scenario.a, packages["members"])  # A has 3 members: admin, member, denied.
    with system_context(reason="test:quota-people"):
        extra = [
            create_identity(email=f"extra{n}@billing-quota.example.test", password=scenario.password) for n in range(3)
        ]
    with system_context(reason="test:quota-members", organization_id=scenario.a.pk):
        role = Role.objects.get(code="member")
        provision_membership(organization=scenario.a, user=extra[0], role=role)
        with pytest.raises(QuotaLimitExceeded) as refused:
            provision_membership(organization=scenario.a, user=extra[1], role=role)
        assert refused.value.limit == 4
        product_packages.add_addon(Organization.objects.get(pk=scenario.a.pk), packages["seats"], now=MAR1)
        provision_membership(organization=scenario.a, user=extra[1], role=role)  # One more seat.
        membership = Membership.objects.get(user=scenario.denied)
    with scenario.acting(scenario.admin_a) as admin:
        membership = update_membership(membership, user=admin, data={"is_active": False})
    with system_context(reason="test:quota-members-2", organization_id=scenario.a.pk):
        provision_membership(organization=scenario.a, user=extra[2], role=role)  # The freed seat.
    with scenario.acting(scenario.admin_a) as admin:
        with pytest.raises(QuotaLimitExceeded):
            update_membership(Membership.objects.get(pk=membership.pk), user=admin, data={"is_active": True})
    with system_context(reason="test:quota-members-b", organization_id=scenario.b.pk):
        provision_membership(organization=scenario.b, user=extra[0], role=Role.objects.get(code="member"))


def test_the_instance_default_adds_to_the_package(billing, settings):
    from skeleton.system.limits import limit_status

    scenario, packages = billing
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = 1
    with system_context(reason="test:quota-default", organization_id=scenario.a.pk):
        assert limit_status("members").limit == 1  # No package: only the instance default.
    subscribe(scenario.a, packages["members"])
    with system_context(reason="test:quota-default-plan", organization_id=scenario.a.pk):
        status = limit_status("members")
        assert (status.limit, status.base) == (5, 1)  # The default plus the package's 4 (#695, #1032).
        # The price never limits (#1034): the packages are the only contribution.
        assert [(item.source, item.amount) for item in status.contributions] == [("packages", 4)]


def test_an_app_metric_is_checked_by_the_billing_quota(billing):
    from skeleton.billing import quota
    from skeleton.service_api.internal_errors import classify
    from skeleton.system.limits import set_limit_override
    from skeleton.tenancy.context import request_context
    from skeleton.testing.billing import _platform_actor

    scenario, _ = billing
    counter = lambda organization_id: Note.objects.count()  # noqa: E731
    quota.register_quota_metric("example_notes.notes", counter)
    try:
        platform = _platform_actor()
        with request_context(actor=platform, request_id=uuid4(), source="test:quota-app-limit"):
            set_limit_override(
                actor=platform,
                organization=scenario.a,
                metric="example_notes.notes",
                mode="fixed",
                value=1,
                reason="Teste",
            )
        with system_context(reason="test:quota-app", organization_id=scenario.a.pk):
            quota.check_quota("example_notes.notes")
            Note(organization=scenario.a, owner=scenario.member, code="N-1", title="One").save()
            with pytest.raises(QuotaLimitExceeded) as refused:
                quota.check_quota("example_notes.notes")
            assert classify(refused.value).code == "quota_exceeded"
            with pytest.raises(ValueError):
                quota.check_quota("example_notes.unknown")
    finally:
        from skeleton.common import limits

        limits._metrics.pop("example_notes.notes", None)
