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
from django.utils.translation import gettext_lazy as _

__all__ = [
    "form_layout",
    "natural_form_span",
    "natural_model_span",
    "overlong_texts",
    "pack_spans",
    "row_text_budget",
    "value_layout",
]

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
    if getattr(field, "missing_prerequisite", None) is not None:
        return FULL, False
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
    ``{"collapsed": True}`` draws the group closed, in a ``details`` (#1487): the advanced options most
    people never open. It opens by itself when one of its fields has an error.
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
        settings = options[0] if options else {}
        show = settings.get("show_when")
        if show is not None and (not isinstance(show, str) or "=" not in show or not show.split("=", 1)[0]):
            raise ValueError("show_when of a form section is 'controller=value|value'.")
        names = [(name, span) for name, span in _entries(entries) if name in visible and name not in seen]
        seen.update(name for name, _ in names)
        collapsed = bool(settings.get("collapsed"))
        if collapsed and not title:
            raise ValueError("A collapsed form section needs a title.")
        groups.append({"title": title, "names": names, "show_when": show, "collapsed": collapsed})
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
        entry = {"title": group["title"], "fields": fields, "show_when": group["show_when"]}
        if group["collapsed"]:
            entry["collapsed"] = True
            entry["open"] = any(visible[name].errors for name, _ in group["names"])
        result.append(entry)
    return result


def row_text_budget(span: int) -> tuple[int, int]:
    """Characters that fit on one line in a field of ``span`` columns that shares its row (#1097).

    ``(label, help)``: the label (with "(opcional)" when it applies) and the help or error text.
    Measured on the narrowest form card of the interface (646 px: the setup, or an organization page
    on a 1024 px screen with the side menu), about 7.3 px per label character and 6.2 px per help
    character. Wider screens fit more; a text over the budget is cut with an ellipsis there.
    """
    return 7 * span, 9 * span - 4


def overlong_texts(form: forms.BaseForm) -> list[str]:
    """The labels and help texts that would not fit on one line in a field that shares its row.

    A field narrower than the grid shares its row, so its label, help and error stay on one line
    (``site.css``) to keep every column aligned, and what does not fit ends in an ellipsis. This
    lists, as ``"name: label|help (length > budget)"``, every text over ``row_text_budget``, and any
    help that is a list or has several lines, so a test can keep forms short enough: shorten the
    text, or give the field a row of its own (width 12), where texts wrap as usual.
    """
    from django.forms.utils import pretty_name
    from django.utils.html import strip_tags

    from skeleton.web.templatetags.skeleton_format import _required

    problems = []
    for group in form_layout(form):
        for item in group["fields"]:
            span, bound = item["span"], item["bound"]
            if span >= FULL:
                continue
            label_budget, help_budget = row_text_budget(span)
            field = bound.field
            label = str(field.label if field.label is not None else pretty_name(bound.name))
            checkbox = isinstance(field.widget, forms.CheckboxInput)
            if not checkbox and not _required(field):
                label += " " + str(_("(opcional)"))
            if len(label) > label_budget:
                problems.append(f"{bound.name}: label {label!r} ({len(label)} > {label_budget})")
            raw = str(field.help_text or "")
            text = " ".join(strip_tags(raw).split())
            if any(tag in raw for tag in ("<ul", "<ol", "<br", "<p")):
                problems.append(f"{bound.name}: help has several lines")
            elif len(text) > help_budget:
                problems.append(f"{bound.name}: help {text!r} ({len(text)} > {help_budget})")
    return problems


EMPTY = "—"


def _shown(rule: str | None, form: forms.BaseForm) -> bool:
    """Whether a ``show_when`` rule (``controller=value|value``) holds for the form's current values."""
    if not rule:
        return True
    controller, _, accepted = rule.partition("=")
    if controller not in form.fields:
        return True
    current = form[controller].value()
    current = current if isinstance(current, list | tuple) else [current]
    return any(str(item) in accepted.split("|") for item in current)


def _choice_labels(field: forms.Field) -> dict[str, Any]:
    labels: dict[str, Any] = {}
    for value, label in getattr(field, "choices", ()) or ():
        if isinstance(label, list | tuple):  # An optgroup: (group, ((value, label), ...)).
            labels.update({str(inner): text for inner, text in label})
        else:
            labels[str(value)] = label
    return labels


def _model_choice_label(field: forms.ModelChoiceField, value: Any) -> Any:
    """The label of the chosen rows, looked up only among the rows the form offers."""
    from django.core.exceptions import ValidationError

    if value in (None, "", [], ()):
        return None
    many = isinstance(value, list | tuple)
    try:
        rows = list(field.queryset.filter(pk__in=list(value) if many else [value]))
    except (TypeError, ValueError, ValidationError):
        return None
    return ", ".join(str(field.label_from_instance(row)) for row in rows) or None


def _derived_value(bound: forms.BoundField) -> Any:
    """What a bound field shows when the page passes no formatted value: choices by their label."""
    field = bound.field
    if getattr(field.widget, "input_type", "") == "password":
        return None  # A secret is never shown back (#952), not even masked.
    value = bound.value()
    if isinstance(field, forms.BooleanField):
        return _("Sim") if value else _("Não")
    if isinstance(field, forms.ModelChoiceField):
        return _model_choice_label(field, value)
    if getattr(field, "choices", None) is not None:
        labels = _choice_labels(field)
        if isinstance(value, list | tuple):
            return ", ".join(str(labels.get(str(item), item)) for item in value) or None
        return labels.get(str(value), value) if value not in (None, "") else None
    return value


def value_layout(form: forms.BaseForm, values: Any = None) -> list[dict[str, Any]]:
    """The groups of ``form_layout`` read instead of edited (#963): same titles, fields and widths.

    ``values`` maps a field name to the value already formatted by the page (``moment``, money,
    a person's name...); a field it does not list shows its bound value, with choices by their
    label, and a password field shows nothing. An empty value reads "—". A group or a field with
    ``show_when`` appears only while its rule holds, as in the edit.
    """
    values = values if isinstance(values, dict) else {}
    result = []
    for group in form_layout(form):
        if not _shown(group.get("show_when"), form):
            continue
        fields = []
        for item in group["fields"]:
            bound = item["bound"]
            if not _shown(bound.field.widget.attrs.get("data-show-when"), form):
                continue
            value = values[bound.name] if bound.name in values else _derived_value(bound)
            if value is None or value == "" or value == [] or value == ():
                value = EMPTY
            fields.append({"name": bound.name, "label": bound.label, "value": value, "span": item["span"]})
        if fields:
            result.append({"title": group["title"], "fields": fields})
    return result
