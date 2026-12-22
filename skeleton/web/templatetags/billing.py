"""Template filters of the billing pages (#404)."""

from decimal import Decimal

from django import template
from django.utils.formats import number_format

from skeleton.common.money import exponent, format_amount, format_micros

register = template.Library()
# How each currency is written before the amount; any other one keeps its code after it.
SYMBOLS = {"BRL": "R$", "USD": "US$", "EUR": "€", "GBP": "£"}
GIB = 1024**3
MIB = 1024**2


@register.filter
def money(amount, currency):
    """``4990`` and ``"BRL"`` → ``49,90 BRL`` in the person's locale."""
    try:
        places = exponent(currency)
        text = format_amount(int(amount), currency)
    except (TypeError, ValueError, Exception):  # noqa: BLE001 - a bad value renders as itself
        return amount
    return f"{number_format(Decimal(text), decimal_pos=places, use_l10n=True, force_grouping=True)} {currency}"


@register.filter
def gigabytes(value):
    if value is None:
        return value
    return number_format(Decimal(int(value)) / Decimal(1024**3), decimal_pos=2, use_l10n=True)


@register.filter
def megabytes(value):
    """Bytes as whole MB (1 MB = 1_048_576 bytes), rounded up: ``1.024`` in the person's locale (#1040)."""
    if value is None:
        return value
    return number_format(-(-int(value) // 1_048_576), decimal_pos=0, use_l10n=True, force_grouping=True)


@register.filter
def money_micros(micros, currency):
    """Millionths of the minor unit and the currency → ``0,0005 BRL`` (the price of one MB, #1040)."""
    try:
        return f"{format_micros(int(micros), currency)} {currency}"
    except (TypeError, ValueError, Exception):  # noqa: BLE001 - a bad value renders as itself
        return micros


@register.filter
def price(amount, currency):
    """``29900`` and ``"BRL"`` → ``R$ 299,00``, as a person reads a price (#1489).

    For the organization's own screens; the platform's, which mix currencies, keep ``money``.
    """
    if isinstance(amount, int) and amount < 0:
        return f"−{price(-amount, currency)}"
    symbol = SYMBOLS.get(currency)
    text = str(money(amount, currency))
    return f"{symbol} {text.removesuffix(f' {currency}')}" if symbol and text.endswith(f" {currency}") else text


@register.filter
def price_gb(micros, currency):
    """Millionths of the minor unit per MB as the price of one GB: ``50000`` → ``R$ 0,51`` (#1489).

    A price that does not reach one minor unit per GB keeps every digit, never ``R$ 0,00``.
    """
    try:
        amount = Decimal(int(micros)) * 1024 / 1_000_000
    except (TypeError, ValueError):
        return micros
    whole = int(amount.to_integral_value(rounding="ROUND_HALF_UP"))
    return price(whole, currency) if whole or not micros else money_micros(int(micros) * 1024, currency)


@register.filter
def space(value):
    """Bytes as people read a disk (#1489): ``5 GB``, ``2,1 GB``, and ``512 MB`` below one GB."""
    if value is None:
        return value
    value = int(value)
    if abs(value) < GIB:
        return f"{number_format(-(-value // MIB), decimal_pos=0, use_l10n=True, force_grouping=True)} MB"
    amount = (Decimal(value) / GIB).quantize(Decimal("0.1"), rounding="ROUND_HALF_UP")
    places = 0 if amount == amount.to_integral_value() else 1
    return f"{number_format(amount, decimal_pos=places, use_l10n=True, force_grouping=True)} GB"
