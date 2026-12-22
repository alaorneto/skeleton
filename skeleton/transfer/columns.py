"""Column names of the spreadsheets: what the person reads, and the field behind it (#1488).

An export writes the labels of the screens ("Identificador", "Versão", "Nome"); an import accepts
them, in any language of the instance, and still accepts the technical names of the files exported
before. A label shared by two columns of the same table is never used: that column keeps its
technical name, so a name always leads to one field only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext

CONTROL_COLUMNS = ("sysid", "revision")


def importable_columns(spec: Any) -> tuple[str, ...]:
    sequence = {name for name, _key in getattr(spec, "sequence_fields", ())}
    return tuple(name for name in spec.write_fields if name not in sequence)


def column_titles(spec: Any) -> dict[str, str]:
    """The title of every column the table may have in a file, in the active language."""
    from skeleton.records.labels import field_label
    from skeleton.records.services import SYSTEM_FIELDS

    names = tuple(dict.fromkeys((*SYSTEM_FIELDS, *spec.read_fields, *spec.write_fields)))
    labels = {name: str(field_label(spec, name)).strip() for name in names}
    repeated = Counter(label.casefold() for label in labels.values())
    technical = {name.casefold() for name in names}
    return {
        name: label
        if label and repeated[label.casefold()] == 1 and label.casefold() not in technical - {name.casefold()}
        else name
        for name, label in labels.items()
    }


def resolve_header(spec: Any, header: Iterable[str]) -> tuple[list[str], list[str]]:
    """The field of each column of an uploaded file, and the columns the table does not receive.

    Only ``sysid``, ``revision`` and the importable columns resolve; anything else is unknown.
    """
    allowed = {*CONTROL_COLUMNS, *importable_columns(spec)}
    known = {name.casefold(): name for name in allowed}
    default = settings.LANGUAGE_CODE
    for code in dict.fromkeys((default, *(code for code, _name in settings.LANGUAGES))):
        with translation.override(code):
            titles = column_titles(spec)
            titled = {title.casefold() for title in titles.values()}
            for name, title in titles.items():
                # A title of a column that is not importable is taken too, so it never reads as another.
                known.setdefault(title.casefold(), name)
            revision = gettext("Revisão").casefold()  # The name of the column before 0.42.0.
            if revision not in titled:
                known.setdefault(revision, "revision")
    names, unknown = [], []
    for written in header:
        name = known.get(written.strip().casefold())
        if name is None or name not in allowed:
            unknown.append(written)
        names.append(name or written)
    return names, unknown


def required_columns(spec: Any) -> frozenset[str]:
    """The columns a new record cannot leave blank."""
    fields = {name: spec.model._meta.get_field(name) for name in importable_columns(spec)}
    return frozenset(name for name, field in fields.items() if not field.blank and not field.has_default())


def importable_specs(user: Any) -> list[Any]:
    """The tables ``user`` may import into: read and create allowed, one permission query for all."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import table_permissions
    from skeleton.records.services import readable_specs
    from skeleton.system.record_operations import require_operation

    permitted = table_permissions(user)
    found = []
    for spec in readable_specs(user):
        if (spec.model._meta.label_lower, "create") not in permitted or not importable_columns(spec):
            continue
        try:
            require_operation(spec, "create")
        except PermissionDenied:
            continue
        found.append(spec)
    return found
