"""Reconciliation of the closing month (#1036): what each item owed against what it was charged.

Pure Python over the items and the amounts already invoiced: no query, no write, testable
without a database. The renewal (``engine.renewal_lines``) gathers the windows of the items that
held the subscription during the closing period ``[start, end)`` and the sum of the lines already
issued for each of them, and turns every difference into a line of the renewal invoice: a
``proration`` when the item owes more (an add-on contracted or a base package upgraded in the
middle of the month), an ``adjustment`` (a credit) when it was charged more than it used (the
base package an upgrade replaced). The rules are the epic's (#1031, "Regras de cálculo"):

```
billable_from  = max(start, item.starts_at, item.trial_end or start)
billable_until = min(end, item.ends_at or end)
owed           = prorata(full, billable_from, billable_until)  if billable_from < billable_until else 0
difference     = owed - charged
```

``prorata(full, a, b) = money.scale(full, seconds(a, b), seconds(start, basis_end))``: the base
is the period itself, or a full month from ``start`` when the period was a transition (the
billing day changed, ``periods.cycle_basis_end``), so a whole window owes exactly what the
renewal charged in advance.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from skeleton.common import money


@dataclass(frozen=True)
class ItemWindow:
    """One subscription item as the reconciliation reads it; ``full`` is its monthly amount."""

    item_id: UUID
    price_id: UUID
    full: int
    starts_at: datetime
    ends_at: datetime | None
    trial_end: datetime | None


def _seconds(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds()))


def owed(window: ItemWindow, *, start: datetime, end: datetime, basis_end: datetime | None = None) -> int:
    """What ``window`` owes for ``[start, end)``: its full amount pro rata of the time it was billable."""
    since = max(start, window.starts_at, window.trial_end or start)
    until = min(end, window.ends_at or end)
    if since >= until:
        return 0
    basis = _seconds(start, basis_end or end)
    return money.scale(window.full, _seconds(since, until), basis) if basis else 0


def reconcile(
    windows: list[ItemWindow],
    charged: dict[UUID, int],
    *,
    start: datetime,
    end: datetime,
    basis_end: datetime | None = None,
) -> list[tuple[UUID, int, datetime, datetime]]:
    """``(item, difference, from, until)`` for each item whose difference is not zero.

    A positive difference covers the billable window; a credit covers the part of the period the
    item did not use (from its end, or up to its start). ``basis_end`` (default ``end``) is the
    end of the full month the period is prorated against.
    """
    found = []
    for window in windows:
        difference = owed(window, start=start, end=end, basis_end=basis_end) - int(charged.get(window.item_id, 0))
        if difference == 0:
            continue
        since = min(max(start, window.starts_at, window.trial_end or start), end)
        until = max(min(end, window.ends_at or end), start)
        if difference > 0:
            found.append((window.item_id, difference, since, until))
        elif until < end:
            found.append((window.item_id, difference, until, end))
        elif since > start:
            found.append((window.item_id, difference, start, since))
        else:
            found.append((window.item_id, difference, start, end))
    return found
