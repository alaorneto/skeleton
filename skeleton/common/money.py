"""Money as integers in the currency's minor unit (#394; shared by every subsystem since #541).

Amounts are never ``float``: a value is an ``int`` of minor units (cents for BRL, yen for
JPY) and the currency says how many decimal places it has. Rounding is half-up, away from
zero for negative amounts (a discount line rounds like the charge it offsets).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

# ISO 4217 minor-unit exponents of the currencies a price may use. A currency outside this
# table is refused: guessing two decimals would misprice JPY or KWD by a factor of 100.
CURRENCY_EXPONENTS = {
    "ARS": 2,
    "AUD": 2,
    "BRL": 2,
    "CAD": 2,
    "CHF": 2,
    "CLP": 0,
    "COP": 2,
    "EUR": 2,
    "GBP": 2,
    "JPY": 0,
    "KRW": 0,
    "KWD": 3,
    "MXN": 2,
    "PEN": 2,
    "PYG": 0,
    "USD": 2,
    "UYU": 2,
}
_CODE = re.compile(r"[A-Z]{3}\Z")


def validate_currency(code: str) -> str:
    """Return ``code`` when it is a supported ISO 4217 currency; otherwise ValidationError."""
    if not isinstance(code, str) or not _CODE.match(code) or code not in CURRENCY_EXPONENTS:
        raise ValidationError(gettext("Moeda não suportada: use um código ISO 4217 da tabela de moedas."))
    return code


def exponent(currency: str) -> int:
    return CURRENCY_EXPONENTS[validate_currency(currency)]


def _require_int(value: object, name: str) -> int:
    if type(value) is not int:
        raise TypeError(f"{name} must be an int of minor units (got {type(value).__name__}).")
    return value


def scale(amount: int, numerator: int, denominator: int) -> int:
    """``amount × numerator / denominator`` rounded half-up (away from zero)."""
    amount = _require_int(amount, "amount")
    numerator = _require_int(numerator, "numerator")
    denominator = _require_int(denominator, "denominator")
    if denominator <= 0:
        raise ValueError("denominator must be positive.")
    if numerator < 0:
        raise ValueError("numerator must not be negative.")
    magnitude = (abs(amount) * numerator * 2 + denominator) // (2 * denominator)
    return -magnitude if amount < 0 else magnitude


def percent(amount: int, basis_points: int) -> int:
    """``basis_points`` hundredths of a percent of ``amount`` (10000 = 100%), half-up."""
    return scale(amount, basis_points, 10000)


def parse(text: str, currency: str) -> int:
    """Minor units of a decimal string such as ``"12.34"``; more decimals than the currency is refused."""
    places = exponent(currency)
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        raise ValidationError(gettext("Valor inválido.")) from None
    if not value.is_finite():
        raise ValidationError(gettext("Valor inválido."))
    minor = value.scaleb(places)
    if minor != minor.to_integral_value():
        raise ValidationError(gettext("O valor tem mais casas decimais que a moeda permite."))
    return int(minor)


_LOCAL_GROUPED = re.compile(r"-?\d{1,3}(\.\d{3})+(,\d+)?\Z")
_LOCAL_PLAIN = re.compile(r"-?\d+(,\d+)?\Z")
_DOT_DECIMAL = re.compile(r"-?\d+\.\d{1,2}\Z")


def parse_localized(text: str, currency: str) -> int:
    """Minor units of an amount typed the Brazilian way (#954): comma for decimals, dot for thousands.

    ``1.234,56``, ``1234,56``, ``1234`` and, for pasted values, ``1234.56`` (a dot followed by one
    or two digits) are accepted; ``1.234`` (thousands without decimals) is 1234. Anything else is
    refused with the format expected, never guessed.
    """
    value = str(text).strip().replace(" ", "").replace("\u00a0", "")
    for prefix in ("R$", currency):
        if value.upper().startswith(prefix.upper()):
            value = value[len(prefix) :]
    if _LOCAL_GROUPED.match(value) or _LOCAL_PLAIN.match(value):
        value = value.replace(".", "").replace(",", ".")
    elif not _DOT_DECIMAL.match(value):
        raise ValidationError(gettext("Use vírgula para os centavos e ponto para o milhar, como 1.234,56."))
    return parse(value, currency)


def format_localized(amount: int, currency: str) -> str:
    """``amount`` as a person types it back (``123456`` BRL → ``"1.234,56"``), without the currency."""
    plain = format_amount(amount, currency)
    sign = "-" if plain.startswith("-") else ""
    whole, _, cents = plain.lstrip("-").partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return sign + ".".join(groups) + ("," + cents if cents else "")


MICROS = 1_000_000  # Millionths of the minor unit: 1_000_000 is one cent in BRL (#1035).
_MICROS_TEXT = re.compile(r"\d+([.,]\d+)?\Z")
_MICROS_GROUPED = re.compile(r"\d{1,3}(\.\d{3})+,\d+\Z")


def parse_micros(text: str, currency: str, *, max_places: int | None = None) -> int:
    """Millionths of the minor unit of a small price typed by a person (#1035).

    ``"0,0005"`` BRL is 50_000 (0.05 cent). The decimal separator is a comma or a dot; dots before
    a comma are thousands (``1.234,5``). Up to ``exponent + 6`` decimal places (what a micro
    holds), or ``max_places`` when the page asks for fewer (the MB price takes six, #1031); a
    negative or more precise value is refused with the format expected, never rounded.
    """
    places = exponent(currency) + 6
    allowed = places if max_places is None else min(max_places, places)
    value = str(text).strip().replace(" ", "").replace("\u00a0", "")
    for prefix in ("R$", currency):
        if value.upper().startswith(prefix.upper()):
            value = value[len(prefix) :]
    if _MICROS_GROUPED.match(value):
        value = value.replace(".", "")
    elif not _MICROS_TEXT.match(value):
        raise ValidationError(gettext("Use só dígitos e vírgula para as casas decimais, como 0,0005."))
    number = Decimal(value.replace(",", "."))
    if number != number.quantize(Decimal(1).scaleb(-allowed)):
        raise ValidationError(
            gettext("Use até %(places)d casas decimais, como 0,0005.") % {"places": allowed},
            code="too_many_places",
        )
    return int(number.scaleb(places))


def format_micros(micros: int, currency: str) -> str:
    """``micros`` as a person types it back: ``50_000`` BRL → ``"0,0005"``, ``100_000_000`` → ``"1,00"``.

    Keeps the places of the currency and no trailing zero beyond them, without thousands
    separators, so ``parse_micros`` reads it back to the same value.
    """
    micros = _require_int(micros, "micros")
    places = exponent(currency)
    sign = "-" if micros < 0 else ""
    digits = str(abs(micros)).rjust(places + 7, "0")
    whole, fraction = digits[: -(places + 6)], digits[-(places + 6) :]
    fraction = fraction[:places] + fraction[places:].rstrip("0")
    return sign + whole + ("," + fraction if fraction else "")


def format_amount(amount: int, currency: str) -> str:
    """Plain decimal text of ``amount`` (``1234`` BRL → ``"12.34"``); locale formatting is the template's."""
    amount = _require_int(amount, "amount")
    places = exponent(currency)
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount)).rjust(places + 1, "0")
    if not places:
        return f"{sign}{digits}"
    return f"{sign}{digits[:-places]}.{digits[-places:]}"
