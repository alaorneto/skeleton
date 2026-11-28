"""CSV export of the filtered audit log (#186), on top of the transfer pipeline of #182.

Only the organization administrator exports, with the same filters as the audit page
(``skeleton.audit.filters``). The job reads through ``AuditLogService.events`` as the
requester, so the rows and the redaction are exactly what the screen shows, and above
``SKELETON_EXPORT_MAX_ROWS`` it fails without a partial file. The global audit of the platform
has no organization and stays out: every transfer belongs to one organization.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.exceptions import PermissionDenied
from django.utils import timezone

AUDIT_KEY = "sk_audit.auditevent"
COLUMNS = (
    "created_at",
    "model_label",
    "record_sysid",
    "record_revision",
    "operation",
    "actor_sysid",
    "request_id",
    "source",
    "changes",
)


def _require_administrator(user: Any) -> None:
    from skeleton.access.policies import is_organization_admin

    if not is_organization_admin(user):
        raise PermissionDenied("Organization administrator required.")


def request_audit_export(*, user: Any, params: Any) -> Any:
    """Validate the filters now and enqueue the export in the caller's transaction."""
    from skeleton.audit.filters import parse_audit_filters
    from skeleton.jobs.services import enqueue
    from skeleton.tenancy.context import current_context

    from .exports import EXPORT_JOB, retention
    from .models import TransferJob

    _require_administrator(user)
    filters = {name: str(value) for name, value in params.items() if name not in {"page", "page_size"} and value}
    parse_audit_filters(filters)
    transfer = TransferJob(
        organization_id=current_context().organization_id,
        requester=user,
        kind=TransferJob.Kind.EXPORT,
        table_key=AUDIT_KEY,
        filters=filters,
        expires_at=timezone.now() + retention(),
    )
    transfer.save()
    enqueue(EXPORT_JOB, organization_id=transfer.organization_id, payload={"transfer_id": transfer.pk}, actor=user)
    return transfer


def _filtered_audit_queryset(*, actor: Any, filters: dict[str, Any]) -> Any:
    from skeleton.access.policies import authorized_audit_queryset
    from skeleton.audit.models import AuditEvent

    events = authorized_audit_queryset(actor)
    if filters.get("model_label") is not None:
        events = events.filter(model_label=filters["model_label"])
    if filters.get("record_id") is not None:
        events = events.filter(record_sysid=filters["record_id"])
    if filters.get("since") is not None:
        events = events.filter(created_at__gte=filters["since"])
    if filters.get("until") is not None:
        events = events.filter(created_at__lt=filters["until"])
    if filters.get("actor_id") is not None:
        events = events.filter(actor_sysid=filters["actor_id"])
    if filters.get("operation") is not None:
        if filters["operation"] not in AuditEvent.Operation.values:
            raise ValueError("unknown_operation")
        events = events.filter(operation=filters["operation"])
    if filters.get("request_id") is not None:
        events = events.filter(request_id=filters["request_id"])
    return events


def build_audit_csv_stream(*, actor: Any, transfer: Any) -> tuple[Any, int] | str:
    """Stream the filtered audit CSV via keyset pagination into a spooled temporary file (#905)."""
    from skeleton.audit.filters import parse_audit_filters
    from skeleton.audit.presentation import visible_audit_changes

    from .csvio import write_csv_stream
    from .exports import max_rows

    try:
        _require_administrator(actor)
        filters = parse_audit_filters(transfer.filters)
        events = _filtered_audit_queryset(actor=actor, filters=filters).order_by("pk")
    except PermissionDenied:
        return "unavailable"
    except Exception:  # noqa: BLE001 - stored filters were validated at request time
        return "unavailable"
    limit = max_rows()
    if events.count() > limit:
        return "too_many_rows"
    chunk = 500

    def iter_rows():
        cursor = None
        emitted = 0
        while emitted < limit:
            page_qs = events.filter(pk__gt=cursor) if cursor is not None else events
            page = list(page_qs[: min(chunk, limit - emitted)])
            if not page:
                break
            cursor = page[-1].pk
            for event in page:
                changes = json.dumps(visible_audit_changes(event), ensure_ascii=False, sort_keys=True)
                yield [
                    event.created_at,
                    event.model_label,
                    event.record_sysid,
                    event.record_revision,
                    event.operation,
                    event.actor_sysid,
                    event.request_id,
                    event.source,
                    changes,
                ]
                emitted += 1

    return write_csv_stream(COLUMNS, iter_rows())


def build_audit_csv(*, actor: Any, transfer: Any) -> tuple[bytes, int] | str:
    """The CSV bytes and row count, or an error code."""
    built = build_audit_csv_stream(actor=actor, transfer=transfer)
    if isinstance(built, str):
        return built
    stream, count = built
    try:
        return stream.read(), count
    finally:
        stream.close()


def can_download(user: Any) -> bool:
    try:
        _require_administrator(user)
    except PermissionDenied:
        return False
    return True
