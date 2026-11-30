"""The signup's quote (#1039): ``compose`` is pure over packages, prices and an accepted voucher.

The epic's example (#1031): base package *Essencial* 99,00/month with 5 users and 1.024 MB (an
extra user 15,00, an extra MB 0,0005) and the add-on *Relatórios* 30,00/month with +2 users and
+512 MB: 129,00 per month; a voucher of 20% for 3 months leaves 103,20 in the first three.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

from skeleton.billing.models import Voucher
from skeleton.billing.quote import compose
from skeleton.system.product_packages import MB

NOV20 = datetime(2026, 11, 20, 14, 30, tzinfo=UTC)


def package(code, *, kind="base", members=None, storage_mb=None):
    return SimpleNamespace(
        code=code,
        label=code.title(),
        kind=kind,
        included_members=members,
        included_storage_bytes=None if storage_mb is None else storage_mb * MB,
    )


def price(code, amount, *, extra_member=None, extra_mb_micros=None):
    return SimpleNamespace(
        unit_amount=amount,
        extra_member_amount=extra_member,
        extra_storage_mb_micros=extra_mb_micros,
        product=SimpleNamespace(code=code),
    )


ESSENCIAL = package("essencial", members=5, storage_mb=1024)
ESSENCIAL_PRICE = price("essencial", 9900, extra_member=1500, extra_mb_micros=50_000)
RELATORIOS = package("relatorios", kind="addon", members=2, storage_mb=512)
ARQUIVO = package("arquivo", kind="addon", storage_mb=2048)


def voucher(kind="percent", value=2000, *, duration="repeating", cycles=3, applies_to=()):
    return Voucher(
        code="BOASVINDAS",
        kind=kind,
        value=value,
        duration=duration,
        duration_cycles=cycles if duration == "repeating" else None,
        applies_to=list(applies_to),
    )


def quote(*, addons=(), voucher=None, free_months=1, now=NOV20, base=ESSENCIAL, base_price=ESSENCIAL_PRICE):
    return compose(
        currency="BRL",
        base=base,
        base_price=base_price,
        addons=addons,
        voucher=voucher,
        free_months=free_months,
        now=now,
    )


def test_base_and_two_addons_add_up_the_total_and_the_allowance():
    result = quote(addons=[(RELATORIOS, price("relatorios", 3000)), (ARQUIVO, price("arquivo", 2500))])
    assert [(line.code, line.kind, line.amount) for line in result.lines] == [
        ("essencial", "base_plan", 9900),
        ("relatorios", "addon", 3000),
        ("arquivo", "addon", 2500),
    ]
    assert result.monthly_total == 15400 and result.discounted_total == 15400
    # Members: 5 + 2 (the archive adds none); MB: 1.024 + 512 + 2.048.
    assert result.included_members == 7
    assert result.included_storage_bytes == 3584 * MB and result.included_storage_mb == 3584
    # The prices above the allowance are the base package's.
    assert (result.extra_member_amount, result.extra_storage_mb_micros) == (1500, 50_000)
    assert result.extra_storage_mb_text == "0,0005"
    assert result.discount_percent_bp is None and result.voucher_code == ""


def test_a_base_without_allowance_does_not_limit_and_add_ons_do_not_add_to_nothing():
    open_base = package("livre")
    result = quote(base=open_base, base_price=price("livre", 0), addons=[(RELATORIOS, price("relatorios", 3000))])
    assert result.included_members is None and result.included_storage_bytes is None
    assert result.extra_member_amount is None and result.extra_storage_mb_text == ""


def test_the_free_month_ends_on_the_same_day_and_sets_the_billing_day():
    result = quote()
    assert result.free_until == datetime(2026, 12, 20, 14, 30, tzinfo=UTC)
    assert result.first_invoice_at == result.free_until and result.billing_day == 20


def test_a_signup_on_the_31st_has_its_first_invoice_on_the_last_day_of_february():
    for year, last in ((2027, 28), (2028, 29)):
        result = quote(now=datetime(year, 1, 31, 9, 0, tzinfo=UTC))
        assert result.first_invoice_at == datetime(year, 2, last, 9, 0, tzinfo=UTC)
        assert result.billing_day == 31  # Then back to the 31st (31/03).


def test_without_free_months_the_first_invoice_is_now():
    result = quote(free_months=0)
    assert result.free_until is None and result.first_invoice_at == NOV20 and result.billing_day == 20


def test_the_epic_example_a_percent_voucher_for_three_months():
    result = quote(addons=[(RELATORIOS, price("relatorios", 3000))], voucher=voucher())
    assert result.monthly_total == 12900
    assert result.discount_percent_bp == 2000 and result.discount_months == 3
    assert result.discount_amount == 2580 and result.discounted_total == 10320
    assert result.voucher_code == "BOASVINDAS" and result.voucher_summary == "20% por 3 meses"


def test_a_percent_voucher_indefinitely_and_one_restricted_to_a_product():
    forever = quote(voucher=voucher(duration="forever"))
    assert forever.discount_months is None and forever.discount_percent_bp == 2000
    assert forever.discounted_total == 7920 and forever.voucher_summary == "20% por tempo indeterminado"
    only_addon = quote(
        addons=[(RELATORIOS, price("relatorios", 3000))], voucher=voucher(value=5000, applies_to=["relatorios"])
    )
    assert only_addon.discount_amount == 1500 and only_addon.discounted_total == 11400


def test_fixed_and_free_cycle_vouchers_are_capped_by_the_total():
    fixed = Voucher(code="DEZ", kind="fixed", value=20000, currency="BRL", duration="once", applies_to=[])
    result = quote(voucher=fixed)
    assert result.discount_amount == 9900 and result.discounted_total == 0 and result.discount_months == 1
    assert result.discount_percent_bp is None
    free = quote(voucher=voucher(kind="free_cycles", value=0, cycles=2))
    assert free.discounted_total == 0 and free.discount_months == 2


def test_a_trial_extension_moves_the_first_invoice_and_the_billing_day():
    extension = Voucher(code="MAIS", kind="trial_extension", value=15, duration="once", applies_to=[])
    result = quote(voucher=extension)
    assert result.free_until == datetime(2027, 1, 4, 14, 30, tzinfo=UTC)
    assert result.billing_day == 4 and result.discount_amount == 0 and result.discount_months is None
    assert result.voucher_summary == "15 dias a mais de avaliação"
