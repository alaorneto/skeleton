"""Issue and read printable documents (#1186): authorization always derives from the target record.

A table opts in with ``TableSpec(documents=DocumentPolicy(...))``. Issuing needs ``read`` and the
policy's ``issue_action`` on the record; listing, reading and downloading need ``read``. A target
of another organization, a deleted or unreadable one and a table without opt-in all answer the
same "not found" (``Http404`` here, ``NotFound`` in the service API).

``issue`` validates everything and writes a ``pending`` document in the caller's transaction, with
the job ``documents.render`` (payload: the document's id) in the same transaction; the PDF is only
ever rendered by that job. A repeated ``idempotency_key`` of the same person returns the document
it created.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import formats, timezone
from django.utils.translation import gettext

from skeleton.common.markdown import MAX_SOURCE_LENGTH

from .fields import BODY_FIXED, validate_text
from .models import Document, DocumentTemplate

RENDER_JOB = "documents.render"
TITLE_MAX = 200
NUMBER_MAX = 60
VALUE_MAX = 1_000
IDEMPOTENCY_MAX = 100


class IdempotencyConflict(ValidationError):
    """The ``idempotency_key`` already named a document of another record."""


@dataclass(frozen=True)
class Resolved:
    """The template chosen for an issue: the row (None for an app's model) and what is frozen of it."""

    code: str
    name: str
    template: DocumentTemplate | None
    snapshot: dict[str, Any]
    body_markdown: str


def document_spec(key: Any) -> Any:
    """The spec of an authorizable table (exposed or derived) that opted in to documents; else 404."""
    from skeleton.access.derivation import is_authorizable
    from skeleton.access.policies import refuse_external
    from skeleton.system.registry import get_spec

    refuse_external()
    try:
        spec = get_spec(key)
    except (KeyError, LookupError, TypeError):
        raise Http404 from None
    if getattr(spec, "documents", None) is None or not is_authorizable(spec.model):
        raise Http404
    return spec


def readable_target(spec: Any, target_sysid: Any, *, user: Any) -> Any:
    """The live target when the actor reads it; otherwise 404 (missing, foreign or not readable)."""
    from skeleton.access.policies import authorized_queryset

    try:
        record = authorized_queryset(spec.model, user=user, action="read").filter(pk=target_sysid).first()
    except (PermissionDenied, ValidationError, ValueError):
        record = None
    if record is None:
        raise Http404
    return record


def issuable_target(spec: Any, target_sysid: Any, *, user: Any) -> Any:
    """Read first (404), then the policy's action (403)."""
    from skeleton.access.policies import require_record_action

    record = readable_target(spec, target_sysid, user=user)
    if spec.documents.issue_action != "read":
        require_record_action(record, user=user, action=spec.documents.issue_action)
    return record


def can_issue(spec: Any, record: Any, *, user: Any) -> bool:
    from skeleton.access.policies import require_record_action

    if spec.documents.issue_action == "read":
        return True
    try:
        require_record_action(record, user=user, action=spec.documents.issue_action)
    except PermissionDenied:
        return False
    return True


def _table(spec: Any) -> Any:
    from skeleton.system.models import TableDefinition

    return TableDefinition.objects.get(model_label=spec.model._meta.label_lower, available=True)


def documents_for(spec: Any, target_sysid: Any, *, user: Any) -> Any:
    """The documents of a record the actor reads, newest first."""
    record = readable_target(spec, target_sysid, user=user)
    return Document.objects.filter(target_table=_table(spec), target_sysid=record.pk).order_by("-created_at", "sysid")


def readable_document(document_id: Any, *, user: Any) -> Document:
    """A document whose target the actor reads now (checked again on every call); else 404."""
    try:
        document = Document.objects.select_related("target_table").filter(pk=document_id).first()
    except (ValidationError, ValueError):
        document = None
    if document is None:
        raise Http404
    spec = document_spec(document.target_table.model_label)
    readable_target(spec, document.target_sysid, user=user)
    return document


def offered_templates(spec: Any) -> list[Resolved]:
    """The templates a person may choose for this table: the allowed active ones, default first."""
    from .templates import active_templates

    allowed = spec.documents.templates
    rows = active_templates([code for code in allowed if "." not in code] if allowed is not None else None)
    offered = [_resolved(row) for row in rows]
    from .app_templates import offered_app_templates

    offered += offered_app_templates(spec, exclude={row.based_on for row in rows if row.based_on})
    return offered


def _resolved(template: DocumentTemplate) -> Resolved:
    return Resolved(template.code, template.name, template, template.snapshot(), template.body_markdown)


def resolve_template(spec: Any, code: Any) -> Resolved:
    """The template ``code`` names for this table, or ``ValidationError`` (unknown, inactive, not allowed).

    ``<app_id>.<slug>`` names the model of an app: the organization's active copy of it (``based_on``)
    wins over the model itself (#1189).
    """
    if not isinstance(code, str) or not code or len(code) > 120:
        raise ValidationError({"template": gettext("Escolha um template.")}, code="unknown_template")
    allowed = spec.documents.templates
    if allowed is not None and code not in allowed:
        raise ValidationError(
            {"template": gettext("Este template não serve para este registro.")}, code="unknown_template"
        )
    queryset = DocumentTemplate.objects.filter(state=DocumentTemplate.State.ACTIVE)
    if "." in code:
        copy = queryset.filter(based_on=code).order_by("-is_default", "created_at").first()
        if copy is not None:
            return _resolved(copy)
        from .app_templates import app_template_for

        model = app_template_for(spec, code)
        if model is not None:
            return model
    else:
        template = queryset.filter(code=code).first()
        if template is not None:
            return _resolved(template)
    raise ValidationError({"template": gettext("Template inexistente ou inativo.")}, code="unknown_template")


def format_value(value: Any) -> str:
    """The text of a placeholder: dates in the person's format, ``None`` empty, the rest as text."""
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return formats.date_format(
            timezone.localtime(value) if timezone.is_aware(value) else value, "SHORT_DATETIME_FORMAT"
        )
    if isinstance(value, datetime.date):
        return formats.date_format(value, "SHORT_DATE_FORMAT")
    if isinstance(value, bool):
        return gettext("Sim") if value else gettext("Não")
    return str(value)


def _values(spec: Any, record: Any, values: Mapping[str, Any] | None) -> dict[str, str]:
    policy = spec.documents
    merged: dict[str, Any] = {}
    if policy.values is not None:
        merged.update(policy.values(record) or {})
    if values is not None:
        if not isinstance(values, Mapping):
            raise ValidationError({"values": gettext("Informe os valores por campo.")}, code="invalid")
        merged.update(values)
    unknown = sorted(set(merged) - set(policy.fields))
    if unknown:
        raise ValidationError(
            {"values": gettext("Campos que este registro não oferece: %(names)s.") % {"names": ", ".join(unknown)}},
            code="unknown_field",
        )
    result = {}
    for name in policy.fields:
        text = format_value(merged.get(name))
        if len(text) > VALUE_MAX:
            raise ValidationError(
                {"values": gettext("Valor longo demais em %(name)s.") % {"name": name}}, code="too_long"
            )
        result[name] = text
    return result


def _line(value: Any, *, field: str, limit: int, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError({field: gettext("Informe um texto.")}, code="invalid")
    text = " ".join(value.split())
    if required and not text:
        raise ValidationError({field: gettext("Informe o título.")}, code="required")
    if len(text) > limit:
        raise ValidationError({field: gettext("Use até %(limit)s caracteres.") % {"limit": limit}}, code="too_long")
    return text


def _organization_name() -> str:
    from .jobs import organization_name

    return organization_name()


def issue(
    *,
    actor: Any,
    table_key: Any,
    record_sysid: Any,
    template: Any,
    title: Any,
    body_markdown: Any = None,
    values: Mapping[str, Any] | None = None,
    number: Any = "",
    idempotency_key: Any = None,
) -> Document:
    """Validate and queue a document; the caller's transaction commits it together with its job."""
    from skeleton.jobs.services import enqueue

    spec = document_spec(table_key)
    record = issuable_target(spec, record_sysid, user=actor)
    key = ""
    if idempotency_key is not None:
        if not isinstance(idempotency_key, str) or not 0 < len(idempotency_key) <= IDEMPOTENCY_MAX:
            raise ValidationError({"idempotency_key": gettext("Chave inválida.")}, code="invalid")
        key = idempotency_key
        existing = Document.objects.filter(requested_by=actor, idempotency_key=key).first()
        if existing is not None:
            if existing.target_table.model_label != spec.model._meta.label_lower or existing.target_sysid != record.pk:
                raise IdempotencyConflict(
                    {"idempotency_key": gettext("Chave já usada em outro registro.")}, code="conflict"
                )
            return existing
    resolved = resolve_template(spec, template)
    title_text = _line(title, field="title", limit=TITLE_MAX, required=True)
    number_text = _line(number, field="number", limit=NUMBER_MAX, required=False)
    body = resolved.body_markdown if body_markdown is None else body_markdown
    try:
        body = validate_text(body, allowed=(*BODY_FIXED, *spec.documents.fields))
    except ValidationError as error:
        raise ValidationError({"body_markdown": error.messages}, code=error.code) from None
    if len(body) > MAX_SOURCE_LENGTH:
        raise ValidationError({"body_markdown": gettext("Texto longo demais.")}, code="too_long")
    filled = _values(spec, record, values)
    filled.update(
        organizacao=_organization_name(),
        titulo=title_text,
        numero=number_text,
        data=formats.date_format(timezone.localdate(), "SHORT_DATE_FORMAT"),
    )
    document = Document(
        organization_id=record.organization_id,
        target_table=_table(spec),
        target_sysid=record.pk,
        template=resolved.template,
        template_code=resolved.code,
        template_snapshot=resolved.snapshot,
        title=title_text,
        number=number_text,
        body_markdown=body,
        values=filled,
        requested_by=actor,
        idempotency_key=key,
    )
    try:
        with transaction.atomic():
            document.save()
    except IntegrityError:
        existing = Document.objects.filter(requested_by=actor, idempotency_key=key).first() if key else None
        if existing is None:
            raise
        return existing
    enqueue(RENDER_JOB, organization_id=record.organization_id, payload={"document_id": str(document.pk)}, actor=actor)
    return document


def download_filename(document: Document) -> str:
    from django.utils.text import slugify

    stem = slugify(document.title)[:80] or "documento"
    return f"{stem}.pdf"
