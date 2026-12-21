"""Retention of exports and imports (#182): the only path that deletes their rows and files.

``transfer.retention`` runs daily per organization, in its system context, and removes every
transfer whose ``expires_at`` passed, with its CSV and report objects. The bytes go first; a
missing object is ignored, so a rerun after a crash finishes the job.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Exists, OuterRef
from django.utils import timezone

RETENTION_JOB = "transfer.retention"
RECONCILE_JOB = "transfer.reconcile"
ACTIVE = ("queued", "running", "applying")
BATCH_SIZE = 100


def reconcile_transfers() -> int:
    """Close abandoned stages, including jobs refused before their handler (#1430)."""
    from skeleton.jobs.models import Job
    from skeleton.tenancy.context import current_context

    from .exports import EXPORT_JOB
    from .imports import APPLY_JOB, PREVIEW_JOB
    from .models import TransferJob

    jobs = Job.all_objects.filter(job_organization_id=current_context().organization_id)
    live = jobs.filter(pk=OuterRef("stage_job_id"), state__in=(Job.State.QUEUED, Job.State.RUNNING))
    candidates = (
        TransferJob.objects.filter(state__in=ACTIVE)
        .filter(~Exists(live))
        .select_for_update(skip_locked=True)
        .order_by("expires_at", "pk")
    )
    failed = 0
    batch = list(candidates[:BATCH_SIZE])
    for transfer in batch:
        if transfer.kind == TransferJob.Kind.EXPORT:
            code = EXPORT_JOB
        else:
            code = APPLY_JOB if transfer.state == TransferJob.State.APPLYING else PREVIEW_JOB
        stage = jobs.filter(job_type=code, actor_id=transfer.requester_id, payload__transfer_id=str(transfer.pk))
        if transfer.stage_job_id:
            stage = stage.filter(pk=transfer.stage_job_id)
        # Pre-upgrade rows have no receipt. Match only the current phase, never a previous preview.
        # Lock against manual resend, which can change a dead job back to queued.
        job = stage.select_for_update().order_by("-created_at", "-pk").first()
        if job is not None and job.state in (Job.State.QUEUED, Job.State.RUNNING):
            transfer.stage_job_id = job.pk
            transfer.save(update_fields={"stage_job_id"})
            continue
        transfer.state = TransferJob.State.FAILED
        transfer.error_code = "job_missing" if job is None else "job_terminated"
        transfer.save(update_fields={"state", "error_code"})
        failed += 1
    if len(batch) == BATCH_SIZE:
        from skeleton.jobs.services import enqueue

        enqueue(RECONCILE_JOB, organization_id=current_context().organization_id)
    return failed


def clean_transfers(*, now: Any = None) -> int:
    from skeleton.files.storage import delete

    from .models import TransferJob

    now = now or timezone.now()
    reconcile_transfers()
    expired = (
        TransferJob.objects.filter(expires_at__lte=now)
        .exclude(state__in=ACTIVE)
        .select_for_update(skip_locked=True)
        .order_by("expires_at", "pk")
    )
    removed = 0
    for transfer in expired[:BATCH_SIZE]:
        for key in (transfer.file_key, transfer.report_key):
            if key:
                try:
                    delete(key)
                except FileNotFoundError:
                    pass
        TransferJob.objects.filter(pk=transfer.pk).delete()
        removed += 1
    if removed == BATCH_SIZE:
        # Release row locks at commit before touching another batch of remote objects.
        from skeleton.jobs.services import enqueue
        from skeleton.tenancy.context import current_context

        enqueue(RETENTION_JOB, organization_id=current_context().organization_id)
    return removed


def referenced_keys():
    """Exports and import reports leave only with their transfer."""
    from skeleton.common.keyset import iter_values

    from .models import TransferJob

    for file_key, report_key in iter_values(TransferJob.objects.all(), "file_key", "report_key"):
        yield file_key
        yield report_key
