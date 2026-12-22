"""Writes and reads of the platform's ticket index (#1283), behind ``PlatformSupportService``.

- :func:`publish` runs in the transaction of the ticket's write, in the organization's context:
  it records what the platform's queue lists and, when the ticket passes to the platform
  (opened, or answered by the organization), tells the platform's administrators after commit.
- :func:`queue` reads the index for the platform administrator, outside any organization.
- :func:`in_organization` opens ``system_context(reason="platform:support")`` for one
  organization where the channel app is effective: the only way the platform reads a ticket.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, IntegerField, Min, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import AWAITING_NOBODY, AWAITING_ORGANIZATION, AWAITING_PLATFORM, SupportTicketIndex

AWAITING = (AWAITING_PLATFORM, AWAITING_ORGANIZATION, AWAITING_NOBODY)
REASON = "platform:support"
ALERT_REASON = "support:platform_alert"
# The most urgent first; a priority the channel app names otherwise counts as normal (#1491).
PRIORITY_ORDER = {"urgent": 0, "high": 1, "low": 3}
NORMAL_PRIORITY = 2
_TEXT = {"code": 40, "title": 200, "status": 40, "priority": 40, "category": 80}


def _clean(values: dict[str, Any]) -> dict[str, Any]:
    errors: dict[str, list[str]] = {}
    for name, limit in _TEXT.items():
        value = values[name]
        if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
            errors[name] = [f"Up to {limit} printable characters."]
        elif name in ("code", "title", "status") and not value.strip():
            errors[name] = ["Required."]
    if values["awaiting"] not in AWAITING:
        errors["awaiting"] = ["One of " + ", ".join(AWAITING) + "."]
    for name in ("opened_at", "closed_at"):
        value = values[name]
        if value is not None and (not isinstance(value, datetime) or timezone.is_naive(value)):
            errors[name] = ["An aware datetime."]
    if values["opened_at"] is None:
        errors["opened_at"] = ["Required."]
    if errors:
        raise ValidationError(errors)
    return values


def publish(
    *,
    app_label: str,
    ticket_id: Any,
    code: str,
    title: str,
    status: str,
    awaiting: str,
    opened_at: datetime,
    priority: str = "",
    category: str = "",
    closed_at: datetime | None = None,
) -> SupportTicketIndex:
    """Record the ticket in the platform's index; one row per ``(app_label, ticket_id)``."""
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    if organization_id is None:
        raise PermissionDenied("A ticket is published from its organization.")
    values = _clean(
        {
            "code": code,
            "title": title,
            "status": status,
            "priority": priority,
            "category": category,
            "awaiting": awaiting,
            "opened_at": opened_at,
            "closed_at": closed_at,
        }
    )
    now = timezone.now()
    with transaction.atomic():
        row = SupportTicketIndex.objects.select_for_update().filter(app_label=app_label, ticket_id=ticket_id).first()
        if row is not None and row.subject_organization_id != organization_id:
            # The ticket id of another organization: answered like an unknown one, never updated.
            raise PermissionDenied("The ticket belongs to another organization.")
        before = row.awaiting if row is not None else None
        if row is None:
            row = SupportTicketIndex(
                subject_organization_id=organization_id,
                app_label=app_label,
                ticket_id=ticket_id,
                last_activity_at=now,
                awaiting_since=now,
                **values,
            )
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                # Published at the same time by another transaction: update the row it wrote.
                row = SupportTicketIndex.objects.select_for_update().get(app_label=app_label, ticket_id=ticket_id)
                if row.subject_organization_id != organization_id:
                    raise PermissionDenied("The ticket belongs to another organization.") from None
                before = row.awaiting
        if before is not None:
            if before != values["awaiting"]:
                row.awaiting_since = now
            for name, value in values.items():
                if name != "opened_at":
                    setattr(row, name, value)
            row.last_activity_at = now
            row.save()
    if row.awaiting == AWAITING_PLATFORM and before != AWAITING_PLATFORM:
        _alert(row)
    return row


def _alert(row: SupportTicketIndex) -> None:
    """The platform's notice, after the commit of the ticket's write (only identifiers and the code)."""
    from skeleton.notifications.platform_alerts import _schedule_platform_alert

    from .notifications import SUPPORT_TICKET

    _schedule_platform_alert(
        SUPPORT_TICKET,
        payload={"code": row.code, "organization": str(row.subject_organization_id), "ticket": str(row.ticket_id)},
        dedupe_key=f"support:{row.pk}:{row.last_activity_at.isoformat()}",
        reason=ALERT_REASON,
    )


def require_platform_admin(user: Any) -> None:
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.tenancy.context import current_context

    if not is_platform_admin(user) or not current_context().platform_admin:
        raise PermissionDenied("The support queue is the platform administrator's.")
    if current_context().organization_id is not None:
        raise PermissionDenied("The support queue is global.")


def queue(
    *,
    user: Any,
    app_label: str,
    awaiting: str | None = None,
    include_closed: bool = False,
    only_closed: bool = False,
) -> Any:
    """The index rows of the channel app, an ordered queryset.

    Who waits decides the order (#1491): the tickets waiting for the platform come by priority and,
    within it, the oldest wait first; the ones waiting for the organization, the oldest wait first;
    the closed ones, the last closed first; without a filter, the most recent activity first.
    """
    require_platform_admin(user)
    rows = SupportTicketIndex.objects.filter(app_label=app_label).select_related("subject_organization")
    if awaiting is not None:
        rows = rows.filter(awaiting=awaiting)
    if only_closed:
        return rows.filter(closed_at__isnull=False).order_by("-closed_at", "sysid")
    if not include_closed:
        rows = rows.filter(closed_at__isnull=True)
    if awaiting is None:
        return rows.order_by("-last_activity_at", "sysid")
    rows = rows.annotate(waiting_since=_waiting_since())
    if awaiting == AWAITING_PLATFORM:
        rows = rows.annotate(
            priority_order=Case(
                *(When(priority=code, then=Value(order)) for code, order in PRIORITY_ORDER.items()),
                default=Value(NORMAL_PRIORITY),
                output_field=IntegerField(),
            )
        )
        return rows.order_by("priority_order", "waiting_since", "sysid")
    return rows.order_by("waiting_since", "sysid")


def _waiting_since() -> Coalesce:
    return Coalesce("awaiting_since", "last_activity_at")


def queue_totals(*, user: Any, app_label: str) -> dict[str, Any]:
    """How many open tickets wait for each side, how many are urgent and since when (one query)."""
    require_platform_admin(user)
    platform = Q(awaiting=AWAITING_PLATFORM)
    return SupportTicketIndex.objects.filter(app_label=app_label, closed_at__isnull=True).aggregate(
        waiting_platform=Count("pk", filter=platform),
        waiting_organization=Count("pk", filter=Q(awaiting=AWAITING_ORGANIZATION)),
        urgent=Count("pk", filter=platform & Q(priority="urgent")),
        oldest_since=Min(_waiting_since(), filter=platform),
        oldest_urgent_since=Min(_waiting_since(), filter=platform & Q(priority="urgent")),
    )


def indexed(*, app_label: str, organization_id: Any, ticket_id: Any) -> SupportTicketIndex | None:
    return SupportTicketIndex.objects.filter(
        app_label=app_label, subject_organization_id=organization_id, ticket_id=ticket_id
    ).first()


@contextmanager
def in_organization(*, user: Any, app_label: str, organization_id: Any) -> Iterator[Any]:
    """``system_context(reason="platform:support")`` for one organization where the channel is effective.

    The platform administrator only, from a platform page (a global context of a request). The
    channel app is checked inside the organization's context: an organization that switched the
    app off, or never had it, is answered like one without tickets.
    """
    from django.http import Http404

    from skeleton.tenancy.context import system_context

    require_platform_admin(user)
    with system_context(reason=REASON, organization_id=organization_id) as active:
        from skeleton.system.applications import application_states

        if not application_states().get(app_label, {}).get("effective"):
            raise Http404("The support channel is not effective in the organization.")
        yield active
