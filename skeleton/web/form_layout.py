"""Field widths on the 12-column grid (#951), shared by plain Django forms and the CRUD renderer.

The width of a control hints at what goes in it: a date is narrow, a name is wide. Each field
gets a natural width from its type; consecutive fields are packed in rows of 12, and what a row
has left goes to its most variable text field (never to a date or a postal code). A field alone
on its row takes the whole row. Explicit widths (``col_span`` of a manifest, ``("name", 6)`` of
a form's ``sections``) are kept as written.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from django import forms

__all__ = ["form_layout", "natural_form_span", "natural_model_span", "pack_spans"]

FULL = 12


def _text_span(max_length: int | None) -> tuple[int, bool]:
    if max_length is None:
        return 6, True
    # max_length is a ceiling, not the usual size: a name of up to 150 characters starts at 6 and
    # takes the rest of its row; only longer free text starts on a row of its own.
    for limit, span in ((6, 2), (10, 3), (20, 4), (150, 6)):
        if max_length <= limit:
            return span, max_length > 20
    return FULL, True


def natural_form_span(field: forms.Field) -> tuple[int, bool]:
    """``(span, flexible)`` of a form field: its natural width and whether it may take a row's rest."""
    widget = field.widget
    if isinstance(widget, (forms.RadioSelect, forms.CheckboxSelectMultiple, forms.Textarea)):
        return FULL, False
    if isinstance(widget, forms.CheckboxInput):
        return FULL, False
    if isinstance(field, forms.DateTimeField):
        return 4, False
    if isinstance(field, forms.DateField):
        return 3, False
    if isinstance(field, forms.TimeField):
        return 2, False
    if isinstance(field, (forms.IntegerField, forms.DecimalField, forms.FloatField)):
        return 3, False
    if getattr(widget, "input_type", "") == "password":
        return 6, True
    if isinstance(field, forms.EmailField):
        return 6, True
    if isinstance(field, forms.URLField):
        return 8, True
    if isinstance(field, forms.SlugField):
        return 4, True
    if isinstance(field, forms.FileField):
        return 6, True
    if isinstance(widget, forms.SelectMultiple):
        return FULL, False
    if isinstance(widget, forms.Select):
        return 6, "data-combobox" in widget.attrs
    if "inputmode" in widget.attrs and widget.attrs["inputmode"] in ("decimal", "numeric"):
        return 3, False
    return _text_span(getattr(field, "max_length", None))


_MODEL_SPANS = {
    "DateField": (3, False),
    "TimeField": (2, False),
    "DateTimeField": (4, False),
    "BooleanField": (FULL, False),
    "IntegerField": (3, False),
    "BigIntegerField": (3, False),
    "SmallIntegerField": (3, False),
    "PositiveIntegerField": (3, False),
    "PositiveBigIntegerField": (3, False),
    "PositiveSmallIntegerField": (3, False),
    "DecimalField": (3, False),
    "FloatField": (3, False),
    "UUIDField": (6, False),
    "EmailField": (6, True),
    "URLField": (8, True),
    "SlugField": (4, True),
    "TextField": (FULL, False),
    "JSONField": (FULL, False),
    "FileField": (6, True),
    "ImageField": (6, True),
}


def natural_model_span(field: Any) -> tuple[int, bool]:
    """``(span, flexible)`` of a model field, so a record reads on the grid it is edited on."""
    if getattr(field, "is_relation", False):
        return 6, True
    if getattr(field, "choices", None):
        return 6, False
    internal = field.get_internal_type()
    if internal in _MODEL_SPANS:
        return _MODEL_SPANS[internal]
    return _text_span(getattr(field, "max_length", None))


def pack_spans(items: Sequence[tuple[int | None, int, bool]]) -> list[int]:
    """Widths of ``items`` (``(explicit, natural, flexible)``) packed in rows that add up to 12.

    A row closes when the next field would overflow it. Its rest goes to the last flexible field
    without an explicit width, else to the last field without one; a row of explicit widths is
    kept as declared.
    """
    spans: list[int] = []
    rows: list[list[int]] = []
    row: list[int] = []
    used = 0
    for index, (explicit, natural, _flexible) in enumerate(items):
        width = explicit if explicit is not None else min(natural, FULL)
        if row and used + width > FULL:
            rows.append(row)
            row, used = [], 0
        row.append(index)
        used += width
        spans.append(width)
    if row:
        rows.append(row)
    for row in rows:
        rest = FULL - sum(spans[index] for index in row)
        if rest <= 0:
            continue
        free = [index for index in row if items[index][0] is None]
        flexible = [index for index in free if items[index][2]]
        target = (flexible or free or [None])[-1]
        if target is not None:
            spans[target] += rest
    return spans


def _entries(section: Any) -> Iterable[tuple[str, int | None]]:
    for entry in section:
        if isinstance(entry, str):
            yield entry, None
        else:
            name, span = entry
            if type(span) is not int or not 1 <= span <= FULL:
                raise ValueError(f"Invalid width for form field {name!r}.")
            yield name, span


def form_layout(form: forms.BaseForm) -> list[dict[str, Any]]:
    """The groups of a plain form, with each visible field and its width.

    Without ``sections`` the form is one untitled group, one field per row, as before. With
    ``sections = ((title, ("name", ("other", 6), ...)), ...)`` (title ``None`` for an untitled
    group) each group is a ``fieldset``; a visible field that no group lists goes to the last
    one, and a listed field the form does not have (fields added conditionally) is skipped. A third
    item ``{"show_when": "controller=value|value"}`` shows the whole group only for those values
    (like ``form_widgets.show_when`` for one field; the server still decides what it means).
    """
    visible = {bound.name: bound for bound in form.visible_fields()}
    declared = getattr(form, "sections", None)
    if not declared:
        return (
            [{"title": None, "fields": [{"bound": bound, "span": FULL} for bound in visible.values()]}]
            if visible
            else []
        )
    groups = []
    seen: set[str] = set()
    for declared_group in declared:
        title, entries, *options = declared_group
        show = (options[0] if options else {}).get("show_when")
        if show is not None and (not isinstance(show, str) or "=" not in show or not show.split("=", 1)[0]):
            raise ValueError("show_when of a form section is 'controller=value|value'.")
        names = [(name, span) for name, span in _entries(entries) if name in visible and name not in seen]
        seen.update(name for name, _ in names)
        groups.append({"title": title, "names": names, "show_when": show})
    rest = [(name, None) for name in visible if name not in seen]
    if rest:
        groups[-1]["names"].extend(rest)
    result = []
    for group in groups:
        if not group["names"]:
            continue
        items = [(span, *natural_form_span(visible[name].field)) for name, span in group["names"]]
        spans = pack_spans(items)
        fields = [{"bound": visible[name], "span": span} for (name, _), span in zip(group["names"], spans, strict=True)]
        result.append({"title": group["title"], "fields": fields, "show_when": group["show_when"]})
    return result
