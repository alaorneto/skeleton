"""Quotas (#398): the daily usage snapshots and the metrics apps register.

**Storage.** The allowance comes from the packages (``skeleton.system.product_packages``,
``skeleton.files.quota``, #1032); billing has no opinion on it until the MB above the allowance
are billed (#1037). ``UsageSnapshot`` keeps one row per organization and UTC day, written by the
daily job ``billing.usage_snapshot``, with the bytes per app as a report (by the app label of the
table the attachment belongs to). Snapshots older than ``SKELETON_BILLING_USAGE_RETENTION_DAYS``
are deleted by the same job; ``peak_usage`` reads the peak of a period.

**Limits.** The metrics and the limit belong to the core (``skeleton.common.limits`` and
``skeleton.system.limits``, #695); the packages are one source of the limit (``packages``,
#1032). ``register_quota_metric`` keeps the billing's entry point for apps and refuses a code
that is already a usage meter; ``check_quota`` raises ``QuotaLimitExceeded`` (``quota_exceeded``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db.models import Max, Sum

from skeleton.common.limits import register_limit_metric, registered_limit_metrics


def register_quota_metric(code: str, counter: Callable[[Any], int]) -> None:
    """Declare a metric the core limits; ``code`` is ``<app_label>.<name>`` (the core registers its own)."""
    from .usage import is_meter

    if isinstance(code, str) and is_meter(code):
        raise ValueError(f"{code} is already a usage meter; a code is either a metric or a meter.")
    register_limit_metric(code, counter)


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


def snapshot_usage(*, now: datetime | None = None) -> Any:
    """Write today's usage of the current organization (bytes of live attachments, per app)."""
    from skeleton.files.models import Attachment

    from . import engine
    from .models import UsageSnapshot

    now = now or engine.clock()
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
    day = now.date()
    snapshot = UsageSnapshot.objects.filter(organization_id=organization_id, day=day).first()
    if snapshot is None:
        snapshot = UsageSnapshot(organization_id=organization_id, day=day)
    snapshot.bytes_used = sum(by_app.values())
    snapshot.by_app = dict(sorted(by_app.items()))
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
