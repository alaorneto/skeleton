"""What each organization owes, for the platform's lists, and when its access changes (#1491).

The invoices of an organization are its own rows, under tenant isolation: listing who owes across
the instance would need one transaction per organization. :func:`refresh` keeps one global line per
billing account instead (``AccountStanding``), in the transaction of :func:`dunning.refresh_access`:
the hourly ``billing.cycle`` job, every settlement, a voided invoice and an extension go through it.
:func:`upcoming` says the days on which the access changes, from the same thresholds that derive it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum

RESTRICTED = "restricted"
SUSPENDED = "suspended"
CANCELED = "canceled"
FIELDS = (
    "currency",
    "access_state",
    "access_override_until",
    "overdue_amount",
    "overdue_count",
    "invoice_id",
    "invoice_number",
    "invoice_status",
    "oldest_due_at",
    "payment_pending",
)


@dataclass(frozen=True, slots=True)
class Change:
    """The access becomes ``state`` (``restricted``, ``suspended`` or ``canceled``) at ``at``."""

    state: str
    at: datetime


def upcoming(due_at: datetime | None, *, now: datetime, override_until: datetime | None = None) -> tuple[Change, ...]:
    """The changes still to come while the invoice due at ``due_at`` is unpaid, soonest first.

    An extension holds the reading and the suspension until it ends, never the cancellation of the
    subscription, exactly as ``dunning`` applies them.
    """
    from .dunning import thresholds

    if due_at is None:
        return ()
    grace, suspend, cancel = (due_at + timedelta(days=days) for days in thresholds())
    held = override_until if override_until is not None and override_until > now else None
    changes: list[Change] = []
    for state, at in ((RESTRICTED, grace), (SUSPENDED, suspend), (CANCELED, cancel)):
        if held is not None and state != CANCELED:
            at = max(at, held)
        if changes and changes[-1].at >= at:
            changes.pop()  # Both on the same day: the later level is the one the organization meets.
        changes.append(Change(state, at))
    return tuple(change for change in sorted(changes, key=lambda item: item.at) if change.at > now)


def _values(billing_account: Any, *, now: datetime) -> dict[str, Any]:
    from .dunning import _pending_payment
    from .models import Invoice

    unpaid = [Invoice.Status.UNCOLLECTIBLE, Invoice.Status.REFUNDED]
    owed = list(
        Invoice.objects.filter(Q(status=Invoice.Status.OPEN, due_at__lt=now) | Q(status__in=unpaid)).order_by(
            "due_at", "number"
        )
    )
    oldest = owed[0] if owed else None
    return {
        "currency": oldest.currency if oldest is not None else billing_account.currency,
        "access_state": billing_account.access_state,
        "access_override_until": billing_account.access_override_until,
        "overdue_amount": sum(max(invoice.total - invoice.amount_paid, 0) for invoice in owed),
        "overdue_count": len(owed),
        "invoice_id": oldest.pk if oldest is not None else None,
        "invoice_number": oldest.number if oldest is not None else "",
        "invoice_status": oldest.status if oldest is not None else "",
        "oldest_due_at": oldest.due_at if oldest is not None else None,
        "payment_pending": bool(oldest is not None and _pending_payment(oldest, now)),
    }


def refresh(billing_account: Any, *, now: datetime) -> None:
    """Write the organization's line when something in it changed; the account is locked by the caller."""
    from .models import AccountStanding

    organization_id = billing_account.organization_id
    values = _values(billing_account, now=now)
    row = AccountStanding.objects.filter(subject_organization_id=organization_id).first()
    if row is None:
        try:
            with transaction.atomic():
                AccountStanding(subject_organization_id=organization_id, **values).save()
            return
        except IntegrityError:
            row = AccountStanding.objects.get(subject_organization_id=organization_id)
    if all(getattr(row, name) == values[name] for name in FIELDS):
        return
    for name, value in values.items():
        setattr(row, name, value)
    row.save()


def overdue() -> Any:
    """The active organizations that owe, the longest overdue first (platform pages; one query)."""
    from .models import AccountStanding

    return (
        AccountStanding.objects.filter(overdue_count__gt=0, subject_organization__is_active=True)
        .select_related("subject_organization")
        .order_by("oldest_due_at", "sysid")
    )


def overdue_totals() -> dict[str, Any]:
    """How many organizations owe, how many are already suspended and the sum of each currency."""
    rows = list(
        overdue()
        .order_by()
        .values("currency")
        .annotate(
            organizations=Count("pk"),
            suspended=Count("pk", filter=Q(access_state=SUSPENDED)),
            amount=Sum("overdue_amount"),
        )
        .order_by("currency")
    )
    return {
        "organizations": sum(row["organizations"] for row in rows),
        "suspended": sum(row["suspended"] for row in rows),
        "amounts": [(int(row["amount"]), row["currency"]) for row in rows],
    }


def of_organizations(organization_ids: Iterable[Any]) -> dict[Any, Any]:
    """The line of each organization that has a billing account, by id (one query)."""
    from .models import AccountStanding

    return {
        row.subject_organization_id: row
        for row in AccountStanding.objects.filter(subject_organization_id__in=list(organization_ids))
    }
