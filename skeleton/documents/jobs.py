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

RENDER_JOB = "documents.render"
NOTIFY_JOB = "documents.notify"
READY_TYPE = "documents.ready"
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


def run_render(*, actor: Any, document_id: Any) -> None:
    """Job handler (tenant context of the person who issued): render, store, count, seal, notify.

    The target is authorized again here: a person who lost ``read`` or the issue action since the
    issue gets ``forbidden``. Every failure ends the document as ``failed`` with a code and leaves
    no object behind; an unexpected error is logged and ends as ``internal``.
    """
    from django.db import transaction

    from .models import Document

    document = Document.objects.select_for_update().filter(pk=document_id, requested_by=actor).first()
    if document is None or document.state != Document.State.PENDING:
        return
    stored: list[str] = []
    try:
        with transaction.atomic():
            code = _render(actor, document, stored)
    except Exception:  # noqa: BLE001 - the document must end, whatever broke
        logger.exception("documents.render_failed")
        code = "internal"
    if code:
        for key in stored:
            _delete(key)
        document = Document.objects.get(pk=document.pk)
        _fail(document, code)
    _enqueue_notice(document)


def _render(actor: Any, document: Any, stored: list[str]) -> str:
    """Render and seal ``document``; return a failure code, or an empty string when it is sealed."""
    import hashlib

    from django.core.exceptions import PermissionDenied
    from django.http import Http404

    from skeleton.files.quota import QuotaExceeded, reserve
    from skeleton.files.storage import StorageError, put_stream
    from skeleton.records.sealing import seal_record

    from .rendering import PageSpec, RenderError, render_pdf
    from .services import document_spec, issuable_target
    from .storage import assets_of, object_key

    try:
        spec = document_spec(document.target_table.model_label)
        record = issuable_target(spec, document.target_sysid, user=actor)
    except (Http404, PermissionDenied):
        return "forbidden"
    document.state = document.State.RENDERING
    document.save(update_fields={"state"})
    snapshot = document.template_snapshot or {}
    try:
        images, printed = body_images_of(document, record)
        result = render_pdf(
            PageSpec.from_dict(snapshot),
            title=document.title,
            body_markdown=document.body_markdown,
            header_markdown=snapshot.get("header_markdown", ""),
            footer_markdown=snapshot.get("footer_markdown", ""),
            values=document.values,
            assets=assets_of(snapshot),
            images=images,
        )
    except RenderError as error:
        return error.code
    key = object_key(document.organization_id)
    try:
        size = put_stream(key, io.BytesIO(result.content), max_bytes=len(result.content))
    except StorageError:
        return "storage"
    stored.append(key)
    try:
        reserve(document.organization_id, size)
    except QuotaExceeded:
        return "quota_exceeded"
    document.state = document.State.AVAILABLE
    document.storage_key = key
    document.size = size
    document.sha256 = hashlib.sha256(result.content).hexdigest()
    document.page_count = result.page_count
    document.rendered_at = timezone.now()
    document.images = printed
    document.save(update_fields={"state", "storage_key", "size", "sha256", "page_count", "rendered_at", "images"})
    seal_record(document, user=actor, expected_revision=document.revision)
    return ""


def max_images() -> int:
    from django.conf import settings

    return int(getattr(settings, "SKELETON_DOCUMENTS_MAX_IMAGES", 50))


def max_image_bytes() -> int:
    from django.conf import settings

    return int(getattr(settings, "SKELETON_DOCUMENTS_MAX_IMAGE_BYTES", 20 * 1024 * 1024))


def body_images_of(document: Any, record: Any) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The bytes of the images the body cites and what the seal records of them (#1391).

    Runs in the job, in the context of the person who issued, right after ``record`` was authorized
    again: each image must be a live, ``available`` image of that record (never a system context),
    read from the organization's storage and checked against its SHA-256. Raises ``RenderError``
    with ``too_many_images``, ``image_unavailable`` or ``images_too_large``.
    """
    from skeleton.files.inline_images import ImageUnavailable, image_content, record_images

    from .rendering import Asset, RenderError, body_images

    sources = body_images(document.body_markdown, document.values)
    if not sources:
        return {}, []
    if len(sources) > max_images():
        raise RenderError("too_many_images", f"{len(sources)} images")
    try:
        rows = record_images(record, sources, table_id=document.target_table_id)
    except ImageUnavailable:
        raise RenderError("image_unavailable") from None
    if sum(row.size for row in rows) > max_image_bytes():
        raise RenderError("images_too_large")
    images = {}
    for src, row in zip(sources, rows, strict=True):
        try:
            images[src] = Asset(image_content(row), row.content_type)
        except ImageUnavailable:
            raise RenderError("image_unavailable") from None
    return images, [{"sysid": str(row.pk), "sha256": row.sha256} for row in rows]


def _delete(key: str) -> None:
    from skeleton.files.storage import StorageError, delete

    try:
        delete(key)
    except StorageError:
        pass


def _enqueue_notice(document: Any) -> None:
    from skeleton.jobs.services import enqueue

    enqueue(
        NOTIFY_JOB,
        organization_id=document.organization_id,
        payload={"document_id": str(document.pk)},
        idempotency_key=f"documents.notify:{document.pk}",
    )


def notify_ready(*, document_id: Any) -> None:
    """Job handler (system context of the organization): tell the person who issued."""
    from skeleton.notifications.services import Recipients, notify

    from .models import Document

    document = Document.objects.filter(pk=document_id, state__in=("available", "failed")).first()
    if document is None:
        return
    notify(
        READY_TYPE,
        recipients=Recipients(users=(document.requested_by_id,)),
        payload={"document": str(document.pk), "estado": str(document.get_state_display())},
        dedupe_key=f"document:{document.pk}:{document.state}",
    )


def document_url(user: Any, row: Any) -> str | None:
    """Where the notice leads: the document's page, only while the person still reads its target."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.http import Http404
    from django.urls import NoReverseMatch, reverse

    from .services import readable_document

    try:
        document = readable_document(row.payload.get("document"), user=user)
        return reverse(
            "documents:document", kwargs={"organization_id": row.organization_id, "document_id": document.pk}
        )
    except (Http404, PermissionDenied, NoReverseMatch, ValueError, ValidationError):
        return None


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
    # Runs as the person who issued: a revoked access fails closed in the job (#1186).
    register_job_type(
        JobType(
            RENDER_JOB,
            run_render,
            {"document_id": "uuid"},
            run_as="actor",
            max_attempts=1,
            timeout_s=300,
            owner_app="sk_documents",
        )
    )
    register_job_type(
        JobType(
            NOTIFY_JOB, notify_ready, {"document_id": "uuid"}, run_as="system", max_attempts=3, owner_app="sk_documents"
        )
    )
    from django.utils.translation import gettext_lazy

    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type

    register_notification_type(
        NotificationType(
            READY_TYPE,
            gettext_lazy("Documento emitido"),
            payload_fields=("document", "estado"),
            open_url=document_url,
            owner_app="sk_documents",
            context="organization",
            description=gettext_lazy("Quando um documento em PDF que você emitiu fica pronto ou falha"),
            fields=(NotificationField("estado", gettext_lazy("Estado")),),
            title=gettext_lazy("Seu documento terminou: {estado}"),
        )
    )
