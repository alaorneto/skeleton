"""Vouchers (#397): kinds and durations over renewals, limits, currency and brute force.

Runs on PostgreSQL with the runtime role, with billing on.
"""

from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError

from examples.notes.models import Note
from skeleton.billing import engine, vouchers
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import build_service_scenario

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)


def month(n):
    return datetime(2026, 3 + n, 1, tzinfo=UTC) if n < 10 else datetime(2027, n - 9, 1, tzinfo=UTC)


@pytest.fixture
def billing(skeleton_db, settings):
    from skeleton.testing.billing import make_package, package_price

    settings.SKELETON_BILLING_FREE_MONTHS = 0
    scenario = build_service_scenario(Note, slug="billing-vouchers")
    settings.SKELETON_BILLING_ENABLED = True
    prices = {
        "plan": package_price(make_package("plan", price=10000)),
        "notes": package_price(make_package("notes", kind="addon", apps=["example_notes"], price=2000)),
    }
    return scenario, prices


def voucher(**fields):
    from skeleton.billing.models import Voucher

    with system_context(reason="test:voucher"):
        created = Voucher(**fields)
        created.save()
    return created


def codes(error, field="code"):
    return [item.code for item in error.value.error_dict[field]]


def subscribed(scenario, prices, *, notes=False):
    engine.start_subscription(prices["plan"], now=MAR1)
    engine.settle_invoice(engine.current_subscription().invoices.get(), now=MAR1)
    if notes:
        # Contracted with the plan: March charged now, so each renewal charges plan and notes in advance.
        item = engine.add_addon(prices["notes"], now=MAR1)
        subscription = engine.current_subscription()
        march = engine.LineDraft(
            kind="proration",
            description="Notes",
            amount=prices["notes"].unit_amount,
            unit_amount=prices["notes"].unit_amount,
            price=prices["notes"],
            period_start=MAR1,
            period_end=subscription.current_period_end,
            item=item,
        )
        engine.settle_invoice(engine.issue_invoice(subscription.account, subscription, [march], now=MAR1), now=MAR1)


def renewal_totals(n):
    totals = []
    for index in range(1, n + 1):
        invoice = engine.renew_due(now=month(index))
        totals.append(invoice.total)
        engine.settle_invoice(invoice, now=month(index))
    return totals


def test_each_kind_and_duration_over_renewals(billing, subtests):
    scenario, prices = billing
    cases = [
        ("pct-once", {"kind": "percent", "value": 2500, "duration": "once"}, [9000, 12000, 12000]),
        (
            "pct-rep",
            {"kind": "percent", "value": 5000, "duration": "repeating", "duration_cycles": 2},
            [6000, 6000, 12000],
        ),
        ("pct-ever", {"kind": "percent", "value": 1000, "duration": "forever"}, [10800, 10800, 10800]),
        ("fixed", {"kind": "fixed", "value": 50000, "currency": "BRL", "duration": "once"}, [0, 12000, 12000]),
        ("free", {"kind": "free_cycles", "value": 0, "duration": "repeating", "duration_cycles": 1}, [0, 12000, 12000]),
        (
            "only-notes",
            {"kind": "percent", "value": 10000, "duration": "forever", "applies_to": ["notes"]},
            [10000] * 3,
        ),
    ]
    for index, (code, fields, expected) in enumerate(cases):
        organization = scenario.a if index % 2 == 0 else scenario.b
        with subtests.test(code=code):
            voucher(code=code.upper(), **fields)
            with system_context(reason="test:voucher-case", organization_id=organization.pk):
                current = engine.current_subscription()
                if current is not None:
                    engine.cancel(now=MAR1, at_period_end=False)
                subscribed(scenario, prices, notes=True)
                vouchers.redeem(f" {code.lower()} ", now=MAR1)
                assert renewal_totals(3) == expected


def test_trial_extension_moves_the_free_period_once(billing, settings):
    scenario, prices = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    voucher(code="EXTRA", kind="trial_extension", value=10, duration="once")
    with system_context(reason="test:voucher-trial", organization_id=scenario.a.pk):
        subscription = engine.start_subscription(prices["plan"], now=MAR1)
        vouchers.redeem("extra", now=MAR1)
        subscription.refresh_from_db()
        apr11 = datetime(2026, 4, 11, tzinfo=UTC)
        assert subscription.trial_end == apr11 == subscription.current_period_end
        assert subscription.items.get().trial_end == subscription.trial_end
        assert engine.renew_due(now=MAR1 + timedelta(days=8)) is None


def test_refusals_are_uniform_and_limits_hold(billing, settings):
    scenario, prices = billing
    voucher(code="USD10", kind="fixed", value=1000, currency="USD", duration="once")
    voucher(code="OLD", kind="percent", value=100, duration="once", valid_until=MAR1 - timedelta(days=1))
    voucher(code="OFF", kind="percent", value=100, duration="once", is_active=False)
    voucher(code="ONE", kind="percent", value=100, duration="once", max_redemptions=1)
    voucher(code="EXT", kind="trial_extension", value=5, duration="once")
    with system_context(reason="test:voucher-a", organization_id=scenario.a.pk):
        with pytest.raises(ValidationError) as none:
            vouchers.redeem("ONE", now=MAR1)
        assert codes(none) == ["no_subscription"]
        subscribed(scenario, prices)
        for code in ("NOPE", "USD10", "OLD", "OFF"):
            with pytest.raises(ValidationError) as refused:
                vouchers.redeem(code, now=MAR1)
            assert codes(refused) == ["invalid_voucher"], code
        with pytest.raises(ValidationError) as trial:
            vouchers.redeem("EXT", now=MAR1)
        assert codes(trial) == ["invalid_voucher"]
        vouchers.redeem("ONE", now=MAR1)
        with pytest.raises(ValidationError) as twice:
            vouchers.redeem("ONE", now=MAR1)
        assert codes(twice) == ["already_redeemed"]
    with system_context(reason="test:voucher-b", organization_id=scenario.b.pk):
        subscribed(scenario, prices)
        with pytest.raises(ValidationError) as exhausted:
            vouchers.redeem("ONE", now=MAR1)  # The single use went to A.
        assert codes(exhausted) == ["invalid_voucher"]


def test_brute_force_is_rate_limited(billing):
    scenario, prices = billing
    with system_context(reason="test:voucher-brute", organization_id=scenario.a.pk):
        subscribed(scenario, prices)
        seen = set()
        for attempt in range(vouchers.ATTEMPTS_PER_HOUR + 2):
            with pytest.raises(ValidationError) as refused:
                vouchers.redeem(f"GUESS{attempt}", now=MAR1)
            seen.update(codes(refused))
        assert seen == {"invalid_voucher", "too_many_attempts"}


def test_catalog_validation(billing, subtests):
    bad = {
        "percent-over": {"kind": "percent", "value": 10001, "duration": "once"},
        "fixed-no-currency": {"kind": "fixed", "value": 100, "duration": "once"},
        "repeating-no-cycles": {"kind": "percent", "value": 100, "duration": "repeating"},
        "free-forever": {"kind": "free_cycles", "value": 0, "duration": "forever"},
        "bad-code": {"kind": "percent", "value": 100, "duration": "once", "code": "BAD!CODE"},
    }
    for name, fields in bad.items():
        with subtests.test(case=name), pytest.raises(ValidationError):
            voucher(**{"code": name.upper().replace("-", ""), **fields})
    voucher(code="DUP", kind="percent", value=100, duration="once")
    with pytest.raises(ValidationError):
        voucher(code="dup", kind="percent", value=100, duration="once")  # Codes ignore case.


def test_stacked_scoped_vouchers_never_spill_and_preserve_unused_cycles(billing):
    scenario, prices = billing
    voucher(code="NOTES50", kind="percent", value=5000, duration="once", applies_to=["notes"])
    voucher(code="NOTES100", kind="percent", value=10000, duration="once", applies_to=["notes"])
    voucher(code="NOTES_EXTRA", kind="fixed", value=1000, currency="BRL", duration="once", applies_to=["notes"])
    with system_context(reason="test:voucher-stack", organization_id=scenario.a.pk):
        subscribed(scenario, prices, notes=True)
        # Plan = 10000, Notes = 2000. Redeemed in order: 50% on notes (-1000), 100% on notes (-1000), fixed (-0).
        r1 = vouchers.redeem("NOTES50", now=MAR1)
        r2 = vouchers.redeem("NOTES100", now=MAR1 + timedelta(seconds=1))
        r3 = vouchers.redeem("NOTES_EXTRA", now=MAR1 + timedelta(seconds=2))

        first = engine.renew_due(now=month(1))
        assert first.total == 10000  # Plan untouched; notes fully discounted (2000 total discount).
        engine.settle_invoice(first, now=month(1))
        r1.refresh_from_db()
        r2.refresh_from_db()
        r3.refresh_from_db()
        assert (r1.remaining_cycles, r2.remaining_cycles, r3.remaining_cycles) == (0, 0, 1)

        # Next cycle: NOTES_EXTRA now applies -1000 to notes (10000 + 2000 - 1000 = 11000) and consumes its cycle.
        second = engine.renew_due(now=month(2))
        assert second.total == 11000
        r3.refresh_from_db()
        assert r3.remaining_cycles == 0


def test_a_restricted_voucher_answers_another_organization_like_a_missing_code(billing):
    """#1038: only the chosen organization redeems; the others get the neutral invalid_voucher."""
    scenario, prices = billing
    voucher(code="LANCAMENTO20", kind="percent", value=2000, duration="forever", restricted_organization=scenario.a)
    with system_context(reason="test:voucher-restricted-b", organization_id=scenario.b.pk):
        subscribed(scenario, prices)
        with pytest.raises(ValidationError) as refused:
            vouchers.redeem("lancamento20", now=MAR1)
        assert codes(refused) == ["invalid_voucher"]
        with pytest.raises(ValidationError) as missing:
            vouchers.redeem("NAOEXISTE", now=MAR1)
        assert refused.value.messages == missing.value.messages  # Nothing tells the two apart.
    with system_context(reason="test:voucher-restricted-a", organization_id=scenario.a.pk):
        subscribed(scenario, prices)
        redemption = vouchers.redeem("lancamento20", now=MAR1)
        assert redemption.remaining_cycles is None
    from skeleton.billing.models import Voucher

    assert Voucher.objects.get(code="LANCAMENTO20").redemption_count == 1  # B's attempt used nothing.


def test_twenty_percent_for_three_months_covers_the_invoices_issued_after_the_redemption(billing):
    """#1038 and the example of #1031: redeemed mid-period, the next three invoices get 20%, the fourth none.

    The invoices issued before the redemption (already paid) never change.
    """
    from skeleton.billing.models import Invoice, InvoiceLine

    scenario, prices = billing
    voucher(code="TRES20", kind="percent", value=2000, duration="repeating", duration_cycles=3)
    voucher(code="SEMPRE20", kind="percent", value=2000, duration="forever")
    with system_context(reason="test:voucher-months", organization_id=scenario.a.pk):
        subscribed(scenario, prices)
        assert renewal_totals(1) == [10000]
        issued = {invoice.pk: (invoice.total, invoice.status) for invoice in Invoice.objects.all()}
        assert len(issued) == 2 and {status for _, status in issued.values()} == {"paid"}
        redemption = vouchers.redeem("TRES20", now=month(1) + timedelta(days=9))
        assert redemption.remaining_cycles == 3
        totals = []
        for index in range(2, 6):
            invoice = engine.renew_due(now=month(index))
            totals.append(invoice.total)
            engine.settle_invoice(invoice, now=month(index))
        assert totals == [8000, 8000, 8000, 10000]
        redemption.refresh_from_db()
        assert redemption.remaining_cycles == 0
        for pk, (total, status) in issued.items():
            invoice = Invoice.objects.get(pk=pk)
            assert (invoice.total, invoice.status) == (total, status)
            assert not InvoiceLine.objects.filter(invoice=invoice, kind="discount").exists()
    with system_context(reason="test:voucher-forever", organization_id=scenario.b.pk):
        subscribed(scenario, prices)
        vouchers.redeem("SEMPRE20", now=MAR1)
        assert renewal_totals(6) == [8000] * 6  # Indefinitely: every invoice, with no count down.


def test_describe_says_the_terms_for_the_pages(billing):
    from skeleton.billing.models import Voucher

    scenario, _ = billing
    voucher(
        code="ACME3",
        kind="percent",
        value=2000,
        duration="repeating",
        duration_cycles=3,
        max_redemptions=50,
        valid_until=datetime(2026, 4, 1, tzinfo=UTC),
        restricted_organization=scenario.a,
    )
    loaded = Voucher.objects.select_related("restricted_organization").get(code="ACME3")
    terms = vouchers.describe(loaded)
    assert (terms.discount, terms.months, terms.duration, terms.summary) == ("20%", 3, "3 meses", "20% por 3 meses")
    assert (terms.organization_name, terms.restricted_organization_id) == (scenario.a.name, scenario.a.pk)
    assert (terms.uses, terms.last_day) == ("0 de 50", datetime(2026, 3, 31).date())
