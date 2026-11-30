"""Billing periods in UTC (#396).

A subscription keeps the day of month it started on (its anchor). A month without that day
ends the period on its last day, and the next period goes back to the anchor: a subscription
started on 31 January renews on 28 (or 29) February, then on 31 March.
"""

from __future__ import annotations

import calendar
from datetime import UTC, datetime

from django.utils import timezone


def require_aware(moment: datetime) -> datetime:
    if timezone.is_naive(moment):
        raise ValueError("Billing dates must be timezone-aware.")
    return moment.astimezone(UTC)


def add_months(moment: datetime, months: int, *, anchor_day: int | None = None) -> datetime:
    """``moment`` plus ``months`` calendar months, on ``anchor_day`` or the month's last day."""
    moment = require_aware(moment)
    index = moment.year * 12 + (moment.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    day = min(anchor_day or moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def period_end(start: datetime, *, interval: str, interval_count: int, anchor_day: int | None = None) -> datetime:
    months = interval_count * (12 if interval == "year" else 1)
    if interval not in ("month", "year") or interval_count < 1:
        raise ValueError("Unknown billing interval.")
    return add_months(start, months, anchor_day=anchor_day)


def seconds_between(start: datetime, end: datetime) -> int:
    return max(0, int((require_aware(end) - require_aware(start)).total_seconds()))


def cycle_months(interval: str, interval_count: int) -> int:
    return interval_count * (12 if interval == "year" else 1)


def is_transition(start: datetime, *, anchor_day: int) -> bool:
    """Whether a period starting at ``start`` is a transition: ``start`` is not on the billing day (#1036).

    It happens once after the platform changes the billing day: the period then runs from the
    end of the current one to the new day in the following month.
    """
    start = require_aware(start)
    return start.day != min(anchor_day, calendar.monthrange(start.year, start.month)[1])


def cycle_basis_end(start: datetime, end: datetime, *, months: int = 1) -> datetime:
    """The end of the full cycle a period ``[start, end)`` is prorated against (#1036).

    ``end`` itself for a regular period (one that starts on some billing day and ends on the
    same day ``months`` later); for a transition period, ``months`` from ``start``, so its
    charge is proportional to a full cycle. Decided from the dates alone: the billing day may
    have changed since the period started.
    """
    start, end = require_aware(start), require_aware(end)
    last = calendar.monthrange(start.year, start.month)[1]
    for anchor_day in range(1, 32):
        if start.day == min(anchor_day, last) and add_months(start, months, anchor_day=anchor_day) == end:
            return end
    return add_months(start, months)
