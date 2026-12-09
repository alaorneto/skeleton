"""Retention of inbound webhook deliveries (#1203): the body briefly, the idempotency longer.

Per organization, in system context: bodies older than ``SKELETON_INBOUND_WEBHOOK_BODY_HOURS``
(default 72) are blanked, rows older than ``SKELETON_INBOUND_WEBHOOK_RETENTION_DAYS`` (default 30)
are removed. A provider that repeats an event after that is treated as a new call; the app's job
is idempotent by the event anyway.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

RETENTION_JOB = "integrations.inbound_retention"
DEFAULT_BODY_HOURS = 72
DEFAULT_RETENTION_DAYS = 30


def body_hours() -> int:
    return int(getattr(settings, "SKELETON_INBOUND_WEBHOOK_BODY_HOURS", DEFAULT_BODY_HOURS))


def retention_days() -> int:
    return int(getattr(settings, "SKELETON_INBOUND_WEBHOOK_RETENTION_DAYS", DEFAULT_RETENTION_DAYS))


def purge_inbound_deliveries(*, now: Any = None) -> int:
    """Job handler: blank expired bodies and delete expired rows; the number of rows deleted."""
    from .models import InboundDelivery

    now = now or timezone.now()
    InboundDelivery.objects.filter(
        created_at__lt=now - timedelta(hours=body_hours()), body_purged_at__isnull=True
    ).update(body="", body_purged_at=now, updated_at=now)
    count, _ = InboundDelivery.objects.filter(created_at__lt=now - timedelta(days=retention_days())).delete()
    return count


def register_inbound_retention() -> None:
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            RETENTION_JOB, purge_inbound_deliveries, {}, run_as="system", max_attempts=3, owner_app="sk_integrations"
        )
    )
    register_periodic(RETENTION_JOB, RETENTION_JOB, every=timedelta(hours=1))
