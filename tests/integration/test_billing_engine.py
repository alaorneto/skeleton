"""Subscription engine (#396, #1034): free months, renewal, proration and release by payment.

Runs on PostgreSQL with the runtime role, with billing on and an injected clock. The prices are
the packages' (``make_package``); the free months are off unless a test turns them on.
"""

from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.billing.periods import add_months
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package, package_price
from skeleton.testing.service_api import build_service_scenario

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)
DAY = 86400


@pytest.fixture
def billing(skeleton_db, settings):
    from skeleton.billing.models import Price

    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    # Organizations A and B exist before billing is on: they start without a subscription.
    scenario = build_service_scenario(Note, slug="billing-engine")
    settings.SKELETON_BILLING_ENABLED = True
    packages = {
        "basic": make_package("basico", price=10000),
        "pro": make_package("pro", price=20000, apps=["example_notes"]),
        "enterprise": make_package("enterprise", price=30000),
        "notes": make_package("notas", kind="addon", price=3100, apps=["example_notes"], storage_mb=1),
        "free": make_package("gratis", price=0),
    }
    prices = {name: package_price(bundle) for name, bundle in packages.items()}
    # A yearly price is not sold by the packages page (monthly only); the engine still refuses mixing cycles.
    yearly_addon = make_package("notas-anual", kind="addon", apps=["example_notes"])
    with system_context(reason="test:billing-yearly"):
        from skeleton.billing.packages import ensure_product

        prices["yearly"] = Price(
            product=ensure_product(yearly_addon), currency="BRL", unit_amount=31000, interval="year"
        )
        prices["yearly"].save()
    return scenario, prices


@pytest.fixture
def clock(monkeypatch):
    """The billing clock, moved by the test: rights are judged at it."""
    state = {"now": MAR1}
    monkeypatch.setattr(engine, "clock", lambda: state["now"])
    return state


def codes(error, field="price"):
    return [item.code for item in error.value.error_dict[field]]


def in_org(organization):
    return system_context(reason="test:billing-engine", organization_id=organization.pk)


def open_invoices():
    from skeleton.billing.models import Invoice

    return list(Invoice.objects.filter(status="open").order_by("issued_at", "number"))


def test_a_new_organization_starts_free_on_the_default_package(billing, settings):
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.services import create_organization

    settings.SKELETON_BILLING_FREE_MONTHS = 1
    make_package("padrao", price=4900, is_default=True)
    with system_context(reason="test:billing-owner"):
        owner = create_identity(email="owner@billing-new.example.test", password="Fixture-only-password-2026!")  # noqa: S106
    before = datetime.now(UTC)
    organization = create_organization(owner=owner, slug="billing-new", name="Nova")
    with in_org(organization):
        subscription = engine.current_subscription()
        assert subscription.status == "trialing" and subscription.account.currency == "BRL"
        start = subscription.current_period_start
        assert before <= start <= datetime.now(UTC)
        assert subscription.trial_end == subscription.current_period_end == add_months(start, 1)
        assert subscription.billing_anchor_day == start.day
        assert [item.price.product.code for item in subscription.items.all()] == ["padrao"]
        assert open_invoices() == []


def test_billing_off_creates_nothing(billing, settings):
    from skeleton.accounts.services import create_identity
    from skeleton.billing.models import BillingAccount
    from skeleton.tenancy.services import create_organization

    settings.SKELETON_BILLING_ENABLED = False
    make_package("padrao", price=4900, is_default=True)
    with system_context(reason="test:billing-owner-off"):
        owner = create_identity(email="owner@billing-off.example.test", password="Fixture-only-password-2026!")  # noqa: S106
    organization = create_organization(owner=owner, slug="billing-off", name="Sem cobrança")
    with in_org(organization):
        assert not BillingAccount.objects.exists()


def test_a_free_package_settles_at_once(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["free"], now=MAR1)
        [invoice] = subscription.invoices.all()
        assert (invoice.total, invoice.status, invoice.number) == (0, "paid", "2026-000001")
        subscription.refresh_from_db()
        assert subscription.status == "active"


def test_the_free_months_are_granted_once_per_organization(billing, settings):
    scenario, prices = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 2
    jan31 = datetime(2026, 1, 31, 9, tzinfo=UTC)
    with in_org(scenario.a):
        first = engine.start_subscription(prices["basic"], now=jan31)
        assert first.status == "trialing" and first.trial_end == datetime(2026, 3, 31, 9, tzinfo=UTC)
        assert first.billing_anchor_day == 31
        engine.cancel(now=jan31 + timedelta(days=1))  # Free: it cancels at once.
        assert engine.current_subscription() is None
        again = engine.start_subscription(prices["basic"], now=jan31 + timedelta(days=2))
        assert again.status == "incomplete" and again.trial_end is None
        [invoice] = open_invoices()
        assert invoice.total == 10000 and invoice.due_at == jan31 + timedelta(days=2)


def test_the_free_months_may_require_a_payment_method(billing, settings):
    scenario, prices = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    settings.SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD = True
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        assert subscription.status == "incomplete" and subscription.trial_end is None


def test_renewal_after_the_free_month_invoices_the_period_once(billing, settings):
    scenario, prices = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    jan31 = datetime(2026, 1, 31, 9, tzinfo=UTC)
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=jan31)
        assert subscription.trial_end == datetime(2026, 2, 28, 9, tzinfo=UTC)
        assert engine.renew_due(now=jan31 + timedelta(days=13)) is None  # Not due yet.
        invoice = engine.renew_due(now=subscription.trial_end)
        # The billing day (31) comes back after the short month.
        assert (invoice.period_start, invoice.period_end) == (
            subscription.trial_end,
            datetime(2026, 3, 31, 9, tzinfo=UTC),
        )
        assert invoice.total == 10000 and [line.kind for line in invoice.lines.all()] == ["subscription"]
        assert engine.renew_due(now=subscription.trial_end) is None  # Idempotent for the same period.
        subscription.refresh_from_db()
        assert subscription.status == "active"


def test_the_anchor_day_survives_short_months(billing):
    scenario, prices = billing
    jan31 = datetime(2026, 1, 31, tzinfo=UTC)
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=jan31)
        assert subscription.current_period_end == datetime(2026, 2, 28, tzinfo=UTC)
        engine.settle_invoice(open_invoices()[0], now=jan31)
        february = engine.renew_due(now=datetime(2026, 2, 28, tzinfo=UTC))
        assert february.period_end == datetime(2026, 3, 31, tzinfo=UTC)


def test_an_addon_is_prorated_and_activated_by_the_payment(billing, clock):
    from skeleton.billing.models import SubscriptionItem

    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.add_item(prices["notes"], now=MAR1 + timedelta(days=15))
        [invoice] = open_invoices()
        # 16 of 31 days of 31.00: 16.00.
        assert [(line.kind, line.amount) for line in invoice.lines.all()] == [("proration", 1600)]
        assert (item.status, item.quantity, item.app_label) == ("pending", 1, "")
        engine.settle_invoice(invoice, now=MAR1 + timedelta(days=15))
        assert SubscriptionItem.objects.get(pk=item.pk).status == "active"
        with pytest.raises(ValidationError) as twice:
            engine.add_item(prices["notes"], now=MAR1 + timedelta(days=16))
        assert codes(twice) == ["already_subscribed"]
        with pytest.raises(ValidationError) as cycle:
            engine.add_item(prices["yearly"], now=MAR1 + timedelta(days=16))
        assert codes(cycle) == ["price_cycle_mismatch"]
        with pytest.raises(ValidationError) as base:
            engine.add_item(prices["pro"], now=MAR1 + timedelta(days=16))
        assert codes(base) == ["use_change_plan"]
        with pytest.raises(ValidationError) as addon:
            engine.change_plan(prices["notes"], now=MAR1 + timedelta(days=16))
        assert codes(addon) == ["not_a_plan"]


def test_removing_an_addon_keeps_it_until_the_period_end(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.add_item(prices["notes"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.remove_item(item, now=MAR1 + timedelta(days=3))
        assert item.ends_at == APR1
        invoice = engine.renew_due(now=APR1)
        assert [line.description for line in invoice.lines.all()] == ["Basico"]


def test_removing_an_unpaid_addon_voids_its_invoice(billing):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.add_item(prices["notes"], now=MAR1)
        [invoice] = open_invoices()
        engine.remove_item(item, now=MAR1 + timedelta(hours=1))
        invoice.refresh_from_db()
        assert invoice.status == "void" and open_invoices() == []


def test_upgrade_is_prorated_now_and_downgrade_waits_for_the_period_end(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        engine.change_plan(prices["pro"], now=MAR1 + timedelta(days=15))
        [invoice] = open_invoices()
        lines = [(line.kind, line.amount) for line in invoice.lines.order_by("amount")]
        # 16/31 of 200.00 minus the unused 16/31 of 100.00.
        assert lines == [("adjustment", -5161), ("proration", 10323)] and invoice.total == 5162
        engine.settle_invoice(invoice, now=MAR1 + timedelta(days=15))
        subscription = engine.change_plan(prices["basic"], now=MAR1 + timedelta(days=20))
        assert subscription.scheduled_price_id == prices["basic"].pk
        renewal = engine.renew_due(now=APR1)
        assert [(line.description, line.amount) for line in renewal.lines.all()] == [("Basico", 10000)]


def test_a_late_first_payment_restarts_the_period(billing):
    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        late = datetime(2026, 5, 10, 8, tzinfo=UTC)
        assert engine.renew_due(now=late) is None
        engine.settle_invoice(open_invoices()[0], now=late)
        subscription.refresh_from_db()
        assert (subscription.status, subscription.current_period_start) == ("active", late)
        assert (subscription.current_period_end, subscription.billing_anchor_day) == (
            datetime(2026, 6, 10, 8, tzinfo=UTC),
            10,
        )


def test_cancel_at_period_end_and_resume(billing):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        engine.cancel(now=MAR1 + timedelta(days=5))
        engine.resume()
        assert engine.renew_due(now=APR1) is not None
        engine.cancel(now=APR1 + timedelta(days=1))
        assert engine.renew_due(now=datetime(2026, 5, 1, tzinfo=UTC)) is None
        assert engine.current_subscription() is None


def test_the_cycle_job_closes_every_missed_period(billing, settings):
    from skeleton.billing.jobs import cycle
    from skeleton.billing.models import Invoice

    settings.SKELETON_BILLING_CANCEL_AFTER_DAYS = 3650  # Dunning (#399) would cancel a year-old debt.
    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=datetime(2025, 12, 1, tzinfo=UTC))
        cycle(window="unpaid")
        subscription.refresh_from_db()
        assert subscription.current_period_end == datetime(2026, 1, 1, tzinfo=UTC)  # Never paid: no renewal.
        engine.settle_invoice(open_invoices()[0], now=datetime(2025, 12, 1, tzinfo=UTC))
        cycle(window="now")
        subscription.refresh_from_db()
        assert subscription.current_period_end > datetime.now(UTC)
        numbers = list(Invoice.objects.order_by("number").values_list("number", flat=True))
    assert len(numbers) == len(set(numbers)) >= 3
    with in_org(scenario.b):
        assert not Invoice.objects.exists()  # A/B: the other organization sees nothing.


def test_the_cycle_job_brings_an_organization_in_from_its_packages(billing, settings):
    from skeleton.billing.jobs import cycle
    from skeleton.system import product_packages
    from skeleton.tenancy.models import Organization

    scenario, prices = billing
    settings.SKELETON_BILLING_ENABLED = False
    basic = prices["basic"].product.bundle
    with in_org(scenario.a):
        product_packages.change_base(Organization.objects.get(pk=scenario.a.pk), basic, now=MAR1)
        assert engine.current_subscription() is None  # Billing off: the package only.
    settings.SKELETON_BILLING_ENABLED = True
    with in_org(scenario.a):
        cycle(window="on")
        [item] = engine.current_subscription().items.all()
        assert item.price_id == prices["basic"].pk
    with in_org(scenario.b):
        cycle(window="on")  # No package and no default: nothing to start.
        assert engine.current_subscription() is None


def test_events_carry_identifiers_and_amounts(billing):
    from skeleton.events.models import DomainEvent

    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        events = list(
            DomainEvent.objects.filter(event_type__startswith="billing.")
            .order_by("occurred_at", "created_at")
            .values_list("event_type", "data")
        )
    codes = [code for code, _ in events]
    assert codes == [
        "billing.subscription_changed",
        "billing.invoice_finalized",
        "billing.subscription_changed",
        "billing.invoice_paid",
    ]
    assert events[1][1] == {"number": "2026-000001", "status": "open", "currency": "BRL", "total": 10000}


def test_incomplete_subscription_refuses_changes_and_zero_invoice_does_not_activate(billing, clock):
    """#883: incomplete subscription refuses add_item/change_plan and ignores unrelated zero invoices."""
    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        assert subscription.status == "incomplete"
        late = APR1 + timedelta(days=5)
        clock["now"] = late

        with pytest.raises(engine.SubscriptionNotActive) as add_err:
            engine.add_item(prices["notes"], now=late)
        assert codes(add_err, "subscription") == ["subscription_not_active"]

        with pytest.raises(engine.SubscriptionNotActive) as plan_err:
            engine.change_plan(prices["pro"], now=late)
        assert codes(plan_err, "subscription") == ["subscription_not_active"]

        subscription.refresh_from_db()
        assert subscription.status == "incomplete"

        # Even if a zero-total proration invoice is settled while the initial invoice is open,
        # the incomplete subscription must stay incomplete.
        zero = engine.issue_invoice(
            subscription.account,
            subscription,
            [engine.LineDraft(kind="proration", description="Zero", amount=0, unit_amount=0)],
            now=late,
        )
        assert zero.status == "paid"
        subscription.refresh_from_db()
        assert subscription.status == "incomplete"


def test_pending_plan_change_blocks_a_second_upgrade(billing):
    """#883: at most one pending base-package upgrade at a time."""
    from skeleton.billing.models import SubscriptionItem

    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        engine.change_plan(prices["pro"], now=MAR1 + timedelta(days=10))

        with pytest.raises(engine.PlanChangePending) as pending_err:
            engine.change_plan(prices["enterprise"], now=MAR1 + timedelta(days=11))
        assert codes(pending_err) == ["plan_change_pending"]

        [upgrade_invoice] = open_invoices()
        engine.settle_invoice(upgrade_invoice, now=MAR1 + timedelta(days=12))
        active_bases = SubscriptionItem.objects.filter(
            subscription=subscription,
            status="active",
            price__product__kind="base_plan",
        )
        assert active_bases.count() == 1
        assert active_bases.get().price_id == prices["pro"].pk
