"""Members and GB contracted above the packages' allowance (#1085), on PostgreSQL with the runtime role.

The base package *Essencial* (99,00/month, 5 members, 1.024 MB, member 15,00, MB 0,0005: a GB is
0,51) as in the epic's example. No free month unless a test asks for it; the period of March is
01/03-01/04 (31 days).
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.billing.models import SubscriptionItem
from skeleton.common.exceptions import QuotaLimitExceeded
from skeleton.system import product_packages
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package
from skeleton.testing.service_api import build_service_scenario

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
MAR10 = datetime(2026, 3, 10, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)
APR16 = datetime(2026, 4, 16, tzinfo=UTC)
MAY1 = datetime(2026, 5, 1, tzinfo=UTC)
MB = 1_048_576


@pytest.fixture
def billing(skeleton_db, settings, monkeypatch):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    scenario = build_service_scenario(Note, slug="contracted-allowance")
    settings.SKELETON_BILLING_ENABLED = True
    monkeypatch.setattr(engine, "clock", lambda: MAR1)
    packages = {
        "essencial": make_package(
            "essencial", price=9900, members=5, storage_mb=1024, extra_member=1500, extra_mb_micros=50_000
        ),
        "plus": make_package("plus", price=19900, members=5, storage_mb=1024, extra_member=2000),
        "premium": make_package("premium", price=29900, members=10),
        "fixos": make_package("fixos", price=1000, members=3),
    }
    return scenario, packages


def in_org(organization):
    return system_context(reason="test:contracted-allowance", organization_id=organization.pk)


def organization(org):
    from skeleton.tenancy.models import Organization

    return Organization.all_objects.get(pk=org.pk)


def subscribe(org, bundle, *, now=MAR1, paid=True):
    with in_org(org):
        product_packages.change_base(organization(org), bundle, now=now)
        if paid:
            for invoice in engine.current_subscription().invoices.filter(status="open"):
                engine.settle_invoice(invoice, now=now)
        return engine.current_subscription()


def lines(invoice):
    return sorted((line.kind, line.description, line.quantity, line.amount) for line in invoice.lines.all())


def allowance_items(metric):
    return list(SubscriptionItem.objects.filter(allowance_metric=metric).order_by("created_at"))


def test_contracted_members_and_gb_are_charged_in_advance_and_for_the_month_that_started(billing):
    scenario, packages = billing
    subscribe(scenario.a, packages["essencial"])
    with in_org(scenario.a):
        engine.set_allowance("members", 3, now=MAR1)
        engine.set_allowance("storage", 2, now=MAR1)
        assert engine.contracted(engine.current_subscription(), at=MAR1) == {"members": 3, "storage": 2}
        invoice = engine.renew_due(now=APR1)
        found = lines(invoice)
        # In advance for April and, by the reconciliation, the March they were already in force.
        assert ("subscription", "Usuários contratados: 3 × BRL 15,00", 3, 4500) in found
        assert ("subscription", "Espaço contratado: 2 GB × BRL 0,51", 2, 102) in found
        assert (
            "proration",
            "Usuários contratados: 3 × BRL 15,00 — proporcional de 01/03/2026 a 01/04/2026",
            3,
            4500,
        ) in found
        assert ("subscription", "Essencial", 1, 9900) in found
        assert engine.renew_due(now=APR1) is None  # Once per period.
    with in_org(scenario.b):
        assert engine.contracted(engine.current_subscription(), at=MAR1) == {"members": 0, "storage": 0}  # A/B


def test_more_takes_effect_now_and_less_at_the_period_end(billing):
    scenario, packages = billing
    subscribe(scenario.a, packages["essencial"])
    with in_org(scenario.a):
        engine.set_allowance("members", 1, now=MAR1)
        engine.settle_invoice(engine.renew_due(now=APR1), now=APR1)
        engine.set_allowance("members", 3, now=APR16)  # More: now, half of April (15 of 30 days).
        subscription = engine.current_subscription()
        assert engine.contracted(subscription, at=APR16)["members"] == 3
        may = engine.renew_due(now=MAY1)
        kinds = {(kind, amount) for kind, _, _, amount in lines(may)}
        assert ("adjustment", -750) in kinds  # The 1 member not used from 16/04.
        assert ("proration", 2250) in kinds  # The 3 members from 16/04.
        assert ("subscription", 4500) in kinds  # May in advance.
        engine.settle_invoice(may, now=MAY1)
        # Less: scheduled; the quantity in force goes on until the period ends.
        before = allowance_items("members")[-1]
        engine.set_allowance("members", 1, now=datetime(2026, 5, 10, tzinfo=UTC))
        live = engine.allowance_item(engine.current_subscription(), "members", at=datetime(2026, 5, 10, tzinfo=UTC))
        assert (live.pk, live.quantity, live.scheduled_quantity) == (before.pk, 3, 1)
        # The scheduled quantity again changes nothing (idempotent).
        revision = live.revision
        engine.set_allowance("members", 1, now=datetime(2026, 5, 11, tzinfo=UTC))
        live.refresh_from_db()
        assert live.revision == revision
        june = engine.renew_due(now=datetime(2026, 6, 1, tzinfo=UTC))
        assert ("subscription", "Usuários contratados: 1 × BRL 15,00", 1, 1500) in lines(june)
        assert engine.contracted(engine.current_subscription(), at=datetime(2026, 6, 2, tzinfo=UTC))["members"] == 1


def test_back_to_the_quantity_in_force_drops_the_scheduled_reduction_and_zero_ends_it(billing):
    scenario, packages = billing
    subscribe(scenario.a, packages["essencial"])
    with in_org(scenario.a):
        engine.set_allowance("storage", 4, now=MAR1)
        engine.set_allowance("storage", 0, now=MAR10)
        live = engine.allowance_item(engine.current_subscription(), "storage", at=MAR10)
        assert live.scheduled_quantity == 0
        engine.set_allowance("storage", 4, now=MAR10)
        live.refresh_from_db()
        assert live.scheduled_quantity is None
        engine.set_allowance("storage", 0, now=MAR10)
        april = engine.renew_due(now=APR1)
        assert not any(
            "Espaço contratado" in description and kind == "subscription" for kind, description, _, _ in lines(april)
        )
        assert engine.contracted(engine.current_subscription(), at=APR1)["storage"] == 0


def test_the_contracted_quantity_adds_to_the_allowance_and_is_free_in_the_trial(billing, settings):
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership
    from skeleton.accounts.services import create_identity
    from skeleton.files.quota import quota_for

    scenario, packages = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    subscription = subscribe(scenario.a, packages["essencial"], paid=False)
    assert subscription.status == "trialing"
    with in_org(scenario.a):
        engine.set_allowance("members", 2, now=MAR1)
        engine.set_allowance("storage", 2, now=MAR1)
        item = engine.allowance_item(engine.current_subscription(), "members", at=MAR1)
        assert item.trial_end == subscription.trial_end  # Free while the subscription is.
        assert quota_for(scenario.a.pk) == ((1024 + 2048) * MB, False)
    with system_context(reason="test:contracted-allowance-people"):
        extra = [
            create_identity(email=f"c{n}-{uuid4().hex[:6]}@contracted.example.test", password=scenario.password)
            for n in range(5)
        ]
    # A has 3 members; 5 included + 2 contracted = 7.
    with in_org(scenario.a):
        role = Role.objects.get(code="member")
        for person in extra[:4]:
            provision_membership(organization=scenario.a, user=person, role=role)
        with pytest.raises(QuotaLimitExceeded):
            provision_membership(organization=scenario.a, user=extra[4], role=role)


def test_a_base_change_moves_the_quantity_or_ends_it(billing):
    scenario, packages = billing
    subscribe(scenario.a, packages["essencial"])
    with in_org(scenario.a):
        engine.set_allowance("members", 2, now=MAR1)
        product_packages.change_base(organization(scenario.a), packages["plus"], now=MAR10)  # Dearer: now.
        moved = engine.allowance_item(engine.current_subscription(), "members", at=MAR10)
        assert (moved.quantity, engine.item_unit_amount(moved)) == (2, 2000)
        product_packages.change_base(organization(scenario.a), packages["premium"], now=MAR10)  # Sells no extra.
        assert engine.contracted(engine.current_subscription(), at=MAR10)["members"] == 0


def test_without_an_extra_price_nothing_is_contracted(billing):
    scenario, packages = billing
    subscribe(scenario.a, packages["fixos"])
    with in_org(scenario.a):
        with pytest.raises(ValidationError) as refused:
            engine.set_allowance("members", 2, now=MAR1)
        assert "no_extra_price" in {error.code for errors in refused.value.error_dict.values() for error in errors}
        with pytest.raises(ValidationError):
            engine.set_allowance("members", -1, now=MAR1)
        assert not SubscriptionItem.objects.exclude(allowance_metric="").exists()
