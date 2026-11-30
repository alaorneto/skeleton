"""Template filters of the billing pages (#404)."""

from decimal import Decimal

from django import template
from django.utils.formats import number_format

from skeleton.common.money import exponent, format_amount, format_micros

register = template.Library()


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
