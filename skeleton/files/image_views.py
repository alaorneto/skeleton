"""Routes of the images of formatted text (#1372): send one (``POST``, JSON) and show one (``GET``)."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST, require_safe

from skeleton.common.exceptions import RecordSealed
from skeleton.web.views import tenant_page

from . import inline_images, services

FORM_FIELDS = {"csrfmiddlewaretoken", "table", "field", "record", "draft"}


def _error(message: str, *, status: int, code: str) -> JsonResponse:
    return JsonResponse({"error": {"code": code, "message": message}}, status=status)


def _too_large() -> JsonResponse:
    from django.template.defaultfilters import filesizeformat

    message = gettext("A imagem excede o limite de %(size)s.") % {
        "size": filesizeformat(settings.SKELETON_UPLOAD_MAX_BYTES)
    }
    return _error(message, status=413, code="too_large")


def _record_id(value: str | None):
    import uuid

    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ValidationError({"record": gettext("Registro inválido.")}) from None


@tenant_page()
@require_POST
@transaction.atomic
def image_upload(request, organization_id):
    """Store one image for a formatted text field and answer ``{url, width, height, state}``.

    The table and the field must accept images (else 404); the record must be writable by the
    sender (404, then 403), or the draft must be the sender's while the record is being created.
    """
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length > settings.SKELETON_UPLOAD_MAX_BYTES + 64 * 1024:
        return _too_large()
    if getattr(request, "skeleton_upload_exceeded", False):  # Stopped by BoundedUploadHandler (#242).
        return _too_large()
    uploaded = request.FILES.get("file")
    if uploaded is None or set(request.FILES) != {"file"} or set(request.POST) - FORM_FIELDS:
        return _error(gettext("Selecione uma imagem."), status=400, code="invalid")
    try:
        spec = inline_images.image_spec(request.POST.get("table", ""), request.POST.get("field", ""))
        image = inline_images.upload_image(
            spec,
            request.POST["field"],
            user=request.user,
            stream=uploaded,
            filename=uploaded.name,
            size=uploaded.size,
            record_id=_record_id(request.POST.get("record")),
            draft=request.POST.get("draft") or None,
        )
    except Http404:
        return _error(gettext("Não encontrado."), status=404, code="not_found")
    except PermissionDenied:
        return _error(gettext("Você não pode inserir imagens neste registro."), status=403, code="forbidden")
    except services.UploadTooLarge:
        return _too_large()
    except services.QuotaExceeded as error:
        from .quota import quota_message

        return _error(quota_message(error), status=409, code="quota_exceeded")
    except RecordSealed:
        return _error(gettext("O registro está selado: as imagens não podem mais mudar."), status=409, code="sealed")
    except services.StorageChanged as error:
        return _error(" ".join(error.messages), status=409, code="storage_changed")
    except ValidationError as error:
        code = getattr(error, "code", None) or "invalid"
        return _error(" ".join(error.messages), status=400, code=code)
    return JsonResponse(
        {
            "url": inline_images.image_url(image),
            "width": image.width,
            "height": image.height,
            "state": image.state,
        },
        status=201,
    )


@tenant_page()
@require_safe
def image_view(request, organization_id, image_id):
    """Authorize the reader on every request (also for the ``304``); the bytes stream after the context."""
    from .responses import DetachedInlineImage

    image = inline_images.readable_image(image_id, user=request.user)
    etag = f'"{image.sha256}"'
    tags = {tag.strip() for tag in request.headers.get("If-None-Match", "").split(",")}
    return DetachedInlineImage(
        storage_key=image.storage_key,
        content_type=image.content_type,
        sha256=image.sha256,
        not_modified=etag in tags or f"W/{etag}" in tags,
    )
