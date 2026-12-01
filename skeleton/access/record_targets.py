"""The record of a record grant by its display name (#1075): search, labels and linked records.

A record grant names a row by ``(table, record_sysid)``. The administration screens let the
person find that row by the name it shows everywhere else (the title field of its ``TableSpec``,
the same one the reference pickers use) and list the grants by that name. Every lookup goes
through ``authorized_queryset`` of the chosen table in the current organization: the search and
the labels only ever reach rows the actor may read, and a table that is not eligible for grants
is refused like in ``create_record_grant``. A row without a display name shows its UUID.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext

if TYPE_CHECKING:
    from skeleton.accounts.models import User
    from skeleton.system.models import TableDefinition

MATCH_LIMIT = 20
LABEL_LIMIT = 500


def _readable(table: TableDefinition, *, user: User) -> tuple[Any, str | None]:
    """The rows of ``table`` the actor reads and the field that names them; refuses ineligible tables."""
    from skeleton.system.search import title_field

    from .policies import authorized_queryset
    from .services import _eligible_table

    spec = _eligible_table(table, "read")
    return authorized_queryset(spec.model, user=user), title_field(spec)


def find_grant_records(
    table: TableDefinition, term: str, *, user: User, limit: int = MATCH_LIMIT
) -> list[tuple[UUID, str]]:
    """Rows of ``table`` whose display name matches ``term``, as ``(sysid, label)``, at most ``limit``.

    The match is the one of the reference pickers (prefix, and similarity with ``pg_trgm``),
    then any part of the name when that finds nothing. A table without a display name cannot be
    searched: the UUID stays the way to name its rows.
    """
    from skeleton.system.search import apply_label_search, clean_term

    queryset, title = _readable(table, user=user)
    if title is None:
        raise ValidationError(gettext("Esta tabela não tem nome de exibição. Informe o UUID do registro."))
    try:
        term = clean_term(term)
    except ValidationError:
        raise ValidationError(gettext("Digite de 2 a 200 caracteres do nome do registro.")) from None
    rows = list(apply_label_search(queryset, title, term).values_list("pk", title)[:limit])
    if not rows:
        rows = list(
            queryset.filter(**{f"{title}__icontains": term}).order_by(title, "pk").values_list("pk", title)[:limit]
        )
    return [(pk, str(label) if label not in (None, "") else str(pk)) for pk, label in rows]


def grant_record_labels(pairs: Iterable[tuple[TableDefinition, UUID]], *, user: User) -> dict[tuple[UUID, UUID], str]:
    """``{(table sysid, record sysid): label}`` for the rows the actor reads; the others are left out.

    One query per table. A table no longer eligible, a disabled app or a row the actor does not
    read simply gives no label: the screen then shows the UUID.
    """
    by_table: dict[UUID, tuple[TableDefinition, set[UUID]]] = {}
    for table, record in pairs:
        by_table.setdefault(table.pk, (table, set()))[1].add(record)
    labels: dict[tuple[UUID, UUID], str] = {}
    for table_id, (table, records) in by_table.items():
        try:
            queryset, title = _readable(table, user=user)
        except (ValidationError, PermissionDenied, KeyError):
            continue
        if title is None:
            continue
        for pk, label in queryset.filter(pk__in=list(records)[:LABEL_LIMIT]).values_list("pk", title):
            if label not in (None, ""):
                labels[(table_id, pk)] = str(label)
    return labels


def linked_tables(table: TableDefinition, record_sysid: UUID, *, user: User) -> list[str]:
    """Labels of the other tables this record points to with a filled reference, for a note.

    A grant shares one row; rows of other tables the record refers to (often kept by another app,
    such as a calendar behind a schedule) keep their own access. Only the table labels are given,
    from the model metadata of the exposed business tables, never the linked rows themselves.
    """
    from skeleton.common.models import SecuredRecord
    from skeleton.system.registry import get_spec

    queryset, _ = _readable(table, user=user)
    model = queryset.model
    names = []
    for field in model._meta.concrete_fields:
        related = getattr(field, "related_model", None)
        if (
            not field.many_to_one
            or related is None
            or related is model
            or not issubclass(related, SecuredRecord)
            or field.name in ("owner", "owning_group")
        ):
            continue
        try:
            spec = get_spec(related._meta.label_lower)
        except KeyError:
            continue
        if spec.expose_api:
            names.append(field)
    if not names:
        return []
    row = queryset.filter(pk=record_sysid).values(*(field.attname for field in names)).first()
    if row is None:
        return []
    labels = []
    for field in names:
        if row.get(field.attname) is not None:
            spec = get_spec(field.related_model._meta.label_lower)
            label = str(spec.label or field.related_model._meta.verbose_name_plural)
            if label not in labels:
                labels.append(label)
    return labels
