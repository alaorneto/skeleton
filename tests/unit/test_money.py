"""Money in integer minor units, half-up rounding and invoice number format (#394, #541)."""

import pytest
from django.core.exceptions import ValidationError

from skeleton.billing.numbering import format_number
from skeleton.common import money


def test_scale_rounds_half_up_away_from_zero(subtests):
    cases = [
        # (amount, numerator, denominator, expected)
        (1000, 15, 30, 500),  # Half a month of 10.00.
        (1000, 1, 3, 333),  # 333.33… rounds down.
        (1000, 2, 3, 667),  # 666.66… rounds up.
        (5, 1, 2, 3),  # 2.5 rounds half-up.
        (-5, 1, 2, -3),  # A discount rounds like the charge it offsets.
        (-1000, 1, 3, -333),
        (2999, 31, 31, 2999),  # A whole period is the whole amount.
        (2999, 0, 31, 0),
        (10**15, 29, 31, 935483870967742),  # No float precision loss.
    ]
    for amount, numerator, denominator, expected in cases:
        with subtests.test(amount=amount, numerator=numerator, denominator=denominator):
            assert money.scale(amount, numerator, denominator) == expected


def test_percent_uses_basis_points(subtests):
    for amount, points, expected in [(1999, 1000, 200), (1999, 10000, 1999), (1999, 0, 0), (1, 5000, 1)]:
        with subtests.test(amount=amount, points=points):
            assert money.percent(amount, points) == expected


def test_non_integer_amounts_and_bad_ratios_are_refused():
    with pytest.raises(TypeError):
        money.scale(10.5, 1, 2)
    with pytest.raises(TypeError):
        money.scale(True, 1, 2)
    with pytest.raises(ValueError):
        money.scale(10, 1, 0)
    with pytest.raises(ValueError):
        money.scale(10, -1, 2)


def test_currency_exponents_parse_and_format(subtests):
    cases = [
        ("BRL", "12.34", 1234, "12.34"),
        ("BRL", "0.05", 5, "0.05"),
        ("JPY", "1500", 1500, "1500"),
        ("KWD", "1.250", 1250, "1.250"),
        ("USD", "-3.10", -310, "-3.10"),
    ]
    for currency, text, minor, formatted in cases:
        with subtests.test(currency=currency, text=text):
            assert money.parse(text, currency) == minor
            assert money.format_amount(minor, currency) == formatted


def test_unsupported_currency_and_extra_decimals_are_refused(subtests):
    for currency in ("brl", "XXX", "BR", "", None):
        with subtests.test(currency=currency), pytest.raises(ValidationError):
            money.validate_currency(currency)
    for text, currency in [("12.345", "BRL"), ("1.5", "JPY"), ("abc", "BRL"), ("NaN", "BRL"), ("Infinity", "USD")]:
        with subtests.test(text=text, currency=currency), pytest.raises(ValidationError):
            money.parse(text, currency)


def test_micros_parse_and_format(subtests):
    """Prices below the minor unit (#1035): millionths of the minor unit, typed with up to exponent + 6 places."""
    assert money.MICROS == 1_000_000
    cases = [
        ("0,0005", "BRL", 50_000),
        ("0.0005", "BRL", 50_000),
        ("1", "JPY", 1_000_000),
        ("1,00", "BRL", 100_000_000),
        ("0,00000001", "BRL", 1),
        ("1.234,5", "BRL", 123_450_000_000),
        ("R$ 0,25", "BRL", 25_000_000),
        ("0,000001", "JPY", 1),
    ]
    for text, currency, micros in cases:
        with subtests.test(text=text, currency=currency):
            assert money.parse_micros(text, currency) == micros
    formatted = [
        (50_000, "BRL", "0,0005"),
        (100_000_000, "BRL", "1,00"),
        (1, "BRL", "0,00000001"),
        (123_450_000_000, "BRL", "1234,50"),
        (0, "BRL", "0,00"),
        (1_000_000, "JPY", "1"),
        (500_000, "JPY", "0,5"),
        (1_250_000_000, "KWD", "1,250"),
    ]
    for micros, currency, text in formatted:
        with subtests.test(micros=micros, currency=currency):
            assert money.format_micros(micros, currency) == text
    for text, currency in [("0,0005", "BRL"), ("12,345678", "BRL"), ("0,5", "JPY"), ("1234,56", "BRL"), ("7", "KWD")]:
        with subtests.test(round_trip=text, currency=currency):
            assert money.format_micros(money.parse_micros(text, currency), currency) in (text, f"{text},000")


def test_micros_refuse_extra_places_negative_and_garbage(subtests):
    for text, currency in [
        ("0,000000001", "BRL"),  # Nine places: BRL takes up to eight (2 + 6).
        ("0,0000001", "JPY"),
        ("-0,0005", "BRL"),
        ("abc", "BRL"),
        ("", "BRL"),
        ("1,2,3", "BRL"),
        ("NaN", "BRL"),
        ("1e3", "BRL"),
    ]:
        with subtests.test(text=text, currency=currency), pytest.raises(ValidationError):
            money.parse_micros(text, currency)
    # The MB price takes up to six places (#1031): seven are refused in BRL, six are not.
    assert money.parse_micros("0,000001", "BRL", max_places=6) == 100
    with pytest.raises(ValidationError) as refused:
        money.parse_micros("0,0000001", "BRL", max_places=6)
    assert refused.value.code == "too_many_places" and "6" in refused.value.messages[0]
    with pytest.raises(ValidationError):
        money.parse_micros("1", "XXX")
    with pytest.raises(TypeError):
        money.format_micros(1.5, "BRL")


def test_invoice_number_format(settings):
    settings.SKELETON_BILLING_INVOICE_PREFIX = ""
    assert format_number(2026, 7) == "2026-000007"
    settings.SKELETON_BILLING_INVOICE_PREFIX = "ACME-"
    assert format_number(2026, 1234567) == "ACME-2026-1234567"


def test_billing_check_requires_the_keyring_only_when_enabled(settings):
    from skeleton.billing.checks import billing_checks

    settings.SKELETON_BILLING_ENABLED = False
    settings.BILLING_ENCRYPTION_KEYS = []
    assert billing_checks() == []
    settings.SKELETON_BILLING_ENABLED = True
    [error] = billing_checks()
    assert error.id == "skeleton.E037" and "BILLING_ENCRYPTION_KEYS" in error.msg
    settings.BILLING_ENCRYPTION_KEYS = ["ZmFrZS1rZXktZm9yLWEtdGVzdC1vbmx5LTMyLWJ5dGU="]
    assert billing_checks() == []


def test_the_historical_billing_path_reexports_the_same_objects():
    from skeleton.billing import money as historical

    for name in historical.__all__:
        assert getattr(historical, name) is getattr(money, name), name
    assert set(historical.__all__) >= {"parse", "format_amount", "scale", "percent", "validate_currency", "exponent"}
