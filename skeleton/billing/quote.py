"""What a choice of packages costs before anything is contracted (#1039): the signup's summary.

``quote`` reads the current price of the base package and of each add-on in the currency, and
a voucher code through ``vouchers.preview`` (never redeemed, counted nor rate limited), and
``compose`` turns them into a ``Quote`` without reading anything (testable without a database):

- the monthly total is the sum of the packages' prices (each line is one package, every month);
- the allowance is the base package's members and MB plus each add-on's
  (``skeleton.system.product_packages.included_members``/``included_storage_bytes``), and the
  prices above it are the base package's (``extra_member_amount``, ``extra_storage_mb_micros``);
- the free period is ``SKELETON_BILLING_FREE_MONTHS`` months from now (none when the free period
  requires a payment method: a new organization has none), ending on the same day of the month;
  the first invoice is at its end (now without it) and the billing day is today's;
- a voucher's discount is what the renewals would discount from the total
  (``vouchers.compute_voucher_discounts``), for its months (``None``: indefinitely); a trial
  extension moves the end of the free period, and the billing day with it.

A package without a price in the currency is refused with ``no_price`` on its field (``bundle``
for the base package, ``addons`` for an add-on); a voucher that would not be accepted with the
neutral ``invalid_voucher`` on ``voucher``. Nothing here decides what is charged: the engine
does, with the same prices, when the packages are contracted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.common import money

from . import engine
from .periods import add_months, require_aware


@dataclass(frozen=True)
class QuoteLine:
    code: str
    name: str
    kind: str  # "base_plan" | "addon"
    amount: int  # Monthly, in minor units.


@dataclass(frozen=True)
class Quote:
    currency: str
    lines: tuple[QuoteLine, ...]
    monthly_total: int  # The sum of the lines.
    included_members: int | None  # Base plus add-ons; None: no limit by the packages.
    included_storage_bytes: int | None  # None: the instance default.
    extra_member_amount: int | None  # Of the base package; None: members stop at the allowance.
    extra_storage_mb_micros: int | None  # Millionths of the minor unit per MB; None: storage stops.
    discount_percent_bp: int | None  # A percent voucher, in basis points.
    discount_months: int | None  # Invoices the discount covers; None: indefinitely (or no voucher).
    free_until: datetime | None  # The end of the free period; None without free months.
    first_invoice_at: datetime
    billing_day: int
    voucher_code: str = ""
    voucher_summary: str = ""  # "20% por 3 meses" (``vouchers.describe``).
    discount_amount: int = 0  # Monthly discount on the total while the voucher lasts.

    @property
    def discounted_total(self) -> int:
        return self.monthly_total - self.discount_amount

    @property
    def included_storage_mb(self) -> int | None:
        from skeleton.system.product_packages import MB

        return None if self.included_storage_bytes is None else self.included_storage_bytes // MB

    @property
    def extra_storage_mb_text(self) -> str:
        """The price of one MB above the allowance as a person reads it (``"0,0005"``), or ``""``."""
        if self.extra_storage_mb_micros is None:
            return ""
        return money.format_micros(self.extra_storage_mb_micros, self.currency)


def _no_price(field: str) -> ValidationError:
    message = gettext("Este pacote não tem preço na moeda da organização.")
    return ValidationError({field: ValidationError(message, code="no_price")})


def signup_free_months() -> int:
    """The free months of a new organization: ``free_months()``, none when a payment method is required first."""
    if bool(getattr(settings, "SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD", False)):
        return 0
    return engine.free_months()


def compose(
    *,
    currency: str,
    base: Any,
    base_price: Any,
    addons: Sequence[tuple[Any, Any]] = (),
    voucher: Any = None,
    free_months: int,
    now: datetime,
) -> Quote:
    """The quote of ``base`` (with ``base_price``) and ``addons`` (``(bundle, price)`` pairs); reads nothing.

    ``voucher`` is an accepted ``Voucher`` (``vouchers.preview``) or ``None``. The prices need
    ``unit_amount``, ``extra_member_amount``, ``extra_storage_mb_micros`` and ``product.code``.
    """
    from skeleton.system.product_packages import Packages, included_members, included_storage_bytes

    from .engine import LineDraft
    from .vouchers import compute_voucher_discounts, describe

    now = require_aware(now)
    pairs = [(base, base_price, "base_plan"), *((bundle, price, "addon") for bundle, price in addons)]
    lines = tuple(
        QuoteLine(code=bundle.code, name=bundle.label, kind=kind, amount=price.unit_amount)
        for bundle, price, kind in pairs
    )
    total = sum(line.amount for line in lines)
    packages = Packages(base=base, addons=tuple(bundle for bundle, _price in addons))
    free_until = add_months(now, free_months) if free_months > 0 else None
    billing_day = now.day
    percent = months = None
    code = summary = ""
    discount = 0
    if voucher is not None:
        terms = describe(voucher)
        code, summary = terms.code, terms.summary
        if voucher.kind == "trial_extension":
            if free_until is not None:
                free_until += timedelta(days=voucher.value)
                billing_day = free_until.day  # The engine moves the billing day with the trial's end.
        else:
            months = terms.months
            if voucher.kind == "percent":
                percent = voucher.value
            drafts = [
                LineDraft(
                    kind="subscription", description=line.name, amount=line.amount, unit_amount=line.amount, price=price
                )
                for line, (_bundle, price, _kind) in zip(lines, pairs, strict=True)
            ]
            spec = (voucher.code, voucher.kind, voucher.value, list(voucher.applies_to or ()))
            discount = compute_voucher_discounts(drafts, [spec])[0]
    return Quote(
        currency=currency,
        lines=lines,
        monthly_total=total,
        included_members=included_members(packages),
        included_storage_bytes=included_storage_bytes(packages),
        extra_member_amount=base_price.extra_member_amount,
        extra_storage_mb_micros=base_price.extra_storage_mb_micros,
        discount_percent_bp=percent,
        discount_months=months,
        free_until=free_until,
        first_invoice_at=free_until or now,
        billing_day=billing_day,
        voucher_code=code,
        voucher_summary=summary,
        discount_amount=discount,
    )


def quote(*, base: Any, addons: Sequence[Any] = (), currency: str, voucher_code: str = "", now: datetime) -> Quote:
    """The quote of contracting ``base`` and ``addons`` in ``currency`` now, for an organization to be created.

    Reads the current prices and the voucher (global rows); writes nothing. See the module docstring.
    """
    from .packages import current_price
    from .vouchers import normalize, preview

    base_price = current_price(base, currency)
    if base_price is None:
        raise _no_price("bundle")
    pairs = []
    for addon in addons:
        price = current_price(addon, currency)
        if price is None:
            raise _no_price("addons")
        pairs.append((addon, price))
    months = signup_free_months()
    voucher = None
    if normalize(voucher_code):
        try:
            voucher = preview(voucher_code, currency=currency, trialing=months > 0, now=now)
        except ValidationError as refused:
            raise ValidationError({"voucher": refused.error_dict["code"]}) from None
    return compose(
        currency=currency,
        base=base,
        base_price=base_price,
        addons=pairs,
        voucher=voucher,
        free_months=months,
        now=now,
    )
