"""What the pages of an import show from its stored files (#1488): the lines and the errors.

The row of ``TransferJob`` holds only counts; the content stays in the private storage, so these
functions open the file of the person who sent it, read one page of it and forget it. What each
line changes comes from the records that person may update, in one query for the page, and only for
columns they read; a sensitive column is neither compared nor shown.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext

from .columns import CONTROL_COLUMNS, importable_columns, resolve_header

MAX_COLUMNS = 4
MAX_NAMED_CHANGES = 2
MAX_CELL = 120


@dataclass(frozen=True)
class PreviewLine:
    line: int
    cells: tuple[str, ...]
    creates: bool
    outcome: str


@dataclass(frozen=True)
class RowProblem:
    line: int | None
    column: str
    message: str
    value: str
    record: str


def _content(key: str) -> bytes:
    from skeleton.files.storage import open_object

    with open_object(key) as stream:
        return stream.read()


def _cut(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_CELL else text[:MAX_CELL].rstrip() + "…"


def preview_lines(
    spec: Any, file_key: str, *, user: Any, offset: int = 0, limit: int = 5
) -> tuple[list[str], list[PreviewLine]]:
    """The titles and one page of the lines of a checked file, with what each line does."""
    from .csvio import CsvFormatError, read_csv

    try:
        written, rows = read_csv(_content(file_key))
        names, unknown = resolve_header(spec, written)
        if unknown:
            return [], []
        page = [(number, row) for number, row in islice(enumerate(rows, start=2), offset, offset + limit)]
    except CsvFormatError:
        return [], []
    shown = [
        position
        for position, name in enumerate(names)
        if name not in CONTROL_COLUMNS and name not in spec.sensitive_fields
    ][:MAX_COLUMNS]
    items = [(number, dict(zip(names, row, strict=False)), row) for number, row in page]
    changes = _changes(
        spec, [values for _number, values, _row in items], titles=dict(zip(names, written, strict=True)), user=user
    )
    lines = []
    for (number, values, row), outcome in zip(items, changes, strict=True):
        cells = tuple(_cut(row[position]) if position < len(row) else "" for position in shown)
        lines.append(PreviewLine(number, cells, not (values.get("sysid") or "").strip(), outcome))
    return [written[position] for position in shown], lines


def _changes(spec: Any, lines: list[dict[str, str]], *, titles: dict[str, str], user: Any) -> list[str]:
    from skeleton.records.labels import join_words
    from skeleton.records.services import record_queryset, records_data

    identifiers = {}
    for values in lines:
        text = (values.get("sysid") or "").strip()
        try:
            identifiers[text] = UUID(text)
        except ValueError:
            continue
    fields = [
        name for name in importable_columns(spec) if name in spec.read_fields and name not in spec.sensitive_fields
    ]
    current: dict[UUID, dict[str, Any]] = {}
    if identifiers:
        try:
            records = list(record_queryset(spec, user=user, action="update").filter(pk__in=set(identifiers.values())))
        except PermissionDenied:
            records = []
        current = {row["sysid"]: row for row in records_data(records, fields, user=user)}
    result = []
    for values in lines:
        text = (values.get("sysid") or "").strip()
        if not text:
            result.append(gettext("Criar"))
            continue
        before = current.get(identifiers.get(text))  # type: ignore[arg-type]
        if before is None:
            result.append(gettext("Alterar"))
            continue
        changed = [titles[name] for name in fields if name in values and _differs(spec, name, values[name], before)]
        if not changed:
            # A column that is not shown may still change, so the line never promises "nothing".
            result.append(gettext("Alterar"))
        elif len(changed) > MAX_NAMED_CHANGES:
            result.append(gettext("Alterar %(count)s campos") % {"count": len(changed)})
        else:
            result.append(gettext("Alterar %(fields)s") % {"fields": join_words([item.lower() for item in changed])})
    return result


def _differs(spec: Any, name: str, raw: str, before: dict[str, Any]) -> bool:
    from .imports import cell_value

    field = spec.model._meta.get_field(name)
    try:
        value = cell_value(spec.model, name, raw)
        value = field.target_field.to_python(value) if field.is_relation else field.to_python(value)
    except (ValidationError, ValueError, TypeError):
        return True
    return bool(value != before.get(name))


def read_problems(report_key: str, *, offset: int = 0, limit: int = 50) -> list[RowProblem]:
    """One page of the stored report: each error with its line, column and how to fix it."""
    from .csvio import CsvFormatError, read_csv

    try:
        header, rows = read_csv(_content(report_key))
        return [_problem(dict(zip(header, row, strict=False))) for row in _page(rows, offset, limit)]
    except CsvFormatError:
        return []


def _page(rows: Iterator[list[str]], offset: int, limit: int) -> Iterator[list[str]]:
    return islice(rows, offset, offset + limit)


def _problem(row: dict[str, str]) -> RowProblem:
    line = row.get("linha", "")
    column = row.get("coluna", "")
    return RowProblem(
        line=int(line) if line.isdigit() else None,
        column="" if column == "record_sealed" else column,
        message=row.get("mensagem", ""),
        value=_cut(row.get("valor", "")),
        record=_cut(row.get("registro", "")),
    )
