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


def _references():
    from skeleton.common.keyset import iter_values
    from skeleton.documents.storage import pending_image_keys, stored_keys
    from skeleton.tenancy.models import OrganizationSettings
    from skeleton.transfer.retention import referenced_keys

    from .models import Attachment

    for (key,) in iter_values(Attachment.objects.with_deleted(), "storage_key"):
        yield key
    for logo, icon in iter_values(OrganizationSettings.objects.all(), "logo_key", "icon_key"):
        yield logo
        yield icon
    yield from referenced_keys()
    yield from stored_keys()
    yield from pending_image_keys()


def _candidates(organization_id):
    from skeleton.tenancy.context import current_context

    from .storage import KEY, StorageError, iter_prefix

    if str(current_context().organization_id) != str(organization_id):
        raise StorageError("Invalid organization.")
    for suffix in ("", "branding/", "transfers/", "documents/"):
        prefix = f"org/{organization_id}/{suffix}"
        yield from (k for k in iter_prefix(prefix) if KEY.fullmatch(k) and k.startswith(prefix))


def _orphan_keys(organization_id, now):
    import sqlite3
    from contextlib import closing

    from .storage import storage_for_key

    # Anonymous, disk-backed scratch index (never the instance database). Only opaque
    # object keys. Finish every listing and the single snapshot pass before deleting.
    cutoff = (now or timezone.now()) - grace()
    with closing(sqlite3.connect("")) as index:
        index.execute("CREATE TABLE candidates (key TEXT PRIMARY KEY) WITHOUT ROWID")
        index.executemany("INSERT OR IGNORE INTO candidates VALUES (?)", ((k,) for k in _candidates(organization_id)))
        if not index.execute("SELECT 1 FROM candidates LIMIT 1").fetchone():
            return
        index.executemany("DELETE FROM candidates WHERE key = ?", ((k,) for k in _references() if k))
        for (key,) in index.execute("SELECT key FROM candidates ORDER BY key"):
            try:
                modified = storage_for_key(key).get_modified_time(key)
            except OSError:
                continue
            if timezone.is_naive(modified):
                modified = timezone.make_aware(modified, timezone.get_default_timezone())
            if modified <= cutoff:
                yield key


def orphan_keys(organization_id: Any, *, now: Any = None) -> list[str]:
    return list(_orphan_keys(organization_id, now))


def clean_orphans(*, now: Any = None) -> int:
    """Job handler (periodic, system context of one organization)."""
    from skeleton.tenancy.context import current_context

    from .inline_images import expire_provisional
    from .storage import delete

    # Images of drafts never saved (#1372) are soft deleted first; files.purge takes their bytes.
    expire_provisional(now=now)
    removed = 0
    for key in _orphan_keys(current_context().organization_id, now):
        delete(key)
        removed += 1
    return removed
