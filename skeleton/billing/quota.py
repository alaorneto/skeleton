"""Quotas (#398): the daily usage snapshots and the metrics apps register.

**Storage and members.** The allowance comes from the packages (``skeleton.system.product_packages``,
``skeleton.files.quota``, #1032); the members and MB above it are billed by ``extras.py`` (#1037).
``UsageSnapshot`` keeps one row per organization and UTC day, written by the daily job
``billing.usage_snapshot``: the bytes (with the bytes per app as a report, by the app label of the
table the attachment belongs to), the active members and the allowance of that day. Snapshots older
than ``SKELETON_BILLING_USAGE_RETENTION_DAYS`` are deleted by the same job; ``peak_usage`` reads the
peak of the bytes and ``extras.peak_excess`` the peak of the excess of a period.

**Limits.** The metrics and the limit belong to the core (``skeleton.common.limits`` and
``skeleton.system.limits``, #695); the packages are one source of the limit (``packages``,
#1032). ``register_quota_metric`` keeps the billing's entry point for apps and refuses a code
that is already a usage meter; ``check_quota`` raises ``QuotaLimitExceeded`` (``quota_exceeded``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db.models import Max, Sum

from skeleton.common.limits import register_limit_metric, registered_limit_metrics


def register_quota_metric(code: str, counter: Callable[[Any], int], *, label: Any = "") -> None:
    """Declare a metric the core limits; ``code`` is ``<app_label>.<name>`` (the core registers its own)."""
    from .usage import is_meter

    if isinstance(code, str) and is_meter(code):
        raise ValueError(f"{code} is already a usage meter; a code is either a metric or a meter.")
    register_limit_metric(code, counter, label=label)


def registered_metrics() -> frozenset[str]:
    return registered_limit_metrics()


def check_quota(metric: str, *, increment: int = 1) -> None:
    """Refuse ``increment`` more of ``metric`` in the current organization above its limit (#695).

    ``ValueError`` for an unknown metric; ``QuotaLimitExceeded`` above the limit.
    """
    from skeleton.system.limits import check_limit
    from skeleton.tenancy.context import current_context

    check_limit(current_context().organization_id, metric, increment)


def _app_of(model_label: str | None) -> str:
    return (model_label or "").split(".", 1)[0] or "unknown"


def members_allowance(organization_id: Any) -> int | None:
    """The member limit without billing's members above the allowance (#1037); ``None``: no limit.

    The instance default plus what the packages, the apps and the platform's bonus add: only
    members above that are billed. A fixed limit of the platform is a cap, not an allowance.
    """
    from skeleton.common.limits import combine_contributions
    from skeleton.system.limits import MEMBERS, limit_status

    status = limit_status(MEMBERS, organization_id=organization_id)
    return combine_contributions(status.base, (item for item in status.contributions if not item.unlimited))


@dataclass(frozen=True)
class UsageReading:
    """The usage of the current organization now, as a snapshot keeps it (#1037, #1040)."""

    by_app: dict[str, int]
    bytes_used: int
    members: int
    members_included: int | None
    storage_included_bytes: int | None

    def row(self) -> tuple[int, int | None, int, int | None]:
        """``(members, members_included, bytes, bytes_included)``, the shape ``extras.peak_of`` reads."""
        return self.members, self.members_included, self.bytes_used, self.storage_included_bytes


def read_usage() -> UsageReading:
    """Read, without writing, what ``snapshot_usage`` keeps: bytes of live attachments (per app),
    active members and the allowance of now."""
    from skeleton.files.models import Attachment
    from skeleton.system.limits import count_members

    from . import engine

    organization_id = engine._organization_id()
    rows = (
        Attachment.objects.exclude(state=Attachment.State.PURGED)
        .values("target_table__model_label")
        .annotate(total=Sum("size"))
    )
    by_app: dict[str, int] = {}
    for row in rows:
        label = _app_of(row["target_table__model_label"])
        by_app[label] = by_app.get(label, 0) + int(row["total"] or 0)
    return UsageReading(
        by_app=dict(sorted(by_app.items())),
        bytes_used=sum(by_app.values()),
        members=count_members(organization_id),
        members_included=members_allowance(organization_id),
        storage_included_bytes=_storage_allowance(organization_id),
    )


def _storage_allowance(organization_id: Any) -> int | None:
    """The packages' storage allowance plus the GB contracted (#1085); ``None`` when the packages set none."""
    from skeleton.system.product_packages import included_storage_bytes, organization_packages

    from . import engine

    allowance = included_storage_bytes(organization_packages(organization_id))
    if allowance is None or not engine.billing_enabled():
        return allowance
    quantities = engine.contracted(engine.current_subscription(), at=engine.clock())
    return allowance + quantities["storage"] * engine.GB


def snapshot_usage(*, now: datetime | None = None) -> Any:
    """Write today's usage of the current organization (``read_usage``): one row per UTC day (#1037)."""
    from . import engine
    from .models import UsageSnapshot

    now = now or engine.clock()
    organization_id = engine._organization_id()
    reading = read_usage()
    day = now.date()
    snapshot = UsageSnapshot.objects.filter(organization_id=organization_id, day=day).first()
    if snapshot is None:
        snapshot = UsageSnapshot(organization_id=organization_id, day=day)
    snapshot.bytes_used = reading.bytes_used
    snapshot.by_app = reading.by_app
    snapshot.members = reading.members
    snapshot.members_included = reading.members_included
    snapshot.storage_included_bytes = reading.storage_included_bytes
    snapshot.save()
    return snapshot


def purge_snapshots(*, now: datetime | None = None) -> int:
    from . import engine
    from .models import UsageSnapshot

    days = int(getattr(settings, "SKELETON_BILLING_USAGE_RETENTION_DAYS", 400))
    cutoff = (now or engine.clock()).date() - timedelta(days=days)
    deleted, _ = UsageSnapshot.objects.filter(day__lt=cutoff).delete()
    return deleted


def peak_usage(start: datetime, end: datetime) -> int:
    from .models import UsageSnapshot

    peak = UsageSnapshot.objects.filter(day__gte=start.date(), day__lt=end.date()).aggregate(peak=Max("bytes_used"))
    return int(peak["peak"] or 0)


def snapshot_job(**payload: object) -> None:
    from . import engine

    if not engine.billing_enabled():
        return
    from .usage import purge_usage

    snapshot_usage()
    purge_snapshots()
    purge_usage()  # Usage events and counters of old periods (#523).
