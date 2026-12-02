"""The organization's cap on the billed excess of members and storage (#1086), PostgreSQL with the runtime role.

``assentos``: 3 members included, each member above at 15,00. ``bytes``: 150 bytes included, each MB
above at 0,01. Organization A starts with 3 members.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.common.exceptions import ConcurrentUpdate, QuotaLimitExceeded
from skeleton.system import product_packages
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 92  # 100 bytes


@pytest.fixture
def capped(skeleton_db, settings, monkeypatch):
    key = "example_notes.note"
    with table_spec_override(key, attachments=AttachmentPolicy(max_bytes=1000, types=("image/png",))):
        settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
        settings.SKELETON_BILLING_FREE_MONTHS = 0
        settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
        scenario = build_service_scenario(Note, slug="overage-cap")
        settings.SKELETON_BILLING_ENABLED = True
        monkeypatch.setattr(engine, "clock", lambda: MAR1)
        packages = {
            "seats": make_package("assentos", price=1000, members=3, extra_member=1500),
            "bytes": make_package("bytes", price=1000, storage_bytes=150, extra_mb_micros=1_000_000),
        }
        yield scenario, packages


def in_org(organization):
    return system_context(reason="test:overage-cap", organization_id=organization.pk)


def subscribe(org, bundle):
    from skeleton.tenancy.models import Organization

    with in_org(org):
        product_packages.change_base(Organization.all_objects.get(pk=org.pk), bundle, now=MAR1)
        for invoice in engine.current_subscription().invoices.filter(status="open"):
            engine.settle_invoice(invoice, now=MAR1)
        return engine.current_subscription()


def set_cap(org, *, members=None, storage_mb=None):
    with in_org(org):
        subscription = engine.current_subscription()
        return engine.set_overage_cap(members=members, storage_mb=storage_mb, expected_revision=subscription.revision)


def people(scenario, count):
    from skeleton.accounts.services import create_identity

    with system_context(reason="test:overage-cap-people"):
        return [
            create_identity(email=f"cap{n}-{uuid4().hex[:6]}@overage-cap.example.test", password=scenario.password)
            for n in range(count)
        ]


def admit(org, user):
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership

    with in_org(org):
        provision_membership(organization=org, user=user, role=Role.objects.get(code="member"))


def upload(scenario, org, note):
    client = support.login(scenario.member, password=scenario.password)
    target = reverse(
        "api:attachments", kwargs={"organization_id": org.pk, "table_key": "example_notes.note", "sysid": note.pk}
    )
    return client.post(
        target, {"file": SimpleUploadedFile("f.png", PNG)}, HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
    )


def test_the_members_cap_stops_the_billed_excess(capped):
    from skeleton.system.limits import limit_status

    scenario, packages = capped
    extra = people(scenario, 4)
    subscribe(scenario.a, packages["seats"])
    subscribe(scenario.b, packages["seats"])
    set_cap(scenario.a, members=1)
    admit(scenario.a, extra[0])  # 4 = 3 included + 1 of the cap.
    with pytest.raises(QuotaLimitExceeded) as refused:
        admit(scenario.a, extra[1])
    assert refused.value.capped and "teto de usuários adicionais" in str(refused.value)
    with in_org(scenario.a):
        assert limit_status("members").limit == 4
    # B set no cap: its excess is billed without a limit (A/B).
    admit(scenario.b, extra[2])
    admit(scenario.b, extra[3])
    # No cap again: back to billed without limit.
    set_cap(scenario.a, members=None)
    admit(scenario.a, extra[1])


def test_a_cap_below_the_use_removes_nothing(capped):
    from skeleton.system.limits import count_members

    scenario, packages = capped
    extra = people(scenario, 3)
    subscribe(scenario.a, packages["seats"])
    admit(scenario.a, extra[0])
    admit(scenario.a, extra[1])  # 5 members, 2 above the allowance.
    set_cap(scenario.a, members=0)
    with in_org(scenario.a):
        assert count_members(scenario.a.pk) == 5
    with pytest.raises(QuotaLimitExceeded):
        admit(scenario.a, extra[2])


def test_the_storage_cap_stops_the_billed_excess_and_the_platform_quota_still_wins(capped):
    from skeleton.files.models import StorageQuota
    from skeleton.files.quota import quota_for

    scenario, packages = capped
    subscribe(scenario.a, packages["bytes"])
    note = scenario.create(scenario.a, code="C-1", title="C")
    set_cap(scenario.a, storage_mb=0)
    assert upload(scenario, scenario.a, note).status_code == 201  # 100 of 150 bytes.
    refused = upload(scenario, scenario.a, note)
    assert refused.status_code == 409 and refused.json()["code"] == "quota_exceeded"
    assert "teto de espaço adicional" in refused.content.decode()
    set_cap(scenario.a, storage_mb=1)
    with in_org(scenario.a):
        assert quota_for(scenario.a.pk) == (150 + 1_048_576, False)
    assert upload(scenario, scenario.a, note).status_code == 201
    with system_context(reason="test:overage-cap-quota"):
        StorageQuota(quota_organization=scenario.a, quota_bytes=150).save()
    with in_org(scenario.a):
        assert quota_for(scenario.a.pk) == (150, True)  # The platform's quota wins over the cap.


def test_the_cap_uses_the_subscription_revision(capped):
    scenario, packages = capped
    subscribe(scenario.a, packages["seats"])
    with in_org(scenario.a):
        subscription = engine.current_subscription()
        stale = subscription.revision
        engine.set_overage_cap(members=2, storage_mb=None, expected_revision=stale)
        with pytest.raises(ConcurrentUpdate):
            engine.set_overage_cap(members=3, storage_mb=None, expected_revision=stale)
        fresh = engine.current_subscription()
        assert fresh.members_overage_cap == 2
        # The same caps again write nothing.
        engine.set_overage_cap(members=2, storage_mb=None, expected_revision=fresh.revision)
        assert engine.current_subscription().revision == fresh.revision
        with pytest.raises(Exception, match="número inteiro"):
            engine.set_overage_cap(members=-1, storage_mb=None, expected_revision=fresh.revision)


def test_in_the_free_month_the_allowance_still_stops_whatever_the_cap(capped, settings):
    scenario, packages = capped
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    from skeleton.tenancy.models import Organization

    with in_org(scenario.a):
        product_packages.change_base(Organization.all_objects.get(pk=scenario.a.pk), packages["seats"], now=MAR1)
        subscription = engine.current_subscription()
        assert subscription.status == "trialing"
        engine.set_overage_cap(members=5, storage_mb=None, expected_revision=subscription.revision)
    with pytest.raises(QuotaLimitExceeded) as refused:
        admit(scenario.a, people(scenario, 1)[0])
    assert not refused.value.capped  # The allowance refused, not the cap.
