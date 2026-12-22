"""Templates of documents of the organization (#1185): the only writer of ``DocumentTemplate``.

Every write needs ``documents.manage`` (the administrator holds it), locks the organization,
compares the revision (CAS: a stale revision is ``ConcurrentUpdate``, never a silent overwrite)
and respects the platform's lock ``documents.templates`` (managed settings). The texts are
validated by the closed grammar of ``fields`` and the page by ``PageSpec``: a template never
carries CSS, HTML or a file path, only enumerated values, Markdown and the keys of its images.

Members read the active templates when they issue a document (#1186); the administration lists
every live one.

The texts may cite images of the template itself (#1392), sent by :func:`upload_text_image`
(``documents.manage``, the lock and the template's revision compared, never changed, so the open
form still saves) and cited at ``/o/<organization>/documents/images/<image>/``. Saving a text
refuses an image of a record or of another template.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from collections.abc import Iterable, Mapping
from typing import IO, Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.access.capabilities import DOCUMENTS_MANAGE
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.markdown import MAX_SOURCE_LENGTH

from .fields import BODY_FIXED, PAGE, validate_text
from .models import PAGE_FIELDS, DocumentTemplate, DocumentTemplateImage
from .rendering import BODY_FEATURES, PageSpec
from .storage import IMAGE_FIELDS, IMAGE_MAX_BYTES, checked_image, object_key, store_image

LOCK_KEY = "documents.templates"
CODE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
NAME_MAX = 120
DESCRIPTION_MAX = 500
MARGIN_TEXT_MAX = 2_000
TEXT_FIELDS = ("header_markdown", "footer_markdown", "body_markdown")
WRITE_FIELDS = ("code", "name", "description", *PAGE_FIELDS, *TEXT_FIELDS)
# The images of the texts (#1392): proven by the content, metadata removed, at most 2 MB each.
TEXT_IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")
NOT_THIS_TEMPLATE = "Esta imagem não é deste template. Insira a imagem de novo."
_INT_FIELDS = frozenset(name for name in PAGE_FIELDS if name.endswith("_mm") or name in ("font_size_pt", "line_height"))


def body_placeholders() -> frozenset[str]:
    """The placeholders a default body may use: the fixed ones and those any table offers (#1186)."""
    from skeleton.system.registry import all_specs

    names = set(BODY_FIXED)
    for spec in all_specs():
        policy = getattr(spec, "documents", None)
        if policy is not None:
            names.update(policy.fields)
    return frozenset(names)


def _clean(data: Mapping[str, Any], *, current: DocumentTemplate | None = None) -> dict[str, Any]:
    """The writable fields of ``data`` validated; unknown keys are refused, never ignored."""
    unknown = sorted(set(data) - set(WRITE_FIELDS))
    if unknown:
        raise ValidationError({name: gettext("Campo desconhecido.") for name in unknown})
    values = {name: getattr(current, name) for name in WRITE_FIELDS} if current is not None else {}
    if current is None:
        values.update({name: getattr(DocumentTemplate, name).field.get_default() for name in WRITE_FIELDS})
    values.update(data)
    errors: dict[str, list[str]] = {}

    def fail(name: str, message: str) -> None:
        errors.setdefault(name, []).append(message)

    code = values["code"]
    if not isinstance(code, str) or not CODE.fullmatch(code):
        fail("code", gettext("Use de 1 a 60 letras minúsculas, números, - ou _."))
    for name, limit in (("name", NAME_MAX), ("description", DESCRIPTION_MAX)):
        text = values[name]
        if not isinstance(text, str):
            fail(name, gettext("Informe um texto."))
            continue
        values[name] = text = " ".join(text.split())
        if len(text) > limit:
            fail(name, gettext("Use até %(limit)s caracteres.") % {"limit": limit})
    if not values["name"] and "name" not in errors:
        fail("name", gettext("Informe o nome."))
    for name in _INT_FIELDS:
        if type(values[name]) is not int:
            try:
                values[name] = int(str(values[name]).strip())
            except ValueError:
                fail(name, gettext("Use um número inteiro."))
    if not any(name in errors for name in PAGE_FIELDS):
        for name in PageSpec(**{field: values[field] for field in PAGE_FIELDS}).problems():
            fail(name, gettext("Valor fora do permitido."))
    allowed = {"header_markdown": (*BODY_FIXED, *PAGE), "footer_markdown": (*BODY_FIXED, *PAGE)}
    for name in TEXT_FIELDS:
        limit = MAX_SOURCE_LENGTH if name == "body_markdown" else MARGIN_TEXT_MAX
        try:
            values[name] = validate_text(values[name], allowed=allowed.get(name) or body_placeholders())
        except ValidationError as error:
            fail(name, error.messages[0])
            continue
        if len(values[name]) > limit:
            fail(name, gettext("Use até %(limit)s caracteres.") % {"limit": limit})
    if errors:
        raise ValidationError(errors)
    return values


def _check_text_images(values: Mapping[str, Any], *, template: DocumentTemplate | None) -> None:
    """Each image a text cites must be of ``template`` (#1392): never of a record nor of another one."""
    from skeleton.common.links import inline_image_ref, model_image_ref, template_image_ref
    from skeleton.common.markdown import MarkdownError, image_sources
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    own = set(template.text_images.values_list("pk", flat=True)) if template is not None else set()
    errors: dict[str, str] = {}
    for name in TEXT_FIELDS:
        try:
            sources = image_sources(values.get(name) or "", features=BODY_FEATURES)
        except MarkdownError:
            continue
        for src in sources:
            ref = template_image_ref(src)
            foreign = ref is not None and (ref[0] != organization_id or ref[1] not in own)
            if inline_image_ref(src) is not None or model_image_ref(src) is not None or foreign:
                errors[name] = gettext(NOT_THIS_TEMPLATE)
    if errors:
        raise ValidationError(errors, code="image_unavailable")


def _require_unlocked() -> None:
    from skeleton.tenancy.setting_locks import require_keys_unlocked

    require_keys_unlocked(LOCK_KEY, field="__all__")


def _check_revision(expected_revision: Any) -> None:
    if type(expected_revision) is not int:
        raise ConcurrentUpdate("A revision is required.")


def _locked(template_id: Any, expected_revision: int) -> DocumentTemplate:
    template = DocumentTemplate.objects.select_for_update().filter(pk=template_id).first()
    if template is None:
        raise DocumentTemplate.DoesNotExist
    if template.revision != expected_revision:
        raise ConcurrentUpdate("Document template changed.")
    return template


def _save(template: DocumentTemplate, **kwargs: Any) -> DocumentTemplate:
    fields = kwargs.get("update_fields")
    if fields is None or "code" in fields:
        taken = DocumentTemplate.objects.filter(code=template.code).exclude(pk=template.pk).exists()
        if taken:
            raise ValidationError({"code": gettext("Já existe um modelo com este código.")}, code="unique")
    try:
        with transaction.atomic():
            template.save(**kwargs)
    except IntegrityError as error:
        if "sk_documents_template_code" in str(error):
            raise ValidationError({"code": gettext("Já existe um modelo com este código.")}) from None
        if "sk_documents_template_default" in str(error):
            raise ConcurrentUpdate("Another default template was set concurrently.") from None
        raise
    return template


def _write(actor: Any) -> Any:
    from skeleton.access.services import organization_lock

    return organization_lock(actor, capability=DOCUMENTS_MANAGE)


def create_template(*, actor: Any, data: Mapping[str, Any], based_on: str = "") -> DocumentTemplate:
    values = _clean(data)
    with _write(actor) as organization:
        _require_unlocked()
        _check_text_images(values, template=None)
        template = DocumentTemplate(organization=organization, **values, based_on=based_on)
        return _save(template)


def update_template(
    *, actor: Any, template_id: Any, data: Mapping[str, Any], expected_revision: int
) -> DocumentTemplate:
    _check_revision(expected_revision)
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        values = _clean(data, current=template)
        _check_text_images(values, template=template)
        changed = {name for name, value in values.items() if getattr(template, name) != value}
        if not changed:
            return template
        for name in changed:
            setattr(template, name, values[name])
        return _save(template, update_fields=changed)


def duplicate_template(*, actor: Any, template_id: Any, code: str, name: str) -> DocumentTemplate:
    """A copy of a template with its own code and name; it shares the images and is never the default.

    The images of its texts (#1392) come along: each one gets a row of the copy, over the same
    stored object, and the texts cite the copy's rows.
    """
    from skeleton.common.links import template_image_path

    with _write(actor) as organization:
        _require_unlocked()
        source = DocumentTemplate.objects.filter(pk=template_id).first()
        if source is None:
            raise DocumentTemplate.DoesNotExist
        data = {field: getattr(source, field) for field in WRITE_FIELDS}
        data.update(code=code, name=name)
        rows = list(source.text_images.order_by("created_at", "sysid"))
        moved = {row.pk: uuid.uuid4() for row in rows}
        for field in TEXT_FIELDS:
            for old, new in moved.items():
                data[field] = data[field].replace(
                    template_image_path(organization.pk, old), template_image_path(organization.pk, new)
                )
        values = _clean(data)
        copy = DocumentTemplate(organization=organization, **values, based_on=source.based_on)
        for key_field, type_field in IMAGE_FIELDS.values():
            setattr(copy, key_field, getattr(source, key_field))
            setattr(copy, type_field, getattr(source, type_field))
        copy = _save(copy)
        for row in rows:
            _copy_image(row, copy, sysid=moved[row.pk])
        _check_text_images(values, template=copy)
        return copy


def _copy_image(row: DocumentTemplateImage, template: DocumentTemplate, *, sysid: Any) -> DocumentTemplateImage:
    """A row of ``template`` over the object of ``row``: the bytes are shared, never copied."""
    image = DocumentTemplateImage(
        sysid=sysid,
        organization_id=template.organization_id,
        template=template,
        **{name: getattr(row, name) for name in ("storage_key", "content_type", "size", "sha256", "width", "height")},
    )
    image.save()
    return image


def upload_text_image(
    *, actor: Any, template_id: Any, stream: IO[bytes], expected_revision: Any
) -> DocumentTemplateImage:
    """Store an image for the texts of a template and return its row (#1392).

    Needs ``documents.manage`` and the lock open; the template's revision is compared (CAS) but not
    changed, so the form the image came from still saves. The type is proven by the content (PNG,
    JPEG or WebP), the metadata is removed and the bytes count in the organization's quota. The
    same image sent again for the same template is the row already stored.
    """
    from django.conf import settings

    from skeleton.files.image_metadata import ImageRejected, strip_metadata

    _check_revision(expected_revision)
    data = stream.read(IMAGE_MAX_BYTES + 1)
    if len(data) > IMAGE_MAX_BYTES:
        raise ValidationError(gettext("A imagem pode ter até 2 MB."), code="too_large")
    try:
        stripped, info = strip_metadata(data)
    except ImageRejected:
        info = None
    if info is None or info.content_type not in TEXT_IMAGE_TYPES:
        raise ValidationError(gettext("Use uma imagem PNG, JPEG ou WebP."), code="invalid_type")
    if info.pixels > int(getattr(settings, "SKELETON_INLINE_IMAGE_MAX_PIXELS", 40_000_000)):
        raise ValidationError(
            gettext("A imagem tem dimensões grandes demais. Reduza a imagem e envie de novo."),
            code="too_many_pixels",
        )
    digest = hashlib.sha256(stripped).hexdigest()
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        same = template.text_images.filter(sha256=digest).order_by("created_at", "sysid").first()
        if same is not None:
            return same
        return _store_text_image(template, stripped, info)


def _store_text_image(template: DocumentTemplate, content: bytes, info: Any, *, sysid: Any = None) -> Any:
    """Write ``content`` (already proven and without metadata) as an image of ``template``'s texts.

    The bytes count in the organization's quota; the object is removed when the row is not saved.
    """
    from skeleton.files.quota import QuotaExceeded, reserve
    from skeleton.files.storage import StorageError, delete, put_stream

    key = object_key(template.organization_id)
    try:
        put_stream(key, io.BytesIO(content), max_bytes=len(content))
    except StorageError:
        raise ValidationError(gettext("Não foi possível guardar a imagem."), code="storage") from None
    try:
        with transaction.atomic():
            reserve(template.organization_id, len(content))
            image = DocumentTemplateImage(
                sysid=sysid or uuid.uuid4(),
                organization_id=template.organization_id,
                template=template,
                storage_key=key,
                content_type=info.content_type,
                size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                width=info.width,
                height=info.height,
            )
            image.save()
    except QuotaExceeded:
        delete(key)
        raise ValidationError(
            gettext("O espaço de armazenamento da organização acabou."), code="quota_exceeded"
        ) from None
    except BaseException:
        delete(key)
        raise
    return image


def readable_text_image(image_id: Any, *, user: Any) -> DocumentTemplateImage:
    """An image of a template text the person may see now; ``DoesNotExist`` otherwise (#1392).

    Members read the images of live templates, which they issue with; ``documents.manage`` also
    reads those of a deleted template. Another organization's image is not visible here (RLS).
    """
    from skeleton.access.capabilities import has_capability

    image = DocumentTemplateImage.objects.select_related("template").filter(pk=image_id).first()
    if image is None:
        raise DocumentTemplateImage.DoesNotExist
    if image.template.deleted_at is not None and not has_capability(user, DOCUMENTS_MANAGE):
        raise DocumentTemplateImage.DoesNotExist
    return image


def _free_code(base: str) -> str:
    """``base``, or ``base-2``, ``base-3``... the first code no live template of the organization uses."""
    taken = set(DocumentTemplate.objects.filter(code__startswith=base).values_list("code", flat=True))
    if base not in taken:
        return base
    for number in range(2, 100):
        code = f"{base}-{number}"
        if code not in taken:
            return code
    raise ValidationError({"code": gettext("Escolha outro código para a cópia.")}, code="unique")


def code_for(name: str) -> str:
    """A free code made from the name of a template (#1489): people name it, the system keeps the code.

    Read outside the write's lock, so two people creating the same name at once still meet the
    unique constraint, and the second one is asked to try again.
    """
    from django.utils.text import slugify

    return _free_code(slugify(name)[:56].strip("-_") or "modelo")


def copy_app_template(*, actor: Any, model_id: str) -> DocumentTemplate:
    """A template of the organization made from a model of an app (#1189), "Usar como base".

    The copy takes the model's page, texts and images (written to the organization's storage) and
    keeps its id in ``based_on``: from then on an issue that names the model uses the copy. The
    images of the texts (#1393) become images of the copy, and the texts cite them at the copy's
    route. The model must be valid and its app effective in the organization; otherwise
    ``DoesNotExist``.
    """
    from skeleton.common.links import template_image_path
    from skeleton.files.image_metadata import ImageRejected, strip_metadata
    from skeleton.files.storage import delete

    from .app_templates import available_app_template, image_bytes, localize, text_image_bytes

    with _write(actor) as organization:
        _require_unlocked()
        model = available_app_template(model_id) if isinstance(model_id, str) else None
        if model is None:
            raise DocumentTemplate.DoesNotExist
        texts: dict[str, tuple[bytes, Any]] = {}
        for name, *_rest in model.text_images:
            packed = text_image_bytes(model, name)
            if packed is None:
                raise DocumentTemplate.DoesNotExist  # The package changed since it was loaded.
            try:
                _stripped, info = strip_metadata(packed[0])
            except ImageRejected:
                raise DocumentTemplate.DoesNotExist from None
            texts[name] = (packed[0], info)
        ids = {name: uuid.uuid4() for name in texts}
        paths = {name: template_image_path(organization.pk, sysid) for name, sysid in ids.items()}
        data = {
            "code": _free_code(model.slug),
            "name": model.name,
            "description": model.description,
            **{name: model.page[name] for name in PAGE_FIELDS},
            "header_markdown": localize(model.header_markdown, model, None, paths),
            "footer_markdown": localize(model.footer_markdown, model, None, paths),
            "body_markdown": localize(model.body_markdown, model, None, paths),
        }
        template = DocumentTemplate(organization=organization, **_clean(data), based_on=model.id)
        written: list[str] = []
        try:
            for image, (key_field, type_field) in IMAGE_FIELDS.items():
                found = image_bytes(model, image)
                if found is None:
                    continue
                key = store_image(organization.pk, io.BytesIO(found[0]), field=image)
                written.append(key)
                setattr(template, key_field, key)
                setattr(template, type_field, found[1])
            template = _save(template)
            for name, (content, info) in texts.items():
                written.append(_store_text_image(template, content, info, sysid=ids[name]).storage_key)
            return template
        except BaseException:
            for key in written:
                delete(key)
            raise


def set_active(*, actor: Any, template_id: Any, active: bool, expected_revision: int) -> DocumentTemplate:
    """Deactivate (it stops being offered and stops being the default) or reactivate a template."""
    _check_revision(expected_revision)
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        state = DocumentTemplate.State.ACTIVE if active else DocumentTemplate.State.INACTIVE
        if template.state == state:
            return template
        template.state = state
        fields = {"state"}
        if not active and template.is_default:
            template.is_default = False
            fields.add("is_default")
        return _save(template, update_fields=fields)


def set_default(*, actor: Any, template_id: Any, expected_revision: int) -> DocumentTemplate:
    """Make an active template the organization's default; the previous default stops being it."""
    _check_revision(expected_revision)
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        if template.state != DocumentTemplate.State.ACTIVE:
            raise ValidationError({"__all__": gettext("Só um modelo ativo pode ser o padrão.")})
        if template.is_default:
            return template
        for previous in DocumentTemplate.objects.select_for_update().filter(is_default=True).exclude(pk=template.pk):
            previous.is_default = False
            _save(previous, update_fields={"is_default"})
        template.is_default = True
        return _save(template, update_fields={"is_default"})


def replace_image(
    *, actor: Any, template_id: Any, image: str, upload: IO[bytes], expected_revision: int
) -> DocumentTemplate:
    """Store a new logo or letterhead and point the template at it (CAS).

    The bytes are written before the row. If the row fails here the object is deleted at once; a
    rollback of the caller's transaction later leaves an orphan that ``files.orphans`` removes.
    """
    from skeleton.files.storage import delete

    if image not in IMAGE_FIELDS:
        raise ValidationError({"image": gettext("Imagem desconhecida.")})
    _check_revision(expected_revision)
    content_type = checked_image(upload, field=image)
    key_field, type_field = IMAGE_FIELDS[image]
    with _write(actor) as organization:
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        key = store_image(organization.pk, upload, field=image)
        try:
            setattr(template, key_field, key)
            setattr(template, type_field, content_type)
            _save(template, update_fields={key_field, type_field})
        except BaseException:
            delete(key)
            raise
        return template


def remove_image(*, actor: Any, template_id: Any, image: str, expected_revision: int) -> DocumentTemplate:
    if image not in IMAGE_FIELDS:
        raise ValidationError({"image": gettext("Imagem desconhecida.")})
    _check_revision(expected_revision)
    key_field, type_field = IMAGE_FIELDS[image]
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        if not getattr(template, key_field):
            return template
        setattr(template, key_field, "")
        setattr(template, type_field, "")
        return _save(template, update_fields={key_field, type_field})


def delete_template(*, actor: Any, template_id: Any, expected_revision: int) -> None:
    """Soft delete: issued documents keep their snapshot; restore keeps the same UUID."""
    _check_revision(expected_revision)
    with _write(actor):
        _require_unlocked()
        template = _locked(template_id, expected_revision)
        if template.is_default:
            template.is_default = False
            _save(template, update_fields={"is_default"})
        template.delete()


def restore_template(*, actor: Any, template_id: Any, expected_revision: int) -> DocumentTemplate:
    _check_revision(expected_revision)
    with _write(actor):
        _require_unlocked()
        template = DocumentTemplate.objects.with_deleted().select_for_update().filter(pk=template_id).first()
        if template is None or template.deleted_at is None:
            raise DocumentTemplate.DoesNotExist
        if template.revision != expected_revision:
            raise ConcurrentUpdate("Document template changed.")
        try:
            with transaction.atomic():
                template.restore()
        except IntegrityError:
            raise ValidationError({"code": gettext("Já existe um modelo com este código.")}) from None
        return template


def manageable_templates(*, actor: Any) -> list[DocumentTemplate]:
    """Every live template of the organization, for its administration."""
    from skeleton.access.capabilities import require_capability

    require_capability(actor, DOCUMENTS_MANAGE)
    return list(DocumentTemplate.objects.order_by("-is_default", "state", "name", "code"))


def managed_template(*, actor: Any, template_id: Any) -> DocumentTemplate:
    from skeleton.access.capabilities import require_capability

    require_capability(actor, DOCUMENTS_MANAGE)
    template = DocumentTemplate.objects.filter(pk=template_id).first()
    if template is None:
        raise DocumentTemplate.DoesNotExist
    return template


def active_templates(codes: Iterable[str] | None = None) -> list[DocumentTemplate]:
    """The active templates of the context organization, default first; ``codes`` narrows them."""
    queryset = DocumentTemplate.objects.filter(state=DocumentTemplate.State.ACTIVE)
    if codes is not None:
        queryset = queryset.filter(code__in=list(codes))
    return list(queryset.order_by("-is_default", "name", "code"))


def locked() -> bool:
    """Whether the platform locked the templates of this organization (the screens turn read-only)."""
    from skeleton.tenancy.setting_locks import locked_values

    return LOCK_KEY in locked_values()


__all__ = [
    "LOCK_KEY",
    "active_templates",
    "body_placeholders",
    "create_template",
    "delete_template",
    "duplicate_template",
    "locked",
    "managed_template",
    "manageable_templates",
    "remove_image",
    "replace_image",
    "restore_template",
    "set_active",
    "set_default",
    "update_template",
]
