"""Recent search accesses (#1384): records a person recently opened inside one organization.

Stores only identifiers and timestamps (``organization``, ``user``, ``concept``, ``ref``,
``accessed_at``, ``cleared_at``) in the operational table :class:`~skeleton.system.models.RecentAccess`:
no title, detail or URL ever enters the database. When listed, each concept is redrawn live by its
owning app's ``SearchProvider.resolve`` (or by the core for tables marked with
``TableSpec.global_search``), in one batch call per concept, in the request's tenant context, inside
a savepoint and never in ``system_context``. Anything the person no longer reads, was deleted,
anonymized or belongs to a disabled app disappears silently.

Recording runs in ``transaction.on_commit`` with ready primitive values inside a fresh context so it
never clears the caller's ``request_memo`` or adds write overhead to the page's budget. Clearing an
item or the list marks ``cleared_at`` and never deletes rows via HTTP; physical deletion happens only
in the declared retention job ``system.recent_access_retention`` (former members, rows older than
``SKELETON_RECENT_ACCESS_RETENTION_DAYS``, and excess beyond 50 per person and organization) or in
identity erasure (:func:`forget_person`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.functional import Promise
from django.utils.translation import gettext

from skeleton.common.links import is_local_path

from .search_providers import HitBadge, ProviderHit, SearchSignal, Signal, register_search_signal
from .slots import CORE_OWNER

__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "RETENTION_JOB",
    "SIGNAL_NAME",
    "STORED_LIMIT",
    "VISIBLE_LIMIT",
    "RecentItem",
    "clear_recent",
    "export_for_person",
    "forget_person",
    "list_recent",
    "purge_here",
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
FAILED_EVENT = "search.recent_resolve_failed"
DISCARDED_EVENT = "search.recent_resolve_discarded"
WRITE_FAILED_EVENT = "search.recent_write_failed"
_SOURCE = "system:recent_access"
_CONCEPT = re.compile(r"[a-z][a-z0-9_]*\.[a-z0-9_]{1,40}")
_TEXT_LIMIT = 200


@dataclass(frozen=True, slots=True)
class RecentItem:
    """One resolved recent access ready for the palette or search page."""

    concept: str
    concept_label: str
    ref: UUID
    label: str
    url: str
    detail: str = ""
    badges: tuple[HitBadge, ...] = ()
    accessed_at: datetime | None = None


def _retention_days() -> int:
    raw = getattr(settings, "SKELETON_RECENT_ACCESS_RETENTION_DAYS", DEFAULT_RETENTION_DAYS)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return max(days, 1)


def _clean_text(value: Any) -> str:
    if not isinstance(value, (str, Promise)):
        return ""
    return " ".join(str(value).split())[:_TEXT_LIMIT]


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


def list_recent(user: Any, *, limit: int = VISIBLE_LIMIT) -> tuple[RecentItem, ...]:
    """Resolve up to ``limit`` (max 10) recent accesses of ``user`` in the current organization.

    Reads only ``user``'s own non-cleared rows, resolves each concept in one batch call under the
    request's tenant context (inside a savepoint, never ``system_context``), drops unreadable or
    disabled items silently, and attaches context signal badges (#1382, excluding ``skeleton.recent``).
    """
    from skeleton.records.search import annotate_recent_items

    from .models import RecentAccess

    context = _require_member_context(user)
    cap = max(1, min(int(limit), VISIBLE_LIMIT))
    rows = list(
        RecentAccess.objects.using(context.using)
        .filter(user_id=user.pk, cleared_at__isnull=True)
        .order_by("-accessed_at", "-sysid")
        .values_list("concept", "ref", "accessed_at")[:STORED_LIMIT]
    )
    if not rows:
        return ()

    by_concept: dict[str, list[UUID]] = {}
    for concept, ref, _accessed_at in rows:
        refs = by_concept.setdefault(concept, [])
        if ref not in refs:
            refs.append(ref)

    resolved: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    table_specs = _readable_searchable_tables(user)
    providers_by_concept = _resolvable_providers(user)

    for concept, refs in by_concept.items():
        if concept in table_specs:
            resolved.update(_resolve_table(table_specs[concept], user=user, refs=tuple(refs)))
        elif concept in providers_by_concept:
            resolved.update(
                _resolve_provider(providers_by_concept[concept], user=user, concept=concept, refs=tuple(refs))
            )

    items: list[tuple[str, RecentItem]] = []
    for concept, ref, accessed_at in rows:
        hit = resolved.get((concept, ref))
        if hit is None:
            continue
        group_key, concept_label, label, url, detail = hit
        items.append(
            (
                group_key,
                RecentItem(
                    concept=concept,
                    concept_label=concept_label,
                    ref=ref,
                    label=label,
                    url=url,
                    detail=detail,
                    accessed_at=accessed_at,
                ),
            )
        )
        if len(items) >= cap:
            break

    if not items:
        return ()
    return annotate_recent_items(items, user=user)


def _readable_searchable_tables(user: Any) -> dict[str, Any]:
    from skeleton.records.search import searchable_specs

    return {spec.model._meta.label_lower: spec for spec in searchable_specs(user)}


def _resolvable_providers(user: Any) -> dict[str, Any]:
    from .search_providers import visible_providers

    mapping: dict[str, Any] = {}
    for provider in visible_providers(user):
        if provider.concept and provider.resolve is not None and provider.concept not in mapping:
            mapping[provider.concept] = provider
    return mapping


def _resolve_table(
    spec: Any, *, user: Any, refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    from skeleton.records.references import label_field, reference_label
    from skeleton.records.search import _label, _record_url
    from skeleton.records.services import record_queryset
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    key = spec.model._meta.label_lower
    concept_label = _label(spec)
    name = label_field(spec.model)
    queryset = record_queryset(spec, user=user).filter(pk__in=refs).only("sysid", *([name] if name else []))
    out: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    for row in queryset:
        url = _record_url(organization_id, key, row.pk)
        label = _clean_text(reference_label(row, user=user))
        if label and is_local_path(url):
            out[(key, row.pk)] = (key, concept_label, label, url, "")
    return out


def _resolve_provider(
    provider: Any, *, user: Any, concept: str, refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    from skeleton.common.logging import log_internal_error
    from skeleton.records.search import REFUSALS

    try:
        with transaction.atomic():
            raw = provider.resolve(actor=user, refs=refs)
            return sanitize_resolved_hits(provider, concept, raw, refs)
    except REFUSALS:
        return {}
    except Exception as error:  # noqa: BLE001 - a broken resolver drops only its own items
        log_internal_error(FAILED_EVENT, error, source=_SOURCE, reason_code=provider.name)
        return {}


def sanitize_resolved_hits(
    provider: Any, concept: str, raw: Any, allowed_refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    """Validate and sanitize what ``provider.resolve`` returned: only ``allowed_refs`` and local URLs."""
    from skeleton.common.logging import security_event

    if not isinstance(raw, Mapping):
        raise TypeError("A search provider resolve must return Mapping[UUID, ProviderHit].")
    allowed = set(allowed_refs)
    concept_label = _clean_text(provider.label)
    out: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    discarded = 0
    for ref, hit in raw.items():
        if ref not in allowed:
            continue
        if not isinstance(hit, ProviderHit):
            discarded += 1
            continue
        label = _clean_text(hit.label)
        if not label or not is_local_path(hit.url):
            discarded += 1
            continue
        out[(concept, ref)] = (provider.name, concept_label, label, hit.url, _clean_text(hit.detail))
    if discarded:
        security_event(
            DISCARDED_EVENT, level=logging.WARNING, source=_SOURCE, reason_code=provider.name, count=discarded
        )
    return out


# --- Core context signal: "Aberto por você hoje" ------------------------------------------------


def annotate_recent_today(*, actor: Any, refs: tuple[UUID, ...]) -> dict[UUID, Signal]:
    """Core signal ``skeleton.recent``: neutral pill (weight 10) for items opened by ``actor`` today."""
    from .models import RecentAccess
    from .search_providers import resolvable_concepts

    if not refs or getattr(actor, "pk", None) is None:
        return {}
    concepts = resolvable_concepts()
    if not concepts:
        return {}
    start_of_day = timezone.localtime(timezone.now()).replace(hour=0, minute=0, second=0, microsecond=0)
    opened = RecentAccess.objects.filter(
        user_id=actor.pk,
        cleared_at__isnull=True,
        accessed_at__gte=start_of_day,
        concept__in=concepts,
        ref__in=refs,
    ).values_list("ref", flat=True)
    badge = HitBadge(text=gettext("Aberto por você hoje"), tone="neutral")
    return {ref: Signal(badge=badge, weight=10) for ref in opened}


RECENT_SIGNAL = SearchSignal(
    name=SIGNAL_NAME,
    owner_app=CORE_OWNER,
    concept="*",
    providers=(),
    annotate=annotate_recent_today,
    order=900,
)


# --- Retention and LGPD privacy hooks -----------------------------------------------------------


def purge_here() -> int:
    """Retention job for one organization (runs in system context): ex-members, expired rows, cap of 50."""
    from django.db.models import Count

    from skeleton.tenancy.models import Membership

    from .models import RecentAccess

    active_users = set(
        Membership.objects.filter(is_active=True, deleted_at__isnull=True).values_list("user_id", flat=True)
    )
    cutoff = timezone.now() - timedelta(days=_retention_days())
    deleted = 0

    # 1. Rows of former or inactive members.
    deleted += RecentAccess.objects.exclude(user_id__in=active_users).delete()[0]
    # 2. Rows older than the retention period.
    deleted += RecentAccess.objects.filter(accessed_at__lt=cutoff).delete()[0]
    # 3. Excess rows beyond STORED_LIMIT (50) per person in this organization.
    crowded_users = (
        RecentAccess.objects.values("user_id")
        .annotate(total=Count("sysid"))
        .filter(total__gt=STORED_LIMIT)
        .values_list("user_id", flat=True)
    )
    for user_id in crowded_users:
        overflow_ids = list(
            RecentAccess.objects.filter(user_id=user_id)
            .order_by("-accessed_at", "-sysid")
            .values_list("sysid", flat=True)[STORED_LIMIT:]
        )
        if overflow_ids:
            deleted += RecentAccess.objects.filter(sysid__in=overflow_ids).delete()[0]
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
