"""Jobs and notification type of the transfer app (#182, #183)."""

from __future__ import annotations

from typing import Any


def transfer_url(user: Any, row: Any) -> str | None:
    """Where a finished transfer leads (#806): the check of an import, the list for an export.

    Only for the person's own transfer.
    """
    from django.core.exceptions import ValidationError
    from django.urls import NoReverseMatch, reverse

    from .models import TransferJob

    try:
        transfer = TransferJob.objects.filter(pk=row.payload.get("transfer"), requester=user).first()
        if transfer is None:
            return None
        if transfer.kind == TransferJob.Kind.IMPORT:
            return reverse("transfer:detail", kwargs={"organization_id": row.organization_id, "sysid": transfer.pk})
        return reverse("transfer:list", kwargs={"organization_id": row.organization_id})
    except (NoReverseMatch, ValueError, ValidationError):
        return None


def queue_stage(transfer: Any, code: str, user: Any) -> None:
    """Save the stage and its queue receipt in the caller's transaction."""
    from skeleton.jobs.services import enqueue

    receipt = enqueue(code, organization_id=transfer.organization_id, payload={"transfer_id": transfer.pk}, actor=user)
    transfer.stage_job_id = receipt.id
    transfer.save(update_fields=None if transfer._state.adding else {"state", "stage_job_id"})


def register_transfer_jobs() -> None:
    from datetime import time, timedelta

    from django.utils.translation import gettext_lazy

    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type
    from skeleton.notifications.registry import NotificationType, register_notification_type

    from .exports import EXPORT_JOB, NOTIFY_JOB, READY_TYPE, notify_ready, run_export
    from .retention import RECONCILE_JOB, RETENTION_JOB, clean_transfers, reconcile_transfers

    # Runs as the requester: a revoked membership or permission fails closed in the job.
    register_job_type(
        JobType(
            EXPORT_JOB,
            run_export,
            {"transfer_id": "uuid"},
            run_as="actor",
            max_attempts=3,
            timeout_s=900,
            owner_app="sk_transfer",
        )
    )
    register_job_type(
        JobType(
            NOTIFY_JOB, notify_ready, {"transfer_id": "uuid"}, run_as="system", max_attempts=3, owner_app="sk_transfer"
        )
    )
    from .imports import APPLY_JOB, PREVIEW_JOB, run_apply, run_preview

    # One attempt: a retried import would revalidate a file the person already judged.
    for code, handler in ((PREVIEW_JOB, run_preview), (APPLY_JOB, run_apply)):
        register_job_type(
            JobType(
                code,
                handler,
                {"transfer_id": "uuid"},
                run_as="actor",
                max_attempts=1,
                timeout_s=900,
                owner_app="sk_transfer",
            )
        )
    register_job_type(
        JobType(RETENTION_JOB, clean_transfers, {}, run_as="system", max_attempts=3, owner_app="sk_transfer")
    )
    register_periodic(RETENTION_JOB, RETENTION_JOB, daily_at=time(3, 30))
    register_job_type(JobType(RECONCILE_JOB, reconcile_transfers, {}, run_as="system", owner_app="sk_transfer"))
    register_periodic(RECONCILE_JOB, RECONCILE_JOB, every=timedelta(hours=1))
    register_notification_type(
        NotificationType(
            READY_TYPE,
            gettext_lazy("Exportação ou importação concluída"),
            payload_fields=("transfer",),
            open_url=transfer_url,
            owner_app="sk_transfer",
            context="organization",
            description=gettext_lazy("Quando uma exportação ou importação termina"),
            title=gettext_lazy("Sua exportação ou importação terminou"),
        )
    )
