"""The sample spreadsheet of a table (#1488): the right columns and two rows filled in.

Values are made up from the kind of each column. The only data read is the first record a required
reference may point to, through the same ``target_queryset`` that validates the import.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext

from .columns import column_titles, importable_columns, required_columns


def sample_csv(spec: Any, *, user: Any) -> bytes:
    from .csvio import write_csv

    titles, required = column_titles(spec), required_columns(spec)
    names = importable_columns(spec)
    rows = [
        [_value(spec, name, titles[name], number, user=user, required=name in required) for name in names]
        for number in (1, 2)
    ]
    return write_csv([titles[name] for name in names], rows)


def sample_filename(spec: Any) -> str:
    from skeleton.records.labels import table_label

    name = slugify(table_label(spec)) or spec.model._meta.model_name
    return gettext("exemplo-%(table)s.csv") % {"table": name}


def _value(spec: Any, name: str, title: str, number: int, *, user: Any, required: bool) -> Any:
    field = spec.model._meta.get_field(name)
    if name in spec.sensitive_fields and not required:
        return ""
    if field.is_relation:
        return _reference(spec, field, user=user) if required else ""
    if field.choices:
        return next((value for value, _label in field.flatchoices if value not in (None, "")), "")
    if isinstance(field, models.EmailField):
        return f"exemplo{number}@example.com"
    if isinstance(field, models.URLField):
        return f"https://example.com/{number}"
    if isinstance(field, models.BooleanField):
        return gettext("sim")
    if isinstance(field, models.DateTimeField):
        return datetime.combine(_day(number), time(9)).isoformat()
    if isinstance(field, models.DateField):
        return _day(number)
    if isinstance(field, models.TimeField):
        return time(8 + number)
    if isinstance(field, (models.IntegerField, models.DecimalField, models.FloatField)):
        return number
    if isinstance(field, (models.CharField, models.TextField)):
        text = gettext("%(column)s de exemplo %(number)s") % {"column": title, "number": number}
        limit = field.max_length
        return text if not limit or len(text) <= limit else f"EX-{number}"[:limit]
    return ""


def _day(number: int) -> date:
    return timezone.localdate() + timedelta(days=number)


def _reference(spec: Any, field: Any, *, user: Any) -> Any:
    from django.core.exceptions import PermissionDenied

    from skeleton.records.references import target_queryset

    try:
        targets = target_queryset(field, user=user, source_model=spec.model)
        return targets.order_by("pk").values_list("pk", flat=True).first() or ""
    except PermissionDenied:
        return ""
