"""Amounts and codes of the ledger in the page (#549, #959).

Amounts are integers of the minor unit shown in the locale's format; codes (an account's kind, a
settlement's method…) are shown by their translated label, never as the stored code.
"""

from decimal import Decimal

from django import template
from django.utils.formats import number_format

from skeleton.common.money import exponent, format_amount

register = template.Library()


@register.filter
def money(amount: object, currency: str = "BRL") -> str:
    """``123456`` BRL → ``1.234,56`` in pt-BR; no float on the way."""
    if amount is None or amount == "":
        return "—"
    text = format_amount(int(amount), currency)  # type: ignore[call-overload]
    return number_format(Decimal(text), decimal_pos=exponent(currency), use_l10n=True, force_grouping=True)


def _labels() -> dict[str, dict[str, object]]:
    from ..models import Account, Book, Entry, RecurringTitle, Settlement, Title

    return {
        "kind": dict(Account.Kind.choices),
        "entry_kind": dict(Entry.Kind.choices),
        "method": dict(Settlement.Method.choices),
        "frequency": dict(RecurringTitle.Frequency.choices),
        "direction": dict(Title.Direction.choices),
        "basis": dict(Book.Basis.choices),
    }


@register.filter
def ledger_label(code: object, domain: str) -> object:
    """``{{ account.kind|ledger_label:"kind" }}``: the label of a ledger code; an unknown code stays as is."""
    if code is None or code == "":
        return "—"
    return _labels().get(str(domain), {}).get(str(code), str(code))
