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

Redeeming checks validity, the redemption limit (under the voucher's row lock, so the last
use has one winner), one redemption per organization and the currency of a fixed voucher. A
code that does not exist, is inactive, expired, exhausted or does not fit answers the same
``invalid_voucher``, and attempts are rate limited per organization and per person.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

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
    register_line_source(discount_lines, order=DISCOUNT_ORDER)
    register_after_renewal(consume_cycles)
