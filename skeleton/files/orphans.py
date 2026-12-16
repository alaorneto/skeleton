"""Cleanup of orphan objects (#62): bytes in the private storage without an attachment row.

An upload writes the bytes before its row commits; a rollback (or a crash between the two)
leaves an object nobody references. ``files.orphans`` runs per organization and deletes the
objects under ``org/<organization>/`` (and its ``branding/``, ``transfers/`` and ``documents/``) that are older than the grace
period (1 hour by default) and have no ``Attachment`` row at all nor are the current logo. Rows that are live **or** soft deleted keep
their bytes: restore must keep working, and purging deleted attachments belongs to the LGPD
retention, not to this job.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

ORPHANS_JOB = "files.orphans"
DEFAULT_GRACE = timedelta(hours=1)


def grace() -> timedelta:
    seconds = getattr(settings, "SKELETON_FILES_ORPHAN_GRACE_SECONDS", None)
    return DEFAULT_GRACE if seconds is None else timedelta(seconds=int(seconds))


def orphan_keys(organization_id: Any, *, now: Any = None) -> list[str]:
    from skeleton.tenancy.models import OrganizationSettings

    from .models import Attachment
    from .storage import list_prefix, storage_for_key

    now = now or timezone.now()
    keys = [
        *list_prefix(f"org/{organization_id}/"),
        *list_prefix(f"org/{organization_id}/branding/"),
        *list_prefix(f"org/{organization_id}/transfers/"),
        *list_prefix(f"org/{organization_id}/documents/"),
    ]
    if not keys:
        return []
    # Live and soft-deleted rows both keep their bytes (with_deleted keeps the tenant filter).
    referenced: set[str] = set()
    for start in range(0, len(keys), 1000):  # Bounded IN lists, whatever the size of the prefix (#308).
        referenced.update(
            Attachment.objects.with_deleted()
            .filter(storage_key__in=keys[start : start + 1000])
            .values_list("storage_key", flat=True)
        )
        # The current logo of the organization (#168) and its icon (#485), in the same batches (#903).
        batch = keys[start : start + 1000]
        referenced |= set(OrganizationSettings.objects.filter(logo_key__in=batch).values_list("logo_key", flat=True))
        referenced |= set(OrganizationSettings.objects.filter(icon_key__in=batch).values_list("icon_key", flat=True))
    # CSV files of exports and imports (#182) leave only with their transfer's retention.
    from skeleton.transfer.models import TransferJob

    for row in TransferJob.objects.values_list("file_key", "report_key"):
        referenced |= {key for key in row if key}
    # Documents (#1185, #1186): the images of templates, live or deleted, and the PDFs of previews.
    from skeleton.documents.storage import referenced_keys

    referenced |= referenced_keys()
    orphans = []
    for key in keys:
        if key in referenced:
            continue
        try:
            modified = storage_for_key(key).get_modified_time(key)
        except (FileNotFoundError, OSError):
            continue
        if timezone.is_naive(modified):
            modified = timezone.make_aware(modified, timezone.get_default_timezone())
        if now - modified >= grace():
            orphans.append(key)
    return orphans


def clean_orphans(*, now: Any = None) -> int:
    """Job handler (periodic, system context of one organization)."""
    from skeleton.tenancy.context import current_context

    from .inline_images import expire_provisional
    from .storage import delete

    # Images of drafts never saved (#1372) are soft deleted first; files.purge takes their bytes.
    expire_provisional(now=now)
    removed = 0
    for key in orphan_keys(current_context().organization_id, now=now):
        delete(key)
        removed += 1
    return removed
