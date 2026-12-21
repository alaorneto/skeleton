"""Attachments inherit authorization from their target record.

Reading attachments needs read on the target; uploading, removing and
restoring need update on it. A target of another organization, a deleted
target and a table without opt-in all answer 404.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import IO, Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate

from .quota import QuotaExceeded, release, reserve
from .scanning import enqueue_scan, scanning_enabled
from .sniffing import HEAD_BYTES, detect
from .storage import ObjectTooLarge, object_key, put_stream


class UploadTooLarge(ValidationError):
    def __init__(self):
        super().__init__(gettext("O arquivo excede o limite permitido."), code="too_large")


def _precheck_quota(organization_id, size: int) -> None:
    """Cheap refusal before reading the bytes; the binding check is ``quota.reserve`` under lock."""
    from .quota import quota_for, usage_for

    quota, _ = quota_for(organization_id)
    if quota is not None and usage_for(organization_id).bytes_used + size > quota:
        from skeleton.common.entitlements import storage_capped

        raise QuotaExceeded(capped=storage_capped(organization_id))


class StorageChanged(ValidationError):
    """The organization's storage location changed during the upload (#903): nothing was kept."""

    def __init__(self):
        super().__init__(
            gettext("O local de armazenamento da organização mudou durante o envio. Envie o arquivo de novo."),
            code="storage_changed",
        )


class UnsupportedFileType(ValidationError):
    def __init__(self):
        super().__init__(
            gettext("Tipo de arquivo não permitido ou inconsistente com a extensão."), code="unsupported_type"
        )


def attachment_spec(key):
    """The spec of an authorizable table (exposed or derived, #563) that opted in to attachments; else 404."""
    from skeleton.access.derivation import is_authorizable
    from skeleton.access.policies import refuse_external
    from skeleton.system.registry import get_spec

    refuse_external()
    try:
        spec = get_spec(key)
    except (KeyError, LookupError, TypeError):
        raise Http404 from None
    if spec.attachments is None or not is_authorizable(spec.model):
        raise Http404
    return spec


def policy(spec):
    if spec.attachments is None:
        raise Http404  # Tables without opt-in have no attachment surface at all.
    return spec.attachments


def readable_target(spec, target_sysid, *, user):
    """The live target if the actor can read it; otherwise 404 (missing, foreign or not readable)."""
    from skeleton.access.policies import authorized_queryset

    policy(spec)
    try:
        record = authorized_queryset(spec.model, user=user, action="read").filter(pk=target_sysid).first()
    except PermissionDenied:
        record = None
    if record is None:
        raise Http404
    return record


def writable_target(spec, target_sysid, *, user):
    """Read first (404), then update (403): someone who sees the record learns only that writing is denied.

    A sealed target whose ``SealPolicy`` freezes the attachments refuses every change (#529).
    """
    from skeleton.access.policies import require_record_action
    from skeleton.records.sealing import require_open

    record = readable_target(spec, target_sysid, user=user)
    require_record_action(record, user=user, action="update")
    return require_open(spec, record, "attachments")


def system_target(spec, target_sysid):
    """The live target in the organization of a system context (#1463); the caller checked the owning app.

    No person, so no record authorization: the tenant manager keeps the organization, and a sealed
    target whose ``SealPolicy`` freezes the attachments still refuses.
    """
    from skeleton.records.sealing import require_open

    policy(spec)
    record = spec.model.objects.filter(pk=target_sysid).first()
    if record is None or getattr(record, "deleted_at", None) is not None:
        raise Http404
    return require_open(spec, record, "attachments")


def _table(spec):
    from skeleton.system.models import TableDefinition

    return TableDefinition.objects.get(model_label=spec.model._meta.label_lower, available=True)


def attachments_for(spec, target_sysid, *, user, include_deleted: bool = False):
    from .models import Attachment

    record = readable_target(spec, target_sysid, user=user)
    queryset = Attachment.objects.with_deleted() if include_deleted else Attachment.objects.all()
    # The images of formatted text (#1372) belong to the record too, but are never listed here.
    return queryset.filter(
        target_table=_table(spec), target_sysid=record.pk, purpose=Attachment.Purpose.ATTACHMENT
    ).order_by("created_at", "sysid")


def _clean_filename(name: str) -> str:
    from pathlib import PurePath

    name = PurePath(str(name).replace("\\", "/")).name.strip()
    if not name or len(name) > 255 or any(ord(char) < 32 for char in name):
        raise ValidationError({"file": gettext("Nome de arquivo inválido.")})
    return name


def upload(spec, target_sysid, *, user, stream: IO[bytes], filename: str, size: int | None = None):
    """Store the bytes privately and record the metadata in the current transaction."""

    rules = policy(spec)
    record = writable_target(spec, target_sysid, user=user) if user is not None else system_target(spec, target_sysid)
    limit = upload_limit(rules)
    if size is not None and size > limit:
        raise UploadTooLarge()
    if size is not None:
        _precheck_quota(record.organization_id, size)
    name = _clean_filename(filename)
    head = stream.read(HEAD_BYTES)
    kind = detect(head, name)
    if kind is None or kind not in rules.types:
        raise UnsupportedFileType()
    return store(
        spec,
        organization_id=record.organization_id,
        target_sysid=record.pk,
        filename=name,
        content_type=kind,
        head=head,
        stream=stream,
        limit=limit,
    )


def upload_limit(rules) -> int:
    return min(rules.max_bytes, settings.SKELETON_UPLOAD_MAX_BYTES)


def store(spec, *, organization_id, target_sysid, filename, content_type, head, stream, limit, **fields):
    """Write the bytes and the row of an attachment already authorized by the caller (also #1372).

    The bytes go first; the quota is reserved under the organization lock, then the row is saved
    in the caller's transaction and, with an antivirus, the scan job is queued with it.
    """
    from .models import Attachment

    digest = hashlib.sha256()

    class Hashing:
        def __init__(self):
            self.first = head

        def read(self, amount: int = -1) -> bytes:
            if self.first:
                chunk, self.first = self.first, b""
            else:
                chunk = stream.read(amount)
            digest.update(chunk)
            return chunk

    attachment_id = uuid.uuid4()
    key = object_key(organization_id, attachment_id)
    from .locations import assigned_location_id, location_for, storage_of
    from .storage import private_storage

    used = location_for(organization_id)
    try:
        stored = put_stream(key, Hashing(), max_bytes=limit)
    except ObjectTooLarge:
        raise UploadTooLarge() from None
    try:
        # Organization, then usage locked in this transaction: concurrent uploads serialize here,
        # and so does a change of the organization's location (assign_storage takes the same lock).
        reserve(organization_id, stored)
        if assigned_location_id(organization_id) != getattr(used, "pk", None):
            raise StorageChanged()
    except (QuotaExceeded, StorageChanged):
        # The bytes went to ``used``: delete them there, whatever the cache answers now.
        (storage_of(used) if used is not None else private_storage()).delete(key)
        raise
    scan = scanning_enabled()
    attachment = Attachment(
        sysid=attachment_id,
        organization_id=organization_id,
        target_table=_table(spec),
        target_sysid=target_sysid,
        filename=filename,
        content_type=content_type,
        size=stored,
        sha256=digest.hexdigest(),
        storage_key=key,
        state=Attachment.State.PENDING if scan else Attachment.State.AVAILABLE,
        **fields,
    )
    try:
        attachment.save()
    except Exception:
        from .storage import delete

        delete(key)  # The row did not persist: never keep its bytes.
        raise
    if scan:
        enqueue_scan(attachment)  # Same transaction: a rollback leaves neither row nor job.
    return attachment


def _locked(spec, target_sysid, attachment_id, *, user, include_deleted: bool):
    from .models import Attachment

    record = writable_target(spec, target_sysid, user=user) if user is not None else system_target(spec, target_sysid)
    queryset = Attachment.objects.with_deleted() if include_deleted else Attachment.objects.all()
    attachment = (
        queryset.select_for_update()
        .filter(
            pk=attachment_id,
            target_table=_table(spec),
            target_sysid=record.pk,
            purpose=Attachment.Purpose.ATTACHMENT,
        )
        .first()
    )
    if attachment is None:
        raise Http404
    return attachment


def remove(spec, target_sysid, attachment_id, *, user, revision: int | None) -> Any:
    """Soft delete with CAS; the bytes stay until retention so restore keeps working.

    ``revision=None`` (only the system job of the owning app, #1465) removes the current revision,
    with the row locked.
    """
    attachment = _locked(spec, target_sysid, attachment_id, user=user, include_deleted=False)
    if revision is not None and attachment.revision != revision:
        raise ConcurrentUpdate("Attachment revision is stale.")
    attachment.delete()
    release(attachment.organization_id, attachment.size)
    return attachment


def restore(spec, target_sysid, attachment_id, *, user, revision: int) -> Any:
    attachment = _locked(spec, target_sysid, attachment_id, user=user, include_deleted=True)
    if attachment.deleted_at is None:
        raise Http404
    if attachment.revision != revision:
        raise ConcurrentUpdate("Attachment revision is stale.")
    if attachment.state == attachment.State.PURGED:
        # The bytes are gone after the retention (#192): the attachment cannot come back.
        raise ValidationError(
            {"attachment": gettext("O conteúdo deste anexo foi expurgado e não pode ser restaurado.")}
        )
    reserve(attachment.organization_id, attachment.size)  # Above the quota: QuotaExceeded (409).
    attachment.restore()
    return attachment


ATTACHMENT_FIELDS = (
    "sysid",
    "revision",
    "filename",
    "content_type",
    "size",
    "sha256",
    "state",
    "created_at",
    "created_by",
    "deleted_at",
)


def attachment_schema() -> dict[str, Any]:
    """OpenAPI schema of :func:`attachment_data` (#178), typed by ``_meta``."""
    from skeleton.common.schema import model_fields

    from .models import Attachment

    return model_fields(Attachment, ATTACHMENT_FIELDS)


def attachment_data(attachment) -> dict[str, Any]:
    """Public metadata; ``storage_key`` never leaves the server."""
    return {name: getattr(attachment, name) for name in ATTACHMENT_FIELDS}


def external_attachment(attachment_id, *, user):
    """The available attachment an external person may download in the portal (#534); otherwise 404.

    The table's ``AttachmentPolicy.external_reader`` decides from the live target record; a deleted,
    purged, pending or quarantined attachment, one of a table without the reader, or of another
    organization looks the same as a missing one.
    """
    from skeleton.system.registry import get_spec
    from skeleton.tenancy.context import current_context

    from .models import Attachment

    if not current_context().external:
        raise Http404
    attachment = (
        Attachment.objects.select_related("target_table")
        .filter(pk=attachment_id, state=Attachment.State.AVAILABLE, purpose=Attachment.Purpose.ATTACHMENT)
        .first()
    )
    if attachment is None or not attachment.target_table.model_label:
        raise Http404
    try:
        spec = get_spec(attachment.target_table.model_label)
    except (KeyError, LookupError):
        raise Http404 from None
    reader = getattr(spec.attachments, "external_reader", None) if spec and spec.attachments else None
    if reader is None:
        raise Http404
    record = spec.model.objects.filter(pk=attachment.target_sysid).first()
    if record is None or not reader(record, user):
        raise Http404
    return attachment
