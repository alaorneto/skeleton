"""Vouchers (#397): a code the platform creates and an organization redeems.

| Kind | ``value`` | Effect |
|---|---|---|
| ``percent`` | basis points (10000 = 100%) | Discount on the eligible lines of each covered renewal |
| ``fixed`` | minor units of ``currency`` | Fixed discount on each covered renewal, never above the eligible lines |
| ``free_cycles`` | ignored | The eligible lines of ``duration_cycles`` renewals cost nothing |
| ``trial_extension`` | days | Extends the current trial once; the subscription must be trialing |

``duration`` says how many renewals a discount covers: ``once`` (one), ``repeating``
(``duration_cycles``) or ``forever``. ``applies_to`` lists product codes; empty means every
product. Discounts apply to renewal invoices, as the last line source, so the total never goes
below zero (the discount is capped by the eligible charges and by the invoice's charges).

Every invoice is a monthly renewal (#1036), so a renewal is a month: ``repeating`` with 3
cycles is "3 months" and ``forever`` is "indefinitely" (``describe`` says it for the pages). A
redemption covers the invoices issued after it, never one already issued.

A voucher may be restricted to one organization (``restricted_organization``, #1038). Redeeming
checks validity, the restriction, the redemption limit (under the voucher's row lock, so the
last use has one winner), one redemption per organization and the currency of a fixed voucher.
A code that does not exist, is inactive, expired, exhausted, meant for another organization or
does not fit answers the same ``invalid_voucher``, and attempts are rate limited per
organization and per person.

``preview`` answers whether a code would be accepted, for a page that shows the discount before
anything is written (the signup's summary, #1039): the same checks as ``redeem`` but without the
row lock, without counting a use and without the rate limit (the final ``redeem`` applies it).
At the signup there is no organization yet, so a voucher restricted to one is always refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils.translation import gettext, ngettext

from skeleton.common import money

from .engine import (
    LineDraft,
    _invalid,
    _now,
    current_subscription,
    forget,
    register_after_renewal,
    register_line_source,
)

ATTEMPTS_PER_HOUR = 10
DISCOUNT_ORDER = 900  # After every charge source.


def normalize(code: str) -> str:
    return "".join(str(code or "").split()).upper()


def _refused() -> ValidationError:
    return _invalid("code", gettext("Voucher inválido."), "invalid_voucher")


def _throttle(organization_id: Any, user: Any) -> None:
    from skeleton.common.ratelimit import hit

    keys = [f"billing:voucher:org:{organization_id}"]
    if user is not None and getattr(user, "pk", None):
        keys.append(f"billing:voucher:user:{user.pk}")
    for key in keys:
        if not hit(key, limit=ATTEMPTS_PER_HOUR, window_s=3600).allowed:
            raise _invalid("code", gettext("Muitas tentativas. Tente de novo mais tarde."), "too_many_attempts")


def redeem(code: str, *, user: Any = None, now: datetime | None = None) -> Any:
    """Redeem ``code`` for the current organization's subscription; returns the redemption."""
    from .models import Subscription, Voucher, VoucherRedemption

    now = _now(now)
    subscription = current_subscription(lock=True)
    if subscription is None:
        raise _invalid("code", gettext("Assine um plano antes de usar um voucher."), "no_subscription")
    _throttle(subscription.organization_id, user)
    voucher = Voucher.objects.select_for_update().filter(code=normalize(code)).first()
    if voucher is not None and voucher.restricted_organization_id not in (None, subscription.organization_id):
        raise _refused()  # Meant for another organization: the same answer as a code that does not exist.
    if voucher is not None and VoucherRedemption.objects.filter(voucher=voucher).exists():
        raise _invalid("code", gettext("Este voucher já foi usado nesta organização."), "already_redeemed")
    if voucher is None or not voucher.usable(now=now):
        raise _refused()
    if voucher.kind == Voucher.Kind.FIXED and voucher.currency != subscription.currency:
        raise _refused()
    if voucher.kind == Voucher.Kind.TRIAL_EXTENSION and subscription.status != Subscription.Status.TRIALING:
        raise _refused()
    voucher.redemption_count += 1
    voucher.save(update_fields={"redemption_count"})
    redemption = VoucherRedemption(
        organization_id=subscription.organization_id,
        voucher=voucher,
        subscription=subscription,
        redeemed_at=now,
        remaining_cycles=voucher.covered_cycles(),
    )
    if voucher.kind == Voucher.Kind.TRIAL_EXTENSION:
        _extend_trial(subscription, days=voucher.value)
        redemption.remaining_cycles = 0
    redemption.save()
    forget()
    return redemption


def preview(
    code: str,
    *,
    organization_id: Any = None,
    currency: str | None = None,
    trialing: bool = False,
    now: datetime | None = None,
) -> Any:
    """The voucher ``code`` would be accepted for ``organization_id`` (``None``: an organization to be created).

    Returns the ``Voucher`` (read only, never locked or counted). Refused with the neutral
    ``invalid_voucher`` when it does not exist, is not usable now, is restricted to another
    organization (to any, without ``organization_id``), is fixed in another ``currency`` than the
    one given, or extends a trial that will not exist (``trialing`` false). Whether the
    organization already used it is ``redeem``'s check: it reads the organization's rows.
    """
    from .models import Voucher

    now = _now(now)
    voucher = Voucher.objects.filter(code=normalize(code)).first()
    if voucher is None or not voucher.usable(now=now):
        raise _refused()
    if voucher.restricted_organization_id is not None and voucher.restricted_organization_id != organization_id:
        raise _refused()
    if voucher.kind == Voucher.Kind.FIXED and currency is not None and voucher.currency != currency:
        raise _refused()
    if voucher.kind == Voucher.Kind.TRIAL_EXTENSION and not trialing:
        raise _refused()
    return voucher


@dataclass(frozen=True)
class VoucherTerms:
    """A voucher as a page shows it (#1038): built by ``describe``, never read back."""

    code: str
    kind: str
    discount: str  # "20%", "10,00 BRL", "Grátis", "30 dias".
    months: int | None  # Invoices covered; None: indefinitely; 0: a trial extension.
    duration: str  # "3 meses", "Indeterminado" or "" (trial extension).
    summary: str  # "20% por 3 meses", "20% por tempo indeterminado".
    restricted_organization_id: UUID | None
    organization_name: str  # Of the restriction, when known; "" for any organization.
    uses: str  # "12 de 50" or "12".
    max_redemptions: int | None
    redemption_count: int
    valid_until: datetime | None  # The first instant it no longer may be used.
    last_day: date | None  # The last UTC day it may be used.
    applies_to: tuple[str, ...]
    is_active: bool


def _percent_text(basis_points: int) -> str:
    text = f"{Decimal(basis_points) / 100:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",") + "%"


def _months_text(months: int) -> str:
    return ngettext("%(months)d mês", "%(months)d meses", months) % {"months": months}


def describe(voucher: Any, *, organization: Any = None) -> VoucherTerms:
    """The terms of ``voucher`` in words (pure: reads no row).

    The restricted organization's name comes from ``organization`` or from the relation when it
    was loaded (``select_related``); otherwise the name is empty and the id still says there is one.
    """
    from .models import Voucher

    kind = voucher.kind
    if kind == Voucher.Kind.PERCENT:
        discount = _percent_text(voucher.value)
    elif kind == Voucher.Kind.FIXED:
        discount = f"{money.format_localized(voucher.value, voucher.currency)} {voucher.currency}"
    elif kind == Voucher.Kind.FREE_CYCLES:
        discount = gettext("Grátis")
    else:
        discount = ngettext("%(days)d dia", "%(days)d dias", voucher.value) % {"days": voucher.value}
    if kind == Voucher.Kind.TRIAL_EXTENSION:
        months: int | None = 0
        duration = ""
        summary = gettext("%(days)s a mais de avaliação") % {"days": discount}
    else:
        months = voucher.covered_cycles()
        if months is None:
            duration = gettext("Indeterminado")
            summary = gettext("%(discount)s por tempo indeterminado") % {"discount": discount}
        else:
            duration = _months_text(months)
            summary = gettext("%(discount)s por %(duration)s") % {"discount": discount, "duration": duration}
    if organization is None and Voucher.restricted_organization.is_cached(voucher):
        organization = voucher.restricted_organization
    restricted = voucher.restricted_organization_id
    name = organization.name if restricted is not None and organization is not None else ""
    count, limit = voucher.redemption_count, voucher.max_redemptions
    until = voucher.valid_until
    last_day = (until.astimezone(UTC) - timedelta(microseconds=1)).date() if until else None
    uses = gettext("%(count)d de %(limit)d") % {"count": count, "limit": limit} if limit else str(count)
    return VoucherTerms(
        code=voucher.code,
        kind=kind,
        discount=discount,
        months=months,
        duration=duration,
        summary=summary,
        restricted_organization_id=restricted,
        organization_name=name,
        uses=uses,
        max_redemptions=limit,
        redemption_count=count,
        valid_until=voucher.valid_until,
        last_day=last_day,
        applies_to=tuple(voucher.applies_to or ()),
        is_active=voucher.is_active,
    )


def _extend_trial(subscription: Any, *, days: int) -> None:
    extra = timedelta(days=days)
    old_end = subscription.trial_end
    subscription.trial_end = old_end + extra
    subscription.current_period_end = subscription.current_period_end + extra
    subscription.billing_anchor_day = subscription.current_period_end.day
    subscription.save(update_fields={"trial_end", "current_period_end", "billing_anchor_day"})
    for item in subscription.items.filter(trial_end=old_end):
        item.trial_end = subscription.trial_end
        item.save(update_fields={"trial_end"})


def _line_eligible(line: LineDraft, applies_to: list[str]) -> bool:
    if line.kind == "discount" or line.amount <= 0:
        return False
    product = getattr(getattr(line, "price", None), "product", None)
    return not applies_to or (product is not None and product.code in applies_to)


def compute_voucher_discounts(lines: list[LineDraft], specs: list[tuple[str, str, int, list[str]]]) -> list[int]:
    """Compute per-voucher discounts in minor units, never exceeding each voucher's remaining eligible lines (#884).

    ``specs`` is an ordered list of ``(code, kind, value, applies_to)``. Returns a list of applied
    positive integer discounts (0 when a voucher has no remaining eligible amount to discount).
    """
    remaining = [line.amount if line.kind != "discount" and line.amount > 0 else 0 for line in lines]
    applied_list: list[int] = []
    for _code, kind, value, applies_to in specs:
        eligible_indices = [i for i, line in enumerate(lines) if remaining[i] > 0 and _line_eligible(line, applies_to)]
        eligible_total = sum(remaining[i] for i in eligible_indices)
        if eligible_total <= 0:
            applied_list.append(0)
            continue
        if kind == "percent":
            target = min(money.percent(eligible_total, value), eligible_total)
            per_line = [min(money.percent(remaining[i], value), remaining[i]) for i in eligible_indices]
            allocated = sum(per_line)
            if allocated < target:
                delta = target - allocated
                for pos, idx in enumerate(eligible_indices):
                    room = remaining[idx] - per_line[pos]
                    if room > 0:
                        give = min(delta, room)
                        per_line[pos] += give
                        delta -= give
                        if delta == 0:
                            break
            elif allocated > target:
                excess = allocated - target
                for pos in range(len(eligible_indices) - 1, -1, -1):
                    if per_line[pos] > 0:
                        take = min(excess, per_line[pos])
                        per_line[pos] -= take
                        excess -= take
                        if excess == 0:
                            break
            applied = sum(per_line)
            for pos, idx in enumerate(eligible_indices):
                remaining[idx] -= per_line[pos]
        elif kind == "fixed":
            applied = min(value, eligible_total)
            left = applied
            for idx in eligible_indices:
                take = min(left, remaining[idx])
                remaining[idx] -= take
                left -= take
                if left == 0:
                    break
        elif kind == "free_cycles":
            applied = eligible_total
            for idx in eligible_indices:
                remaining[idx] = 0
        else:
            applied = 0
        applied_list.append(applied)
    return applied_list


def discount_lines(
    subscription: Any, period_start: datetime, period_end: datetime, lines: list[LineDraft], now: datetime
) -> list[LineDraft]:
    """The discounts of the active redemptions on a renewal invoice (registered as a line source).

    Reads only, so an estimate can call it (#1036): the renewal consumes the cycles afterwards
    (``consume_cycles``). Each discount line carries its redemption in ``source``.
    """
    from .models import VoucherRedemption

    redemptions = list(
        VoucherRedemption.objects.filter(subscription=subscription)
        .exclude(remaining_cycles=0)
        .select_related("voucher")
        .order_by("redeemed_at", "sysid")
    )
    specs = [(r.voucher.code, r.voucher.kind, r.voucher.value, list(r.voucher.applies_to or ())) for r in redemptions]
    discounts = compute_voucher_discounts(lines, specs)
    result: list[LineDraft] = []
    for redemption, amount in zip(redemptions, discounts, strict=True):
        if amount <= 0:
            continue
        result.append(
            LineDraft(
                kind="discount",
                description=gettext("Voucher %(code)s") % {"code": redemption.voucher.code},
                amount=-amount,
                unit_amount=-amount,
                source=redemption,
            )
        )
    return result


def consume_cycles(subscription: Any, lines: list[LineDraft], now: datetime) -> None:
    """After a renewal: each redemption that gave a discount on it has one cycle less (under its lock)."""
    from .models import VoucherRedemption

    used = [line.source.pk for line in lines if isinstance(line.source, VoucherRedemption)]
    for redemption in VoucherRedemption.objects.select_for_update().filter(pk__in=used).order_by("sysid"):
        if redemption.remaining_cycles is not None and redemption.remaining_cycles > 0:
            redemption.remaining_cycles -= 1
            redemption.save(update_fields={"remaining_cycles"})


def register_voucher_lines() -> None:
    register_line_source(discount_lines, order=DISCOUNT_ORDER, opening=True)
    register_after_renewal(consume_cycles)
