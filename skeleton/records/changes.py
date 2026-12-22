"""What a change was, in the words of the screens (#1488): the history of a record and the audit.

It receives changes the audit already filtered and redacted (``visible_audit_changes``) and only
draws them: labels for columns, words for values, the name of what a reference points to. Nothing
here widens what the person reads: a redacted value stays hidden and says only that it changed, a
person is named when they are an active member the actor may see, and any other reference only
through ``target_queryset``, the policy of the reference fields. One query per target table, never
per row.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.utils import formats, timezone
from django.utils.dateparse import parse_date, parse_datetime, parse_time
from django.utils.translation import gettext

from .labels import ACCESS_LABELS, field_label, model_field

PERSON = "sk_accounts.user"


@dataclass(frozen=True, slots=True)
class ReadableChange:
    """One column of one event. ``hidden``: sensitive or personal, so only that it changed is said."""

    field: str
    old: str
    new: str
    hidden: bool


def readable_changes(
    events: Iterable[tuple[str, Mapping[str, Mapping[str, Any]]]], *, user: Any
) -> list[tuple[ReadableChange, ...]]:
    """The changes of each ``(model_label, {column: {old, new, redacted}})``, in the same order."""
    from skeleton.system.registry import get_spec

    prepared = []
    wanted: dict[Any, set[UUID]] = {}  # Reference field -> the records it points to.
    for model_label, changes in events:
        try:
            spec = get_spec(model_label)
        except (KeyError, LookupError):
            spec = None
        items = []
        for column, change in changes.items():
            field = model_field(spec, column) if spec is not None else None
            hidden = bool(change.get("redacted"))
            if field is not None and field.is_relation and not hidden:
                for value in (change.get("old"), change.get("new")):
                    identifier = _identifier(value)
                    if identifier is not None:
                        wanted.setdefault(field, set()).add(identifier)
            items.append((column, field, change, hidden))
        prepared.append((spec, items))
    names = _reference_names(wanted, user=user)
    return [
        tuple(
            sorted(
                (_readable(spec, column, field, change, hidden, names) for column, field, change, hidden in items),
                key=lambda item: item.field.casefold(),
            )
        )
        for spec, items in prepared
    ]


def _readable(
    spec: Any, column: str, field: Any, change: Mapping[str, Any], hidden: bool, names: dict[Any, dict[UUID, str]]
) -> ReadableChange:
    label = field_label(spec, column) if spec is not None else column
    if hidden:
        text = gettext("Não mostrado")
        return ReadableChange(label, text, text, True)
    known = names.get(field, {}) if field is not None and field.is_relation else None
    old, new = (_words(field, change.get(name), known) for name in ("old", "new"))
    return ReadableChange(label, old, new, False)


def _identifier(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _reference_names(wanted: dict[Any, set[UUID]], *, user: Any) -> dict[Any, dict[UUID, str]]:
    from .references import reference_label, target_queryset

    to_people = {field for field in wanted if field.remote_field.model._meta.label_lower == PERSON}
    named = _people({pk for field in to_people for pk in wanted[field]}, user=user)
    result: dict[Any, dict[UUID, str]] = {}
    for field, values in wanted.items():
        if field in to_people:
            result[field] = named
            continue
        try:
            targets = target_queryset(field, user=user, source_model=field.model, access=field.name in ACCESS_LABELS)
            result[field] = {
                target.pk: label
                for target in targets.filter(pk__in=values)
                if (label := reference_label(target, user=user)) != str(target.pk)
            }
        except (PermissionDenied, ValidationError, KeyError):
            continue  # No readable policy: the reference stays without a name.
    return result


def _people(identifiers: set[UUID], *, user: Any) -> dict[UUID, str]:
    from skeleton.service_api.errors import ContextRequired, Forbidden
    from skeleton.service_api.identity import PEOPLE_LIMIT, IdentityService

    if not identifiers:
        return {}
    try:
        found = IdentityService().people(actor=user, user_ids=tuple(sorted(identifiers)[:PEOPLE_LIMIT]))
    except (ContextRequired, Forbidden):
        return {}
    return {person.sysid: person.display_name for person in found}


def _words(field: Any, value: Any, known: dict[UUID, str] | None) -> str:
    if value is None or value == "":
        return "—"
    if known is not None:
        return known.get(_identifier(value), gettext("Referência indisponível"))  # type: ignore[arg-type]
    if isinstance(value, bool):
        return gettext("Sim") if value else gettext("Não")
    if field is not None and field.choices:
        return str(dict(field.flatchoices).get(value, value))
    if isinstance(value, str):
        return _moment(field, value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(formats.localize(value))


def _moment(field: Any, value: str) -> str:
    """A date, a time or a number the trigger wrote as text; anything else as it is."""
    try:
        if isinstance(field, models.DateTimeField):
            moment = parse_datetime(value)
            if moment is not None:
                moment = timezone.localtime(moment) if timezone.is_aware(moment) else moment
                return str(formats.date_format(moment, "DATETIME_FORMAT"))
        elif isinstance(field, models.DateField):
            day = parse_date(value)
            if day is not None:
                return str(formats.date_format(day, "DATE_FORMAT"))
        elif isinstance(field, models.TimeField):
            hour = parse_time(value)
            if hour is not None:
                return str(formats.time_format(hour, "TIME_FORMAT"))
        elif isinstance(field, models.DecimalField):
            return str(formats.localize(field.to_python(value)))
    except (ValueError, ValidationError):
        pass
    return value


@dataclass(frozen=True, slots=True)
class AuditedRecord:
    """The record of an audit row as the person may read it now; ``deleted`` ones only to who restores."""

    label: str
    deleted: bool


def audited_records(pairs: Iterable[tuple[str, UUID]], *, user: Any) -> dict[tuple[str, UUID], AuditedRecord]:
    """``{(model_label, sysid): record}`` for the business records the actor reads (or may restore).

    One query per table for the live ones and one more for the deleted ones, only where the actor
    may restore; what is left out is a record the person cannot read, or that no longer exists.
    """
    from skeleton.access.policies import authorized_queryset, table_permissions
    from skeleton.common.models import SecuredRecord
    from skeleton.system.registry import get_spec
    from skeleton.system.search import title_field

    grouped: dict[str, set[UUID]] = {}
    for model_label, sysid in pairs:
        grouped.setdefault(model_label, set()).add(sysid)
    permitted = table_permissions(user) if grouped else frozenset()
    found: dict[tuple[str, UUID], AuditedRecord] = {}
    for model_label, identifiers in grouped.items():
        try:
            spec = get_spec(model_label)
        except (KeyError, LookupError):
            continue
        title = title_field(spec) if spec.expose_api and issubclass(spec.model, SecuredRecord) else None
        if title is None:
            continue
        try:
            live = authorized_queryset(spec.model, user=user).filter(pk__in=identifiers)
            for pk, label in live.values_list("pk", title):
                found[(model_label, pk)] = AuditedRecord(str(label or ""), False)
            missing = {pk for pk in identifiers if (model_label, pk) not in found}
            if missing and (model_label, "restore") in permitted:
                gone = authorized_queryset(spec.model, user=user, action="restore", include_deleted=True)
                for pk, label in gone.filter(pk__in=missing, deleted_at__isnull=False).values_list("pk", title):
                    found[(model_label, pk)] = AuditedRecord(str(label or ""), True)
        except PermissionDenied:
            continue
    return found


def audited_specs(user: Any) -> list[Any]:
    """The business tables whose history the actor may search by record name."""
    from skeleton.access.policies import is_organization_admin, table_permissions

    from .services import readable_specs

    administrator, permitted = is_organization_admin(user), table_permissions(user)
    return [
        spec for spec in readable_specs(user) if administrator or (spec.model._meta.label_lower, "audit") in permitted
    ]


def find_audited_records(term: str, *, user: Any, limit: int) -> list[tuple[Any, UUID, str, bool]]:
    """``(spec, sysid, name, deleted)`` of the records whose name matches ``term``, at most ``limit``.

    The search of the reference picker, over the records the actor reads in the tables whose
    history they may see, plus the deleted ones they may restore.
    """
    from skeleton.access.policies import authorized_queryset, table_permissions
    from skeleton.system.search import apply_label_search, title_field

    permitted = table_permissions(user)
    found: list[tuple[Any, UUID, str, bool]] = []
    for spec in audited_specs(user):
        title = title_field(spec)
        if title is None:
            continue
        sources = [(authorized_queryset(spec.model, user=user), False)]
        if (spec.model._meta.label_lower, "restore") in permitted:
            gone = authorized_queryset(spec.model, user=user, action="restore", include_deleted=True)
            sources.append((gone.filter(deleted_at__isnull=False), True))
        for rows, deleted in sources:
            matches = apply_label_search(rows, title, term).values_list("pk", title)[: limit - len(found)]
            found += [(spec, pk, str(label), deleted) for pk, label in matches]
            if len(found) >= limit:
                return found
    return found
