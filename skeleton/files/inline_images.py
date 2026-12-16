"""Images of formatted text (#1372, #1373): stored as attachments of the record, read by the image route.

A formatted text field declared in ``AttachmentPolicy.image_fields`` cites images by the fixed
path ``/o/<organization>/images/<image>/`` (``skeleton.common.links.inline_image_path``). Each
image is an :class:`~skeleton.files.models.Attachment` of the record (``purpose`` =
``inline_image``), so it inherits the record's authorization, the organization's storage
location and quota, the antivirus and the purge, and it never shows in the attachments panel.

- **Sending** needs ``update`` on the record (read first: 404, then 403), or, while the record is
  being created, ``create`` on the table and a *draft*: a signed value the form receives with the
  ``sysid`` the new record will take, bound to the organization, the table and the person
  (:func:`draft_token`). The sysid is chosen by the server, never by the client; the image of a
  draft is provisional, only its sender reads it, and it waits
  ``SKELETON_INLINE_IMAGE_DRAFT_HOURS`` for the record before ``files.orphans`` soft deletes it.
- **Checking** happens on the server only: the type is proven by the content (PNG, JPEG, WebP and
  GIF where the policy lists it; SVG never), the declared size is read from the header and
  refused above ``SKELETON_INLINE_IMAGE_MAX_PIXELS``, and the metadata is removed before the bytes
  are stored (``skeleton.files.image_metadata``).
- **Reading** (:func:`readable_image`) authorizes every request: a live ``available`` image of a
  record the reader can read, or a provisional one of the reader.
- **Citing** (:func:`bind_images`, called by the record gateway and ``FileService``): a text may
  cite only images of the same record, and saving it clears the deadline of the provisional ones.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.common.links import inline_image_path, inline_image_ref, model_image_ref, template_image_ref

from . import services
from .image_metadata import ImageRejected, strip_metadata

DRAFT_SALT = "skeleton.files.inline-image-draft"
NOT_THIS_RECORD = "Esta imagem não pertence a este registro. Envie a imagem de novo."


class ImageTooLarge(ValidationError):
    """More pixels than ``SKELETON_INLINE_IMAGE_MAX_PIXELS``: refused before anything is stored."""

    def __init__(self):
        super().__init__(
            gettext("A imagem tem dimensões grandes demais. Reduza a imagem e envie de novo."), code="too_many_pixels"
        )


class DraftExpired(ValidationError):
    def __init__(self):
        super().__init__(gettext("O formulário expirou. Atualize a página para inserir imagens."), code="draft_expired")


def image_spec(table_key: str, field: str):
    """The spec of a table whose ``field`` accepts images (``AttachmentPolicy.image_fields``); else 404."""
    spec = services.attachment_spec(table_key)
    if not isinstance(field, str) or field not in spec.attachments.image_fields:
        raise Http404
    return spec


def accepts_images(spec, field: str) -> bool:
    policy = getattr(spec, "attachments", None)
    return policy is not None and field in policy.image_fields


def draft_hours() -> int:
    return max(1, int(getattr(settings, "SKELETON_INLINE_IMAGE_DRAFT_HOURS", 24)))


def draft_token(spec, *, user) -> str:
    """A signed draft for a record being created by ``user``: the ``sysid`` it will take."""
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    if organization_id is None:
        raise Http404
    payload = {"o": str(organization_id), "t": spec.model._meta.label_lower, "u": str(user.pk), "s": str(uuid.uuid4())}
    return signing.dumps(payload, salt=DRAFT_SALT)


def draft_sysid(token: str, spec, *, user) -> uuid.UUID:
    """The ``sysid`` a draft reserved, if it was signed here for this organization, table and person."""
    from skeleton.tenancy.context import current_context

    if not isinstance(token, str) or not token or len(token) > 400:
        raise DraftExpired()
    try:
        payload = signing.loads(token, salt=DRAFT_SALT, max_age=draft_hours() * 3600)
        sysid = uuid.UUID(payload["s"])
        valid = (
            payload["o"] == str(current_context().organization_id)
            and payload["t"] == spec.model._meta.label_lower
            and payload["u"] == str(user.pk)
        )
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        raise DraftExpired() from None
    if not valid:
        raise DraftExpired()
    return sysid


def _target(spec, *, user, record_id=None, draft=None):
    """``(organization, target, provisional)`` for an image of ``user``; 404/403 like an attachment."""
    from skeleton.access.policies import authorized_queryset
    from skeleton.tenancy.context import current_context

    if record_id is not None:
        record = services.writable_target(spec, record_id, user=user)
        return record.organization_id, record.pk, False
    if draft is None:
        raise ValidationError({"record": gettext("Informe o registro da imagem.")})
    sysid = draft_sysid(draft, spec, user=user)
    try:
        exists = authorized_queryset(spec.model, user=user, action="read").filter(pk=sysid).exists()
    except PermissionDenied:
        exists = False
    if exists:  # The record was saved meanwhile: from now on its images are ordinary ones.
        record = services.writable_target(spec, sysid, user=user)
        return record.organization_id, record.pk, False
    authorized_queryset(spec.model, user=user, action="create")  # No create: PermissionDenied (403).
    return current_context().organization_id, sysid, True


def upload_image(spec, field: str, *, user, stream, filename: str, size: int | None = None, record_id=None, draft=None):
    """Check and store one image for ``field`` of a record (or of a draft); returns the attachment."""
    from .models import Attachment

    rules = services.policy(spec)
    if field not in rules.image_fields:
        raise Http404
    organization_id, target_sysid, provisional = _target(spec, user=user, record_id=record_id, draft=draft)
    limit = services.upload_limit(rules)
    if size is not None and size > limit:
        raise services.UploadTooLarge()
    if size is not None:
        services._precheck_quota(organization_id, size)
    name = services._clean_filename(filename)
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise services.UploadTooLarge()
    try:
        stripped, info = strip_metadata(data)
    except ImageRejected:
        raise services.UnsupportedFileType() from None
    if info.content_type not in rules.image_types:
        raise services.UnsupportedFileType()
    if info.pixels > int(getattr(settings, "SKELETON_INLINE_IMAGE_MAX_PIXELS", 40_000_000)):
        raise ImageTooLarge()
    digest = hashlib.sha256(stripped).hexdigest()
    # Idempotent by content: the same image sent again by the same person for the same record (a
    # retried paste, a second drop) is the image already stored, never a second copy or quota.
    same = (
        Attachment.objects.filter(
            target_table=services._table(spec),
            target_sysid=target_sysid,
            purpose=Attachment.Purpose.INLINE_IMAGE,
            sha256=digest,
            created_by=user.pk,
            state__in=(Attachment.State.AVAILABLE, Attachment.State.PENDING),
        )
        .order_by("created_at", "sysid")
        .first()
    )
    if same is not None:
        return same
    return services.store(
        spec,
        organization_id=organization_id,
        target_sysid=target_sysid,
        filename=name,
        content_type=info.content_type,
        head=b"",
        stream=io.BytesIO(stripped),
        limit=limit,
        purpose=Attachment.Purpose.INLINE_IMAGE,
        width=info.width,
        height=info.height,
        provisional_until=timezone.now() + timedelta(hours=draft_hours()) if provisional else None,
    )


@dataclass(frozen=True, slots=True)
class UploadContext:
    """What the editor needs to send images for one field: the route and the record (or the draft)."""

    url: str
    organization_id: uuid.UUID
    table_key: str
    field: str
    record_id: uuid.UUID | None = None
    draft: str | None = None
    # The image types the field accepts (``AttachmentPolicy.image_types``): the file choice's ``accept``.
    types: tuple[str, ...] = ()


def upload_context(spec, field: str, *, user, record=None, draft: str | None = None) -> UploadContext | None:
    """The upload context of ``field`` for ``user``, or ``None`` when the field takes no images.

    For an existing record it needs ``update`` (else ``None``: the editor only shows the images);
    for a new one, ``create`` on the table, and it signs a draft unless the form already has one.
    """
    from django.urls import reverse

    from skeleton.access.policies import authorized_queryset, require_record_action
    from skeleton.tenancy.context import current_context

    if not accepts_images(spec, field):
        return None
    organization_id = record.organization_id if record is not None else current_context().organization_id
    if organization_id is None:
        return None
    try:
        if record is not None:
            require_record_action(record, user=user, action="update")
        else:
            authorized_queryset(spec.model, user=user, action="create")
    except PermissionDenied:
        return None
    if record is None and not draft:
        draft = draft_token(spec, user=user)
    return UploadContext(
        url=reverse("files:image-upload", kwargs={"organization_id": organization_id}),
        organization_id=organization_id,
        table_key=spec.model._meta.label_lower,
        field=field,
        record_id=record.pk if record is not None else None,
        draft=None if record is not None else draft,
        types=tuple(spec.attachments.image_types),
    )


def new_record_sysid(spec, draft: str | None, *, user) -> uuid.UUID | None:
    """The ``sysid`` a new record takes from its form's draft (``None`` without images or draft)."""
    policy = getattr(spec, "attachments", None)
    if not draft or policy is None or not policy.image_fields:
        return None
    return draft_sysid(draft, spec, user=user)


def image_url(image) -> str:
    """The address the Markdown cites: always the canonical ``/o/<organization>/images/<image>/``."""
    return inline_image_path(image.organization_id, image.pk)


def readable_image(image_id, *, user):
    """The image if ``user`` may see it now; 404 otherwise (missing, pending, foreign, revoked or deleted)."""
    from .models import Attachment

    image = (
        Attachment.objects.select_related("target_table")
        .filter(pk=image_id, purpose=Attachment.Purpose.INLINE_IMAGE, state=Attachment.State.AVAILABLE)
        .first()
    )
    if image is None:
        raise Http404
    if image.provisional_until is not None:
        if image.created_by != user.pk or image.provisional_until <= timezone.now():
            raise Http404
        return image
    if not image.target_table.model_label:
        raise Http404
    services.readable_target(services.attachment_spec(image.target_table.model_label), image.target_sysid, user=user)
    return image


class ImageUnavailable(Exception):
    """A cited image is not a live image of the record, or its bytes differ from what was stored."""


def record_images(record, sources, *, table_id) -> list:
    """The images ``sources`` cite, each a live, ``available`` image of ``record`` (#1391); else ``ImageUnavailable``.

    For a printed document: the caller has just authorized the reader of ``record`` (in its own
    tenant context, never a system one). A source of another organization, of another record, a
    provisional, deleted or pending image, or an address that is not the image route all fail the
    same way. The images come back in the order of ``sources``.
    """
    from .models import Attachment

    wanted = []
    for src in sources:
        ref = inline_image_ref(src)
        if ref is None or ref[0] != record.organization_id:
            raise ImageUnavailable()
        wanted.append(ref[1])
    if not wanted:
        return []
    found = {
        row.pk: row
        for row in Attachment.objects.filter(
            pk__in=wanted,
            purpose=Attachment.Purpose.INLINE_IMAGE,
            state=Attachment.State.AVAILABLE,
            provisional_until__isnull=True,
            organization_id=record.organization_id,
            target_table_id=table_id,
            target_sysid=record.pk,
        )
    }
    if any(image_id not in found for image_id in wanted):
        raise ImageUnavailable()
    return [found[image_id] for image_id in wanted]


def image_content(image) -> bytes:
    """The stored bytes of ``image``, checked against its size and SHA-256; else ``ImageUnavailable``."""
    from . import storage

    try:
        with storage.open_object(image.storage_key) as stream:
            data = stream.read(image.size + 1)
    except (OSError, storage.StorageError):
        raise ImageUnavailable() from None
    if len(data) != image.size or hashlib.sha256(data).hexdigest() != image.sha256:
        raise ImageUnavailable()
    return data


# --------------------------------------------------------------------------- citations (#1373)


def cited_images(text: str) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """``(organization, image)`` of each image source of ``text`` that has the shape of the image route."""
    from skeleton.common.markdown import MarkdownError, image_sources

    try:
        sources = image_sources(text, features=("image",))
    except MarkdownError:
        return []
    return [ref for ref in (inline_image_ref(src) for src in sources) if ref is not None]


def bind_images(spec, record, texts: dict[str, Any], *, user) -> None:
    """Check the images cited by ``texts`` (field → Markdown) and make the provisional ones the record's.

    Every cited image must be an inline image of this record (or a provisional one of its draft,
    sent by ``user``) in the same organization; anything else is refused on that field, before the
    record is written. Images no longer cited stay attached, so an older text still shows them.
    Call it before saving, in the record's transaction: the deadline is cleared right away and the
    rollback of a refused save undoes it.
    """
    from skeleton.common.markdown import MarkdownError, image_sources

    from .models import Attachment

    errors: dict[str, list[str]] = {}
    wanted: dict[uuid.UUID, str] = {}
    for field, text in texts.items():
        if not isinstance(text, str) or not text:
            continue
        try:
            # An image of a document template (#1392) or of an app's model (#1393) is never a record's.
            sources = image_sources(text, features=("image",))
            if any(template_image_ref(src) or model_image_ref(src) for src in sources):
                errors.setdefault(field, [gettext(NOT_THIS_RECORD)])
        except MarkdownError:
            pass
        for organization_id, image_id in cited_images(text):
            if organization_id != record.organization_id:
                errors.setdefault(field, [gettext(NOT_THIS_RECORD)])
                continue
            wanted.setdefault(image_id, field)
    if wanted:
        table = services._table(spec)
        found = {
            row.pk: row
            for row in Attachment.objects.select_for_update().filter(
                pk__in=list(wanted), purpose=Attachment.Purpose.INLINE_IMAGE
            )
        }
        for image_id, field in wanted.items():
            row = found.get(image_id)
            if (
                row is None
                or row.organization_id != record.organization_id
                or row.target_table_id != table.pk
                or row.target_sysid != record.pk
                or (row.provisional_until is not None and row.created_by != user.pk)
            ):
                errors.setdefault(field, [gettext(NOT_THIS_RECORD)])
        if not errors:
            for row in found.values():
                if row.provisional_until is not None:
                    row.provisional_until = None
                    row.save(update_fields={"provisional_until"})
    if errors:
        raise ValidationError(errors)


def expire_provisional(*, now=None) -> int:
    """``files.orphans`` (system context of one organization): remove the expired provisional images.

    The image of a draft whose record was never saved is soft deleted and its quota released; its
    bytes leave with ``files.purge``, the only physical removal of attachment content.
    """
    from django.db import transaction

    from .models import Attachment
    from .quota import release

    now = now or timezone.now()
    removed = 0
    candidates = Attachment.objects.filter(
        purpose=Attachment.Purpose.INLINE_IMAGE, provisional_until__isnull=False, provisional_until__lte=now
    ).values_list("pk", flat=True)
    for image_id in list(candidates):
        with transaction.atomic():
            row = Attachment.objects.select_for_update().filter(pk=image_id).first()
            if row is None or row.provisional_until is None or row.provisional_until > now:
                continue  # Bound or removed meanwhile.
            row.delete()
            release(row.organization_id, row.size)
            removed += 1
    return removed
