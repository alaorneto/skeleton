"""Purge of the bytes of deleted attachments after the retention window (#192).

``files.purge`` runs daily per organization, in its system context. An attachment soft deleted
more than ``SKELETON_FILES_DELETED_RETENTION_DAYS`` ago (default 90) has its object deleted from
the private storage and becomes ``purged``: its row stays as a tombstone, the metadata and the
audit keep the history, and ``restore`` refuses it from then on. Live attachments, and deleted
ones inside the window, are never touched. Each row is locked first, so a concurrent restore
either wins (the row is live again and is skipped) or waits and then finds it purged. The bytes
go after the commit, and a successful deletion stamps ``bytes_deleted_at`` (#903); a failure
leaves the stamp empty and the next run tries that object again. A stamped tombstone is never
looked up in the storage again (no ``HEAD`` per tombstone, forever).

This is the only physical removal of attachment content, a nominal exception declared in code
(AGENTS.md).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

PURGE_JOB = "files.purge"
DEFAULT_RETENTION_DAYS = 90


def retention() -> timedelta:
    return timedelta(days=int(getattr(settings, "SKELETON_FILES_DELETED_RETENTION_DAYS", DEFAULT_RETENTION_DAYS)))


def _delete_object(organization_id: Any, attachment_id: Any, key: str) -> None:
    """After the commit: delete the bytes, then stamp the tombstone in a fresh context of its tenant."""
    from skeleton.tenancy.context import system_context

    from .models import Attachment
    from .storage import StorageError, delete

    try:
        delete(key)
    except (StorageError, OSError):
        return  # Not stamped: the next run tries again.
    with system_context(reason=f"job:{PURGE_JOB}", organization_id=organization_id), transaction.atomic():
        row = Attachment.objects.with_deleted().select_for_update().filter(pk=attachment_id).first()
        if row is not None and row.state == Attachment.State.PURGED and row.bytes_deleted_at is None:
            row.bytes_deleted_at = timezone.now()
            row.save(update_fields={"bytes_deleted_at"})


def _after_commit(row: Any) -> None:
    organization_id, attachment_id, key = row.organization_id, row.pk, row.storage_key
    transaction.on_commit(lambda: _delete_object(organization_id, attachment_id, key))


def purge_deleted(*, now: Any = None) -> int:
    """Job handler: purge expired deleted attachments; return how many became purged."""
    from .models import Attachment

    now = now or timezone.now()
    limit = now - retention()
    done: set[Any] = set()
    candidates = (
        Attachment.objects.with_deleted()
        .filter(deleted_at__isnull=False, deleted_at__lte=limit)
        .exclude(state=Attachment.State.PURGED)
        .values_list("pk", flat=True)
    )
    for attachment_id in list(candidates):
        with transaction.atomic():
            row = Attachment.objects.with_deleted().select_for_update().filter(pk=attachment_id).first()
            if row is None or row.deleted_at is None or row.deleted_at > limit or row.state == Attachment.State.PURGED:
                continue  # Restored or purged meanwhile.
            row.state = Attachment.State.PURGED
            row.save(update_fields={"state"})
            _after_commit(row)
            done.add(row.pk)
    # Bytes a previous run could not delete; stamped tombstones are left alone.
    for row in (
        Attachment.objects.with_deleted()
        .filter(state=Attachment.State.PURGED, bytes_deleted_at__isnull=True)
        .exclude(pk__in=done)
    ):
        _after_commit(row)
    return len(done)
