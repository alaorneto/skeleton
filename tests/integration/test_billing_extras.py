"""Members and MB above the base package's allowance (#1037): admitted while paid, billed by the month's peak.

Runs on PostgreSQL with the runtime role, with billing on. The example is the epic's (#1031): the
base package *Essencial* (99,00/month, 5 members, 1.024 MB, member 15,00, MB 0,0005) and the add-on
*Relatorios* (30,00/month, +2 members, +512 MB). Organization A has 3 members (admin, member, denied).
"""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.billing.extras import MB
from skeleton.common.exceptions import QuotaLimitExceeded
from skeleton.system import product_packages
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import _platform_actor, make_package
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
NOV20 = datetime(2026, 11, 20, tzinfo=UTC)
DEC5 = datetime(2026, 12, 5, tzinfo=UTC)
DEC20 = datetime(2026, 12, 20, tzinfo=UTC)
JAN20 = datetime(2027, 1, 20, tzinfo=UTC)
FEB20 = datetime(2027, 2, 20, tzinfo=UTC)
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
MAR20 = datetime(2026, 3, 20, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 92  # 100 bytes


@pytest.fixture
def extras(skeleton_db, settings, monkeypatch):
    key = "example_notes.note"
    with table_spec_override(key, attachments=AttachmentPolicy(max_bytes=1000, types=("image/png",))):
        settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
        settings.SKELETON_BILLING_FREE_MONTHS = 0
        settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
        scenario = build_service_scenario(Note, slug="billing-extras")
        settings.SKELETON_BILLING_ENABLED = True
        monkeypatch.setattr(engine, "clock", lambda: MAR1)
        packages = {
            "essencial": make_package(
                "essencial", price=9900, members=5, storage_mb=1024, extra_member=1500, extra_mb_micros=50_000
            ),
            "relatorios": make_package("relatorios", kind="addon", price=3000, members=2, storage_mb=512),
            "paid-seats": make_package("assentos", price=1000, members=3, extra_member=1500),
            "fixed-seats": make_package("fixos", price=1000, members=3),
            "paid-bytes": make_package("bytes", price=1000, storage_bytes=150, extra_mb_micros=1_000_000),
            "fixed-bytes": make_package("bloco", price=1000, storage_bytes=150),
        }
        yield scenario, packages


def in_org(organization):
    return system_context(reason="test:billing-extras", organization_id=organization.pk)


def organization(org):
    from skeleton.tenancy.models import Organization

    return Organization.all_objects.get(pk=org.pk)


def subscribe(org, bundle, *, now=MAR1, paid=True):
    """``bundle`` as A's base package; with ``paid`` the first invoice (no free months) is settled."""
    with in_org(org):
        product_packages.change_base(organization(org), bundle, now=now)
        if paid:
            for invoice in engine.current_subscription().invoices.filter(status="open"):
                engine.settle_invoice(invoice, now=now)
        return engine.current_subscription()


def people(scenario, count):
    from skeleton.accounts.services import create_identity

    with system_context(reason="test:billing-extras-people"):
        return [
            create_identity(email=f"extra{n}-{uuid4().hex[:6]}@billing-extras.example.test", password=scenario.password)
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


def snapshot(org, day, *, members, members_included, used_mb, included_mb):
    from skeleton.billing.models import UsageSnapshot

    with in_org(org):
        UsageSnapshot(
            organization_id=org.pk,
            day=day,
            members=members,
            members_included=members_included,
            bytes_used=used_mb * MB,
            storage_included_bytes=None if included_mb is None else included_mb * MB,
        ).save()


def lines(invoice):
    return sorted(
        (line.kind, line.metric, line.description, line.quantity, line.amount) for line in invoice.lines.all()
    )


def test_the_epic_example_bills_the_peak_of_the_month_that_closed(extras, settings):
    from skeleton.billing.extras import peak_excess

    scenario, packages = extras
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    subscribe(scenario.a, packages["essencial"], now=NOV20, paid=False)
    with in_org(scenario.a):
        product_packages.add_addon(organization(scenario.a), packages["relatorios"], now=DEC5)
    # Above the allowance during the free month: never billed.
    snapshot(scenario.a, date(2026, 12, 10), members=12, members_included=7, used_mb=4000, included_mb=1536)
    with in_org(scenario.a):
        first = engine.renew_due(now=DEC20)
        assert first.total == 12900 and {line.kind for line in first.lines.all()} == {"subscription"}
        engine.settle_invoice(first, now=DEC20)
    # The month 20/12-20/01: 9 members over 7 on one day, 2.048 MB over 1.536 on another.
    snapshot(scenario.a, date(2026, 12, 20), members=8, members_included=7, used_mb=1600, included_mb=1536)
    snapshot(scenario.a, date(2027, 1, 2), members=9, members_included=7, used_mb=1700, included_mb=1536)
    snapshot(scenario.a, date(2027, 1, 19), members=7, members_included=7, used_mb=2048, included_mb=1536)
    snapshot(scenario.a, date(2027, 1, 20), members=30, members_included=7, used_mb=9000, included_mb=1536)  # Next.
    # Organization B's snapshots of the same days are B's alone (A/B).
    snapshot(scenario.b, date(2027, 1, 2), members=50, members_included=1, used_mb=90_000, included_mb=1)
    with in_org(scenario.a):
        assert peak_excess(DEC20, JAN20) == (2, 512 * MB)
        second = engine.renew_due(now=JAN20)
        assert lines(second) == [
            ("overage", "members", "Usuários adicionais: 2 acima da franquia (pico do mês)", 2, 3000),
            ("overage", "storage", "Armazenamento adicional: 512 MB × 0,0005 por MB (pico do mês)", 1, 26),
            ("subscription", "", "Essencial", 1, 9900),
            ("subscription", "", "Relatorios", 1, 3000),
        ]
        assert second.total == 15926
        overage = second.lines.get(metric="members")
        assert (overage.period_start, overage.period_end, overage.unit_amount) == (DEC20, JAN20, 1500)
        assert engine.renew_due(now=JAN20) is None  # Once per period: no duplicated lines.
        assert second.lines.filter(kind="overage").count() == 2
    with in_org(scenario.b):
        assert peak_excess(DEC20, JAN20) == (49, 89_999 * MB)


def test_the_daily_snapshot_keeps_members_bytes_and_the_allowance_of_the_day(extras):
    from skeleton.billing.models import UsageSnapshot
    from skeleton.billing.quota import snapshot_usage

    scenario, packages = extras
    subscribe(scenario.a, packages["essencial"])
    with in_org(scenario.a):
        product_packages.add_addon(organization(scenario.a), packages["relatorios"], now=MAR1)
        row = snapshot_usage(now=MAR20)
        assert (row.members, row.members_included, row.storage_included_bytes) == (3, 7, 1536 * MB)
    with in_org(scenario.b):
        row = snapshot_usage(now=MAR20)  # B has no package: nothing exceeds.
        assert (row.members, row.members_included, row.storage_included_bytes) == (2, None, None)
    with in_org(scenario.a):
        assert UsageSnapshot.objects.count() == 1  # A sees only its own snapshot.


def test_a_snapshot_above_the_allowance_is_billed_on_the_next_renewal(extras):
    from skeleton.billing.quota import snapshot_usage

    scenario, packages = extras
    subscribe(scenario.a, packages["paid-bytes"])
    note = scenario.create(scenario.a, code="X-1", title="X")
    assert upload(scenario, scenario.a, note).status_code == 201
    assert upload(scenario, scenario.a, note).status_code == 201  # 200 bytes over 150: billed, not refused.
    with in_org(scenario.a):
        row = snapshot_usage(now=MAR20)
        assert (row.bytes_used, row.storage_included_bytes, row.members_included) == (200, 150, None)
        invoice = engine.renew_due(now=APR1)
        # 50 bytes over are one MB at 0,01.
        assert ("overage", "storage", "Armazenamento adicional: 1 MB × 0,01 por MB (pico do mês)", 1, 1) in lines(
            invoice
        )


def test_members_above_the_allowance_are_admitted_only_while_paid(extras, settings):
    from skeleton.accounts.services import bootstrap_identity
    from skeleton.system.limits import limit_status
    from skeleton.testing.people import FIXTURE_PASSWORD

    scenario, packages = extras
    extra = people(scenario, 3)
    subscribe(scenario.a, packages["paid-seats"])  # 3 members included, A already has 3.
    admit(scenario.a, extra[0])  # The 4th member is billed, not refused.
    with in_org(scenario.a):
        status = limit_status("members")
        assert status.limit is None
        assert [(item.source, item.unlimited) for item in status.contributions] == [
            ("packages", False),
            ("billing", True),
        ]
    root, _ = bootstrap_identity(
        email="root@billing-extras.example.test",
        organization="billing-extras-root",
        name="Root",
        password=FIXTURE_PASSWORD,
    )
    client = support.login(root, password=FIXTURE_PASSWORD)
    page = client.get(reverse("platform:organization-limits", kwargs={"sysid": scenario.a.pk}))
    assert "Cobrança: sem limite: usuários adicionais cobrados" in page.content.decode()
    with in_org(scenario.a):
        engine.cancel(now=MAR1)  # A cancellation scheduled: back to the allowance.
    with pytest.raises(QuotaLimitExceeded):
        admit(scenario.a, extra[1])
    with in_org(scenario.a):
        engine.resume()
    admit(scenario.a, extra[1])
    # Without a member price, the allowance refuses (organization B).
    subscribe(scenario.b, packages["fixed-seats"])
    admit(scenario.b, extra[2])  # B has 2 members: the 3rd fits.
    with pytest.raises(QuotaLimitExceeded):
        admit(scenario.b, people(scenario, 1)[0])


def test_the_free_month_stops_at_the_allowance(extras, settings):
    scenario, packages = extras
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    subscription = subscribe(scenario.a, packages["paid-seats"], paid=False)
    assert subscription.status == "trialing"
    with pytest.raises(QuotaLimitExceeded):
        admit(scenario.a, people(scenario, 1)[0])


def test_a_fixed_limit_of_the_platform_still_caps_the_members(extras):
    from skeleton.system.limits import set_limit_override
    from skeleton.tenancy.context import request_context

    scenario, packages = extras
    extra = people(scenario, 2)
    subscribe(scenario.a, packages["paid-seats"])
    platform = _platform_actor()
    with request_context(actor=platform, request_id=uuid4(), source="test:billing-extras-fixed"):
        set_limit_override(
            actor=platform, organization=scenario.a, metric="members", mode="fixed", value=4, reason="Teto"
        )
    admit(scenario.a, extra[0])
    with pytest.raises(QuotaLimitExceeded) as refused:
        admit(scenario.a, extra[1])
    assert refused.value.limit == 4


def test_uploads_above_the_allowance_follow_the_mb_price_and_the_platform_quota(extras, settings):
    from skeleton.files.models import StorageQuota

    scenario, packages = extras
    subscribe(scenario.a, packages["paid-bytes"])
    note = scenario.create(scenario.a, code="X-2", title="X")
    assert upload(scenario, scenario.a, note).status_code == 201
    assert upload(scenario, scenario.a, note).status_code == 201  # Above 150 bytes: billed.
    with system_context(reason="test:billing-extras-quota"):
        StorageQuota(quota_organization=scenario.a, quota_bytes=250).save()
    refused = upload(scenario, scenario.a, note)  # The platform's quota still caps.
    assert (refused.status_code, refused.json()["code"]) == (409, "quota_exceeded")
    # Without a MB price (organization B), the allowance refuses.
    subscribe(scenario.b, packages["fixed-bytes"])
    other = scenario.create(scenario.b, code="X-3", title="X")
    assert upload(scenario, scenario.b, other).status_code == 201
    refused = upload(scenario, scenario.b, other)
    assert (refused.status_code, refused.json()["code"]) == (409, "quota_exceeded")


def test_uploads_in_the_free_month_stop_at_the_allowance(extras, settings):
    scenario, packages = extras
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    subscribe(scenario.a, packages["paid-bytes"], paid=False)
    note = scenario.create(scenario.a, code="X-4", title="X")
    assert upload(scenario, scenario.a, note).status_code == 201
    refused = upload(scenario, scenario.a, note)
    assert (refused.status_code, refused.json()["code"]) == (409, "quota_exceeded")
