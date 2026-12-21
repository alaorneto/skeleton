"""Objects of documents in the private storage (#1185, #1186).

Every object lives under ``org/<organization>/documents/<uuid>``: two UUIDs, nothing typed by a
person. The images of a template are never overwritten: a new image is a new object and the
template points at it. The previous one stays while something may still use it (a document
waiting for its rendering keeps the keys of its snapshot) and ``files.orphans`` removes it once
nothing refers to it.
"""

from __future__ import annotations

import uuid
from typing import IO, Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from .rendering import ASSET_TYPES, Asset

IMAGE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_FIELDS = {"logo": ("logo_key", "logo_type"), "letterhead": ("letterhead_key", "letterhead_type")}


def object_key(organization_id: Any) -> str:
    return f"org/{uuid.UUID(str(organization_id))}/documents/{uuid.uuid4()}"


def checked_image(upload: Any, *, field: str) -> str:
    """The MIME type proven by the content: PNG or JPEG of at most 2 MB, never SVG."""
    from skeleton.files.sniffing import HEAD_BYTES, detect

    size = getattr(upload, "size", None)
    if size is None or size <= 0 or size > IMAGE_MAX_BYTES:
        raise ValidationError({field: gettext("A imagem pode ter até 2 MB.")}, code="too_large")
    head = upload.read(HEAD_BYTES)
    upload.seek(0)
    kind = detect(head, getattr(upload, "name", "") or "")
    if kind not in ASSET_TYPES:
        raise ValidationError({field: gettext("Use uma imagem PNG ou JPEG.")}, code="invalid_type")
    return kind


def store_image(organization_id: Any, upload: IO[bytes], *, field: str) -> str:
    """Write ``upload`` as a new object and return its key; the caller has checked it."""
    from skeleton.files.storage import StorageError, put_stream

    key = object_key(organization_id)
    try:
        put_stream(key, upload, max_bytes=IMAGE_MAX_BYTES)
    except StorageError:
        raise ValidationError({field: gettext("Não foi possível guardar a imagem.")}) from None
    return key


def read_asset(key: str, content_type: str) -> Asset | None:
    """The bytes of an image as an ``Asset`` for the renderer, or None when it is gone."""
    from skeleton.files.storage import StorageError, open_object

    if not key or content_type not in ASSET_TYPES:
        return None
    try:
        with open_object(key) as stream:
            content = stream.read(IMAGE_MAX_BYTES + 1)
    except (StorageError, FileNotFoundError, OSError):
        return None
    if len(content) > IMAGE_MAX_BYTES:
        return None
    return Asset(content, content_type)


def read_checked(key: str, size: int, sha256: str) -> bytes:
    """The object at ``key`` when it has exactly ``size`` bytes and that SHA-256 (#1392); else ``ImageUnavailable``."""
    import hashlib

    from skeleton.files.inline_images import ImageUnavailable
    from skeleton.files.storage import StorageError, open_object

    if not key or size <= 0:
        raise ImageUnavailable()
    try:
        with open_object(key) as stream:
            content = stream.read(size + 1)
    except (StorageError, FileNotFoundError, OSError):
        raise ImageUnavailable() from None
    if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
        raise ImageUnavailable()
    return content


def assets_of(snapshot: dict[str, Any]) -> dict[str, Asset]:
    """The logo and the letterhead named by a template snapshot, those that still exist."""
    if snapshot.get("app_template"):
        # A model of an app (#1189): its images live in the app's package, not in the storage.
        from .app_templates import app_assets

        return app_assets(snapshot["app_template"])
    assets = {}
    for name, (key_field, type_field) in IMAGE_FIELDS.items():
        asset = read_asset(snapshot.get(key_field) or "", snapshot.get(type_field) or "")
        if asset is not None:
            assets[name] = asset
    return assets


def stored_keys():
    """Durable document references, including images of soft-deleted templates."""
    from skeleton.common.keyset import iter_values

    from .models import Document, DocumentPreview, DocumentTemplate, DocumentTemplateImage

    for images in iter_values(DocumentTemplate.objects.with_deleted(), "logo_key", "letterhead_key"):
        yield from filter(bool, images)
    for rows, field in (
        (DocumentTemplateImage.objects.with_deleted(), "storage_key"),
        (DocumentPreview.objects.all(), "file_key"),
        (Document.objects.with_deleted(), "storage_key"),
    ):
        for (key,) in iter_values(rows, field):
            if key:
                yield key


def pending_image_keys():
    """Scan waiting snapshots once per cleanup, independently of the number of object pages."""
    from skeleton.common.keyset import iter_values

    from .models import Document

    waiting = Document.objects.filter(state__in=(Document.State.PENDING, Document.State.RENDERING))
    for (snapshot,) in iter_values(waiting, "template_snapshot", size=32):
        for key_field, _ in IMAGE_FIELDS.values():
            if key := (snapshot or {}).get(key_field):
                yield key
        for entry in (snapshot or {}).get("images") or ():
            if isinstance(entry, dict) and entry.get("key"):
                yield str(entry["key"])


def referenced_keys() -> set[str]:
    return set(stored_keys()).union(pending_image_keys())
