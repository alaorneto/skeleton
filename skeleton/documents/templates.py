"""Templates of documents of the organization (#1185): the only writer of ``DocumentTemplate``.

Every write needs ``documents.manage`` (the administrator holds it), locks the organization,
compares the revision (CAS: a stale revision is ``ConcurrentUpdate``, never a silent overwrite)
and respects the platform's lock ``documents.templates`` (managed settings). The texts are
validated by the closed grammar of ``fields`` and the page by ``PageSpec``: a template never
carries CSS, HTML or a file path, only enumerated values, Markdown and the keys of its images.

Members read the active templates when they issue a document (#1186); the administration lists
every live one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import IO, Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.access.capabilities import DOCUMENTS_MANAGE
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.markdown import MAX_SOURCE_LENGTH

from .fields import BODY_FIXED, PAGE, validate_text
from .models import PAGE_FIELDS, DocumentTemplate
from .rendering import PageSpec
from .storage import IMAGE_FIELDS, checked_image, store_image

LOCK_KEY = "documents.templates"
CODE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
NAME_MAX = 120
DESCRIPTION_MAX = 500
MARGIN_TEXT_MAX = 2_000
TEXT_FIELDS = ("header_markdown", "footer_markdown", "body_markdown")
WRITE_FIELDS = ("code", "name", "description", *PAGE_FIELDS, *TEXT_FIELDS)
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
            raise ValidationError({"code": gettext("Já existe um template com este código.")}, code="unique")
    try:
        with transaction.atomic():
            template.save(**kwargs)
    except IntegrityError as error:
        if "sk_documents_template_code" in str(error):
            raise ValidationError({"code": gettext("Já existe um template com este código.")}) from None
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
        changed = {name for name, value in values.items() if getattr(template, name) != value}
        if not changed:
            return template
        for name in changed:
            setattr(template, name, values[name])
        return _save(template, update_fields=changed)


def duplicate_template(*, actor: Any, template_id: Any, code: str, name: str) -> DocumentTemplate:
    """A copy of a template with its own code and name; it shares the images and is never the default."""
    with _write(actor) as organization:
        _require_unlocked()
        source = DocumentTemplate.objects.filter(pk=template_id).first()
        if source is None:
            raise DocumentTemplate.DoesNotExist
        data = {field: getattr(source, field) for field in WRITE_FIELDS}
        data.update(code=code, name=name)
        values = _clean(data)
        copy = DocumentTemplate(organization=organization, **values, based_on=source.based_on)
        for key_field, type_field in IMAGE_FIELDS.values():
            setattr(copy, key_field, getattr(source, key_field))
            setattr(copy, type_field, getattr(source, type_field))
        return _save(copy)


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


def copy_app_template(*, actor: Any, model_id: str) -> DocumentTemplate:
    """A template of the organization made from a model of an app (#1189), "Usar como base".

    The copy takes the model's page, texts and images (written to the organization's storage) and
    keeps its id in ``based_on``: from then on an issue that names the model uses the copy. The
    model must be valid and its app effective in the organization; otherwise ``DoesNotExist``.
    """
    import io

    from skeleton.files.storage import delete

    from .app_templates import available_app_template, image_bytes

    with _write(actor) as organization:
        _require_unlocked()
        model = available_app_template(model_id) if isinstance(model_id, str) else None
        if model is None:
            raise DocumentTemplate.DoesNotExist
        data = {
            "code": _free_code(model.slug),
            "name": model.name,
            "description": model.description,
            **{name: model.page[name] for name in PAGE_FIELDS},
            "header_markdown": model.header_markdown,
            "footer_markdown": model.footer_markdown,
            "body_markdown": model.body_markdown,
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
            return _save(template)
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
            raise ValidationError({"__all__": gettext("Só um template ativo pode ser o padrão.")})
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
            raise ValidationError({"code": gettext("Já existe um template com este código.")}) from None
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
