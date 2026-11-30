"""Subscription engine (#396, #1034, #1036): free months, changes charged on the renewal, reconciliation.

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


def lines_of(invoice):
    return sorted((line.kind, line.description, line.amount) for line in invoice.lines.all())


def test_an_addon_starts_at_once_without_an_invoice_and_the_renewal_prorates_it(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.add_addon(prices["notes"], now=MAR1 + timedelta(days=15))
        assert (item.status, item.quantity, item.trial_end) == ("active", 1, None)
        assert open_invoices() == []  # No invoice in the middle of the month (#1036).
        with pytest.raises(ValidationError) as twice:
            engine.add_addon(prices["notes"], now=MAR1 + timedelta(days=16))
        assert codes(twice) == ["already_subscribed"]
        with pytest.raises(ValidationError) as cycle:
            engine.add_addon(prices["yearly"], now=MAR1 + timedelta(days=16))
        assert codes(cycle) == ["price_cycle_mismatch"]
        with pytest.raises(ValidationError) as base:
            engine.add_addon(prices["pro"], now=MAR1 + timedelta(days=16))
        assert codes(base) == ["use_change_plan"]
        with pytest.raises(ValidationError) as addon:
            engine.switch_base(prices["notes"], now=MAR1 + timedelta(days=16))
        assert codes(addon) == ["not_a_plan"]
        invoice = engine.renew_due(now=APR1)
        # In advance for April, and 16 of 31 days of 31.00 for March: 16.00.
        assert lines_of(invoice) == [
            ("proration", "Notas — proporcional de 16/03/2026 a 01/04/2026", 1600),
            ("subscription", "Basico", 10000),
            ("subscription", "Notas", 3100),
        ]


def test_an_addon_scheduled_to_leave_keeps_it_until_the_period_end(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = engine.add_addon(prices["notes"], now=MAR1)
        item = engine.schedule_item_end(item, at=APR1)
        assert (item.status, item.ends_at) == ("active", APR1)
        again = engine.add_addon(prices["notes"], now=MAR1 + timedelta(days=2))  # Undoes the removal.
        assert (again.pk, again.ends_at) == (item.pk, None)
        engine.schedule_item_end(item, at=APR1)
        invoice = engine.renew_due(now=APR1)
        # March is charged (the add-on had it), April is not.
        assert lines_of(invoice) == [
            ("proration", "Notas — proporcional de 01/03/2026 a 01/04/2026", 3100),
            ("subscription", "Basico", 10000),
        ]
        item.refresh_from_db()
        assert item.status == "ended"


def test_ending_an_unpaid_item_of_before_1036_voids_its_invoice(billing):
    from skeleton.billing.models import SubscriptionItem

    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        item = SubscriptionItem(
            organization_id=scenario.a.pk, subscription=subscription, price=prices["notes"], starts_at=MAR1
        )
        item.save()  # Pending: the immediate invoice of the engine before #1036.
        engine.issue_invoice(
            subscription.account,
            subscription,
            [engine.LineDraft(kind="proration", description="Notas", amount=3100, unit_amount=3100, item=item)],
            now=MAR1,
        )
        [invoice] = open_invoices()
        engine.end_item(item, now=MAR1 + timedelta(hours=1))
        invoice.refresh_from_db()
        assert invoice.status == "void" and open_invoices() == []


def test_upgrade_is_charged_on_the_renewal_and_downgrade_waits_for_the_period_end(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        engine.switch_base(prices["pro"], now=MAR1 + timedelta(days=15))
        assert open_invoices() == []
        [item] = engine.live_items(engine.current_subscription(), now=MAR1 + timedelta(days=15))
        assert item.price_id == prices["pro"].pk and item.status == "active"
        renewal = engine.renew_due(now=APR1)
        # April in advance; 16/31 of 200.00 for March and the unused 16/31 of 100.00 back.
        assert lines_of(renewal) == [
            ("adjustment", "Basico — crédito de 16/03/2026 a 01/04/2026", -5161),
            ("proration", "Pro — proporcional de 16/03/2026 a 01/04/2026", 10323),
            ("subscription", "Pro", 20000),
        ]
        assert renewal.total == 25162
        engine.settle_invoice(renewal, now=APR1)
        subscription = engine.schedule_base(prices["basic"])
        assert subscription.scheduled_price_id == prices["basic"].pk
        may = engine.renew_due(now=datetime(2026, 5, 1, tzinfo=UTC))
        assert lines_of(may) == [("subscription", "Basico", 10000)]


def test_two_upgrades_in_the_same_month_never_owe_the_organization(billing, clock):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        engine.switch_base(prices["pro"], now=MAR1 + timedelta(days=10))
        engine.switch_base(prices["enterprise"], now=MAR1 + timedelta(days=20))
        renewal = engine.renew_due(now=APR1)
        amounts = {(kind, description.split(" ")[0]): amount for kind, description, amount in lines_of(renewal)}
        assert amounts == {
            ("subscription", "Enterprise"): 30000,
            ("proration", "Pro"): 6452,  # 10/31 of 200.00.
            ("proration", "Enterprise"): 10645,  # 11/31 of 300.00.
            ("adjustment", "Basico"): -6774,  # 10/31 of 100.00 used, 100.00 charged.
        }
        assert renewal.subtotal == 30000 + 6452 + 10645 - 6774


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
    """#883: incomplete subscription refuses add_addon/switch_base and ignores unrelated zero invoices."""
    scenario, prices = billing
    with in_org(scenario.a):
        subscription = engine.start_subscription(prices["basic"], now=MAR1)
        assert subscription.status == "incomplete"
        late = APR1 + timedelta(days=5)
        clock["now"] = late

        with pytest.raises(engine.SubscriptionNotActive) as add_err:
            engine.add_addon(prices["notes"], now=late)
        assert codes(add_err, "subscription") == ["subscription_not_active"]

        with pytest.raises(engine.SubscriptionNotActive) as plan_err:
            engine.switch_base(prices["pro"], now=late)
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


def test_a_renewal_never_owes_the_organization_money(billing, monkeypatch):
    scenario, prices = billing
    with in_org(scenario.a):
        engine.start_subscription(prices["basic"], now=MAR1)
        engine.settle_invoice(open_invoices()[0], now=MAR1)
        monkeypatch.setattr(
            engine,
            "renewal_lines",
            lambda *args, **kwargs: [engine.LineDraft(kind="adjustment", description="X", amount=-1, unit_amount=-1)],
        )
        with pytest.raises(RuntimeError):
            engine.renew_due(now=APR1)
