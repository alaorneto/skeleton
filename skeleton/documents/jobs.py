"""Jobs of documents (#1185, #1186): the PDF is only ever rendered here, never in a request.

``documents.preview`` renders a sample of a template for its administrator, in the
administrator's own context (a revoked capability fails closed), and keeps it a day;
``documents.preview_retention`` deletes the expired previews with their bytes. Payloads carry
only identifiers.
"""

from __future__ import annotations

import io
import logging
from datetime import timedelta
from typing import Any

from django.utils import formats, timezone

PREVIEW_JOB = "documents.preview"
PREVIEW_RETENTION_JOB = "documents.preview_retention"
PREVIEW_LIFETIME = timedelta(days=1)

logger = logging.getLogger("skeleton.documents")


def organization_name() -> str:
    """The public name of the context organization (``{organizacao}``), as its emails show it."""
    from skeleton.tenancy.email_brand import email_brand

    try:
        return str(email_brand().get("name") or "")
    except Exception:  # noqa: BLE001 - a missing brand leaves the placeholder empty
        return ""


def issue_date(moment: Any = None) -> str:
    return formats.date_format(timezone.localtime(moment or timezone.now()).date(), "SHORT_DATE_FORMAT")


def sample_values(template: Any) -> dict[str, str]:
    """Values that show where each placeholder of the default body goes."""
    from .fields import BODY_FIXED, placeholders

    values = {name: f"[{name}]" for name in placeholders(template.body_markdown) - set(BODY_FIXED)}
    values.update(
        organizacao=organization_name(),
        titulo=template.name,
        numero="0001",
        data=issue_date(),
    )
    return values


def request_preview(*, actor: Any, template_id: Any) -> Any:
    """Queue a sample PDF of a template; the page follows it with ``operation_status``."""
    from skeleton.access.capabilities import DOCUMENTS_MANAGE
    from skeleton.access.services import organization_lock
    from skeleton.jobs.services import enqueue

    from .models import DocumentPreview, DocumentTemplate

    with organization_lock(actor, capability=DOCUMENTS_MANAGE) as organization:
        template = DocumentTemplate.objects.filter(pk=template_id).first()
        if template is None:
            raise DocumentTemplate.DoesNotExist
        preview = DocumentPreview(
            organization=organization,
            template=template,
            requester=actor,
            expires_at=timezone.now() + PREVIEW_LIFETIME,
        )
        preview.save()
        enqueue(PREVIEW_JOB, organization_id=organization.pk, payload={"preview_id": str(preview.pk)}, actor=actor)
        return preview


def run_preview(*, actor: Any, preview_id: Any) -> None:
    """Job handler (tenant context of the administrator who asked)."""
    from skeleton.access.capabilities import DOCUMENTS_MANAGE, has_capability
    from skeleton.files.storage import StorageError, delete, put_stream

    from .models import DocumentPreview
    from .rendering import RenderError, render_pdf
    from .storage import assets_of, object_key

    preview = (
        DocumentPreview.objects.select_for_update()
        .select_related("template")
        .filter(pk=preview_id, requester=actor)
        .first()
    )
    if preview is None or preview.state != DocumentPreview.State.PENDING:
        return
    template = preview.template
    if not has_capability(actor, DOCUMENTS_MANAGE) or template.deleted_at is not None:
        _fail(preview, "forbidden")
        return
    snapshot = template.snapshot()
    try:
        result = render_pdf(
            template.page_spec(),
            title=template.name,
            body_markdown=template.body_markdown,
            header_markdown=template.header_markdown,
            footer_markdown=template.footer_markdown,
            values=sample_values(template),
            assets=assets_of(snapshot),
        )
    except RenderError as error:
        _fail(preview, error.code)
        return
    key = object_key(preview.organization_id)
    try:
        put_stream(key, io.BytesIO(result.content), max_bytes=len(result.content))
    except StorageError:
        _fail(preview, "storage")
        return
    try:
        preview.state = DocumentPreview.State.AVAILABLE
        preview.file_key = key
        preview.page_count = result.page_count
        preview.save(update_fields={"state", "file_key", "page_count"})
    except BaseException:
        delete(key)
        raise


def _fail(preview: Any, code: str) -> None:
    logger.info("documents.preview_failed", extra={"error_code": code})
    preview.state = preview.State.FAILED
    preview.error_code = code
    preview.save(update_fields={"state", "error_code"})


def clean_previews(*, now: Any = None) -> int:
    """Delete expired previews and their bytes (daily, system context of one organization)."""
    from skeleton.files.storage import StorageError, delete

    from .models import DocumentPreview

    now = now or timezone.now()
    removed = 0
    for preview in DocumentPreview.objects.filter(expires_at__lte=now).order_by("expires_at"):
        if preview.file_key:
            try:
                delete(preview.file_key)
            except StorageError:
                pass
        DocumentPreview.objects.filter(pk=preview.pk).delete()
        removed += 1
    return removed


def register_document_jobs() -> None:
    from datetime import time

    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    # One attempt: the rendering is deterministic, a retry would fail the same way.
    register_job_type(
        JobType(
            PREVIEW_JOB,
            run_preview,
            {"preview_id": "uuid"},
            run_as="actor",
            max_attempts=1,
            timeout_s=300,
            owner_app="sk_documents",
        )
    )
    register_job_type(
        JobType(PREVIEW_RETENTION_JOB, clean_previews, {}, run_as="system", max_attempts=3, owner_app="sk_documents")
    )
    register_periodic(PREVIEW_RETENTION_JOB, PREVIEW_RETENTION_JOB, daily_at=time(3, 40))
