"""Members and MB above the base package's allowance (#1037), billed by the peak of the month.

A base package's price may sell each member above the allowance (``Price.extra_member_amount``,
minor unit per member) and each MB above it (``Price.extra_storage_mb_micros``, millionths of the
minor unit per MB, 1 MB = 1_048_576 bytes). While it does, and the subscription is paying (not in
its free period, not ``incomplete``, no cancellation scheduled), the organization goes past the
allowance without being refused and pays the excess, post-paid, on the next invoice:

- **Members:** the source ``billing`` of the core limits gives ``members`` an unlimited
  contribution (``member_limit_source``); without it the packages' allowance refuses
  (``quota_exceeded``). A fixed limit of the platform still caps (``skeleton.system.limits``).
- **Storage:** the entitlement policy answers "unlimited" (``entitlements.py``); the platform's
  ``StorageQuota`` still wins (``skeleton.files.quota.quota_for``).
- **Measure:** the daily job ``billing.usage_snapshot`` keeps, per organization and UTC day, the
  members, the bytes and the allowance of that day (``quota.snapshot_usage``). The excess of a
  day is ``max(0, used - included)``; an allowance ``NULL`` exceeds nothing. A peak shorter than a
  day between two snapshots is not measured.
- **Charge** (``extra_lines``, a line source of the renewal): the largest daily excess of the
  month that closes, at the price of the base package live in its last instant. Members:
  ``quantity`` = the peak, ``unit_amount`` = the member price. MB: the peak bytes rounded up to
  whole MB, ``money.scale(mb, micros, MICROS)`` (half-up), one line, none when it rounds to 0.
  A month that closes free bills nothing.

Only the allowance of the packages is billed: what the instance default, the apps and the
platform's bonus add to the member limit is never charged (``members_included``).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.utils.translation import gettext

from skeleton.common import money
from skeleton.common.limits import LimitContribution

SOURCE = "billing"
# The order the plan's source had before #1034: after the packages (50) and the apps (100),
# before the platform (300).
SOURCE_ORDER = 200
LINE_ORDER = 500  # Before the usage meters (510) and the discounts (900).
MB = 1_048_576
MEMBERS = "members"
STORAGE = "storage"


def billing_extras(
    subscription: Any, *, at: datetime, for_closed_period: bool = False
) -> tuple[int | None, int | None]:
    """``(extra_member_amount, extra_storage_mb_micros)`` of the base package live at ``at``.

    ``(None, None)`` with billing off, without a subscription, or with one that is not paying:
    free period (``trialing``), ``incomplete``, canceled or with ``cancel_at_period_end``. With
    ``for_closed_period`` the state of the subscription is not looked at (the renewal already
    moved it to the new period and decides itself whether the closed month was free): the price
    is the one of the base item live at ``at``, ended or not. Reads only.
    """
    from .engine import billing_enabled, live_items
    from .models import Product, Subscription

    if not billing_enabled() or subscription is None:
        return None, None
    if not for_closed_period and (
        subscription.status not in (Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE)
        or subscription.cancel_at_period_end
    ):
        return None, None
    statuses = ("active", "ended") if for_closed_period else ("active",)
    for item in live_items(subscription, now=at, statuses=statuses):
        if item.price.product.kind == Product.Kind.BASE_PLAN:
            return item.price.extra_member_amount, item.price.extra_storage_mb_micros
    return None, None


def member_limit_source(organization_id: UUID, metric: str) -> tuple[LimitContribution, ...]:
    """The source ``billing`` of the core limits: no limit on ``members`` while extra members are sold.

    Only when the packages set a members allowance (without one, the package does not limit and
    the instance default still does). Reads the memoized summary of the entitlement policy, which
    fails closed outside the organization's own context.
    """
    from .entitlements import _summary

    if metric != MEMBERS:
        return ()
    summary = _summary(organization_id)
    if summary is None or not summary.extra_members:
        return ()
    return (LimitContribution(SOURCE, 0, unlimited=True),)


def peak_excess(start: datetime, end: datetime) -> tuple[int, int]:
    """``(members, bytes)``: the largest daily excess over the allowance in the snapshots of ``[start, end)``.

    By UTC day (``start.date()`` included, ``end.date()`` excluded), in the organization of the
    context; a day whose allowance is ``NULL`` exceeds nothing.
    """
    from .engine import _organization_id
    from .models import UsageSnapshot

    rows = UsageSnapshot.objects.filter(
        organization_id=_organization_id(), day__gte=start.date(), day__lt=end.date()
    ).values_list("members", "members_included", "bytes_used", "storage_included_bytes")
    return peak_of(rows)


def peak_of(rows: Iterable[tuple[int, int | None, int, int | None]]) -> tuple[int, int]:
    """``(members, bytes)``: the largest excess of rows ``(members, members_included, bytes, bytes_included)``."""
    members = storage = 0
    for used_members, included_members, used_bytes, included_bytes in rows:
        if included_members is not None:
            members = max(members, used_members - included_members)
        if included_bytes is not None:
            storage = max(storage, used_bytes - included_bytes)
    return members, storage


def storage_amount(excess_bytes: int, micros: int) -> tuple[int, int]:
    """``(mb, amount)``: the excess rounded up to whole MB and its price (half-up, minor unit)."""
    mb = -(-max(excess_bytes, 0) // MB)
    return mb, money.scale(mb, micros, money.MICROS)


def extra_lines(subscription: Any, start: datetime, end: datetime, lines: list[Any], now: datetime) -> list[Any]:
    """The members and MB above the allowance in the month ``[start, end)`` that closes (a line source).

    Reads only, so an estimate of the next invoice can call it. Nothing when the closed month
    was free or the base package live in its last instant sells no extra.
    """
    from .engine import LineDraft

    if subscription.trial_end is not None and subscription.trial_end >= end:
        return []
    member_price, mb_micros = billing_extras(subscription, at=end - timedelta(microseconds=1), for_closed_period=True)
    if member_price is None and mb_micros is None:
        return []
    excess_members, excess_bytes = peak_excess(start, end)
    found = []
    if member_price is not None and excess_members > 0:
        found.append(
            LineDraft(
                kind="overage",
                description=gettext("Usuários adicionais: %(n)s acima da franquia (pico do mês)")
                % {"n": excess_members},
                amount=excess_members * member_price,
                unit_amount=member_price,
                quantity=excess_members,
                period_start=start,
                period_end=end,
                metric=MEMBERS,
            )
        )
    if mb_micros is not None and excess_bytes > 0:
        mb, amount = storage_amount(excess_bytes, mb_micros)
        if amount > 0:
            found.append(
                LineDraft(
                    kind="overage",
                    description=gettext("Armazenamento adicional: %(mb)s MB × %(price)s por MB (pico do mês)")
                    % {"mb": mb, "price": money.format_micros(mb_micros, subscription.currency)},
                    amount=amount,
                    unit_amount=amount,
                    quantity=1,
                    period_start=start,
                    period_end=end,
                    metric=STORAGE,
                )
            )
    return found


def register_extras() -> None:
    from skeleton.common.limits import register_limit_source

    from .engine import register_line_source

    register_limit_source(SOURCE, member_limit_source, order=SOURCE_ORDER)
    register_line_source(extra_lines, order=LINE_ORDER)
