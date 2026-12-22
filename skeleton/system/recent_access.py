"""Recent search accesses (#1384): persistence, retention, privacy and core signal.

Stores only identifiers and timestamps (``organization``, ``user``, ``concept``, ``ref``,
``accessed_at``, ``cleared_at``) in the operational table :class:`~skeleton.system.models.RecentAccess`:
no title, detail or URL ever enters the database. Resolution of stored rows into live, authorized
items (``list_recent``) lives above the kernel in :mod:`skeleton.records.search`.

Recording runs in ``transaction.on_commit`` with ready primitive values inside a fresh context so it
never clears the caller's ``request_memo`` or adds write overhead to the page's budget. Clearing an
item or the list marks ``cleared_at`` and never deletes rows via HTTP; physical deletion happens only
in the declared retention job ``system.recent_access_retention`` (former members, rows older than
``SKELETON_RECENT_ACCESS_RETENTION_DAYS``, and excess beyond 50 per person and organization) or in
identity erasure (:func:`forget_person`).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from .search_providers import HitBadge, SearchSignal, Signal, register_search_signal
from .slots import CORE_OWNER

__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "RETENTION_JOB",
    "SIGNAL_NAME",
    "STORED_LIMIT",
    "VISIBLE_LIMIT",
    "clear_recent",
    "export_for_person",
    "forget_person",
    "purge_here",
    "recent_rows",
    "record_recent_access",
    "register_recent_access",
    "remove_recent",
    "undo_recent",
]

VISIBLE_LIMIT = 10
STORED_LIMIT = 50
DEFAULT_RETENTION_DAYS = 90
RETENTION_JOB = "system.recent_access_retention"
SIGNAL_NAME = f"{CORE_OWNER}.recent"
WRITE_FAILED_EVENT = "search.recent_write_failed"
_SOURCE = "system:recent_access"
_CONCEPT = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]{1,40}")


def _retention_days() -> int:
    raw = getattr(settings, "SKELETON_RECENT_ACCESS_RETENTION_DAYS", DEFAULT_RETENTION_DAYS)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return max(days, 1)


def _validate_concept(concept: Any) -> str:
    if not isinstance(concept, str) or len(concept) > 128 or _CONCEPT.fullmatch(concept) is None:
        raise ValidationError({"concept": gettext("Conceito inválido.")})
    return concept


def _validate_ref(ref: Any) -> UUID:
    if isinstance(ref, UUID):
        return ref
    raise ValidationError({"ref": gettext("Identificador inválido.")})


def _require_member_context(user: Any):
    from skeleton.tenancy.context import current_context

    context = current_context()
    if context.organization_id is None:
        raise PermissionDenied("Organization context required.")
    if context.external:
        raise PermissionDenied("External person has no recent accesses.")
    if context.system:
        raise PermissionDenied("Recent accesses belong to a member request, never system_context.")
    user_id = getattr(user, "pk", None)
    if context.actor is None or user_id is None or str(context.actor) != str(user_id):
        raise PermissionDenied("Only the authenticated actor may access their own recent items.")
    return context


def record_recent_access(*, actor: Any, concept: str, ref: UUID) -> None:
    """Schedule recording one access in ``on_commit`` without clearing the caller's ``request_memo``.

    No-op for API token / REST requests (``credential_scopes`` or ``source`` starting with ``api:``).
    Refuses external persons, mismatched actors or calls outside an organization context.
    """
    clean_concept = _validate_concept(concept)
    clean_ref = _validate_ref(ref)
    context = _require_member_context(actor)
    if context.credential_scopes is not None or str(context.source or "").startswith("api:"):
        return  # REST/token requests never record recent accesses (#1384).
    organization_id = context.organization_id
    user_id = actor.pk
    using = context.using
    now = timezone.now()

    def _commit_write() -> None:
        _write_in_fresh_context(
            organization_id=organization_id,
            user_id=user_id,
            concept=clean_concept,
            ref=clean_ref,
            now=now,
            using=using,
        )

    transaction.on_commit(_commit_write, using=using)


def _write_in_fresh_context(
    *,
    organization_id: UUID,
    user_id: UUID,
    concept: str,
    ref: UUID,
    now: datetime,
    using: str,
) -> None:
    """Persist the upsert in an isolated tenant context so the caller's ``request_memo`` is untouched."""
    from skeleton.common.context import _context, _request_cache
    from skeleton.common.logging import log_internal_error
    from skeleton.tenancy.context import _selected, tenant_context

    tok_ctx = _context.set(None)
    tok_cache = _request_cache.set(None)
    tok_sel = _selected.set(None)
    try:
        with tenant_context(organization_id=organization_id, actor=user_id, source=_SOURCE, using=using):
            _upsert_recent(
                organization_id=organization_id,
                user_id=user_id,
                concept=concept,
                ref=ref,
                now=now,
                using=using,
            )
    except Exception as error:  # noqa: BLE001 - recording a recent access must never break the page
        log_internal_error(WRITE_FAILED_EVENT, error, source=_SOURCE, reason_code=concept)
    finally:
        _selected.reset(tok_sel)
        _request_cache.reset(tok_cache)
        _context.reset(tok_ctx)


def _upsert_recent(
    *,
    organization_id: UUID,
    user_id: UUID,
    concept: str,
    ref: UUID,
    now: datetime,
    using: str,
) -> None:
    from .models import RecentAccess

    updated = (
        RecentAccess.objects.using(using)
        .filter(organization_id=organization_id, user_id=user_id, concept=concept, ref=ref)
        .update(accessed_at=now, cleared_at=None, updated_at=now)
    )
    if updated:
        return
    try:
        with transaction.atomic(using=using):
            RecentAccess.objects.using(using).create(
                organization_id=organization_id,
                user_id=user_id,
                concept=concept,
                ref=ref,
                accessed_at=now,
                cleared_at=None,
            )
    except IntegrityError:
        RecentAccess.objects.using(using).filter(
            organization_id=organization_id, user_id=user_id, concept=concept, ref=ref
        ).update(accessed_at=now, cleared_at=None, updated_at=now)


def recent_queryset(user: Any) -> Any:
    """The non-cleared rows of ``user`` in this organization, to count with others (the home, #1484)."""
    from .models import RecentAccess

    context = _require_member_context(user)
    return RecentAccess.objects.using(context.using).filter(user_id=user.pk, cleared_at__isnull=True)


def recent_rows(user: Any, *, limit: int = STORED_LIMIT) -> list[tuple[str, UUID, datetime]]:
    """Return up to ``limit`` non-cleared ``(concept, ref, accessed_at)`` rows of ``user`` in this organization."""
    from .models import RecentAccess

    context = _require_member_context(user)
    cap = max(1, min(int(limit), STORED_LIMIT))
    return list(
        RecentAccess.objects.using(context.using)
        .filter(user_id=user.pk, cleared_at__isnull=True)
        .order_by("-accessed_at", "-sysid")
        .values_list("concept", "ref", "accessed_at")[:cap]
    )


def remove_recent(user: Any, *, concept: str, ref: UUID) -> bool:
    """Mark one recent access of ``user`` as cleared (never deletes rows by HTTP)."""
    from .models import RecentAccess

    clean_concept = _validate_concept(concept)
    clean_ref = _validate_ref(ref)
    context = _require_member_context(user)
    now = timezone.now()
    updated = (
        RecentAccess.objects.using(context.using)
        .filter(user_id=user.pk, concept=clean_concept, ref=clean_ref, cleared_at__isnull=True)
        .update(cleared_at=now, updated_at=now)
    )
    return updated > 0


def clear_recent(user: Any) -> datetime | None:
    """Mark all live recent accesses of ``user`` in this organization as cleared; returns the batch timestamp."""
    from .models import RecentAccess

    context = _require_member_context(user)
    now = timezone.now()
    updated = (
        RecentAccess.objects.using(context.using)
        .filter(user_id=user.pk, cleared_at__isnull=True)
        .update(cleared_at=now, updated_at=now)
    )
    return now if updated > 0 else None


def undo_recent(
    user: Any,
    *,
    scope: str,
    concept: str = "",
    ref: UUID | None = None,
    batch: datetime | None = None,
) -> int:
    """Restore ``cleared_at = None`` for one item or one clear batch of ``user`` in this organization."""
    from .models import RecentAccess

    context = _require_member_context(user)
    now = timezone.now()
    if scope == "item":
        if ref is None:
            return 0
        clean_concept = _validate_concept(concept)
        clean_ref = _validate_ref(ref)
        return (
            RecentAccess.objects.using(context.using)
            .filter(user_id=user.pk, concept=clean_concept, ref=clean_ref, cleared_at__isnull=False)
            .update(cleared_at=None, updated_at=now)
        )
    if scope == "all" and isinstance(batch, datetime):
        return (
            RecentAccess.objects.using(context.using)
            .filter(user_id=user.pk, cleared_at=batch)
            .update(cleared_at=None, updated_at=now)
        )
    return 0


# --- Core context signal: "Aberto por você hoje" ------------------------------------------------


def annotate_recent_today(*, actor: Any, refs: tuple[tuple[str, UUID], ...]) -> dict[tuple[str, UUID], Signal]:
    """Core signal ``skeleton.recent``: neutral pill (weight 10) for items opened by ``actor`` today."""
    from .models import RecentAccess
    from .search_providers import resolvable_concepts

    if not refs or getattr(actor, "pk", None) is None:
        return {}
    concepts = resolvable_concepts()
    allowed = {(concept, ref) for concept, ref in refs if concept in concepts}
    if not allowed:
        return {}
    start_of_day = timezone.localtime(timezone.now()).replace(hour=0, minute=0, second=0, microsecond=0)
    opened = RecentAccess.objects.filter(
        user_id=actor.pk,
        cleared_at__isnull=True,
        accessed_at__gte=start_of_day,
        concept__in={concept for concept, _ in allowed},
        ref__in={ref for _, ref in allowed},
    ).values_list("concept", "ref")
    badge = HitBadge(text=gettext("Aberto por você hoje"), tone="neutral")
    return {pair: Signal(badge=badge, weight=10) for pair in opened if pair in allowed}


RECENT_SIGNAL = SearchSignal(
    name=SIGNAL_NAME,
    owner_app=CORE_OWNER,
    concept="*",
    providers=(),
    annotate=annotate_recent_today,
    order=900,
)


# --- Retention and LGPD privacy hooks -----------------------------------------------------------


RETENTION_BATCH = 500


def _delete_unchanged(rows, candidates):
    # A window query cannot take row locks. Lock the current versions in a second
    # statement and discard stale positions if a concurrent open refreshed a row.
    locked = rows.filter(pk__in=candidates).order_by("pk").select_for_update()
    unchanged = [pk for pk, stamp in locked.values_list("pk", "accessed_at") if stamp == candidates[pk]]
    return rows.filter(pk__in=unchanged).delete()[0]


def purge_here() -> int:
    """Retention within the system transaction of one organization."""
    from django.db.models import Exists, F, OuterRef, Q, Window
    from django.db.models.functions import RowNumber

    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Membership

    from .models import RecentAccess

    context = current_context()
    if not context.system or context.organization_id is None:
        raise PermissionDenied
    rows = RecentAccess.objects.all()
    active = Membership.objects.filter(user_id=OuterRef("user_id"), is_active=True, deleted_at__isnull=True)
    cutoff = timezone.now() - timedelta(days=_retention_days())
    obsolete = rows.filter(Q(accessed_at__lt=cutoff) | ~Exists(active)).order_by("pk")
    deleted = 0
    while ids := list(obsolete.select_for_update().values_list("pk", flat=True)[:RETENTION_BATCH]):
        deleted += rows.filter(pk__in=ids).delete()[0]

    ranked = rows.annotate(
        position=Window(RowNumber(), partition_by="user_id", order_by=[F("accessed_at").desc(), F("sysid").desc()])
    )
    overflow = ranked.filter(position__gt=STORED_LIMIT).order_by("user_id", "-accessed_at", "-sysid")
    while candidates := dict(overflow.values_list("pk", "accessed_at")[:RETENTION_BATCH]):
        deleted += _delete_unchanged(rows, candidates)
    return deleted


def purge_job(**payload: Any) -> int:
    """``system.recent_access_retention``: one organization, in its system context and transaction."""
    return purge_here()


def forget_person(user_id: UUID) -> int:
    """Identity erasure hook (system context of one organization): physically remove all rows of ``user_id``."""
    from .models import RecentAccess

    return RecentAccess.objects.filter(user_id=user_id).delete()[0]


def export_for_person(user_id: UUID) -> list[dict[str, Any]]:
    """Personal data export hook (tenant context of one organization): concept, sysid and accessed_at."""
    from .models import RecentAccess

    return [
        {
            "concept": row.concept,
            "sysid": row.ref,
            "accessed_at": row.accessed_at,
        }
        for row in RecentAccess.objects.filter(user_id=user_id).order_by("-accessed_at", "-sysid")[:STORED_LIMIT]
    ]


def register_recent_access() -> None:
    """Called from ``SystemConfig.ready()``: retention job and the core ``skeleton.recent`` signal."""
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(JobType(RETENTION_JOB, purge_job, {}, run_as="system", max_attempts=3, owner_app="sk_system"))
    register_periodic(RETENTION_JOB, RETENTION_JOB, every=timedelta(days=1))
    register_search_signal(RECENT_SIGNAL)
