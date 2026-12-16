"""Request-local, allowlisted projections shared by the standard record pages."""

import json
from datetime import date, datetime, time
from urllib.parse import urlencode

from django import forms
from django.apps import apps
from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist, PermissionDenied
from django.db import models
from django.urls import NoReverseMatch, reverse
from django.utils import formats, timezone
from django.utils.safestring import SafeString
from django.utils.translation import gettext, gettext_lazy

from skeleton.access.capabilities import APPS_MANAGE, has_capability
from skeleton.access.policies import has_table_permission
from skeleton.common.markdown import MarkdownTooLong, context_images, render_html, to_plain_text
from skeleton.common.models import SecuredRecord
from skeleton.records.references import target_queryset
from skeleton.records.services import SYSTEM_FIELDS, records_data
from skeleton.system.app_registry import get_app
from skeleton.system.presentation import SYSTEM_READ_FIELDS, FieldUISpec, FormSectionSpec, get_model_ui
from skeleton.system.registry import get_spec
from skeleton.system.setup_wizard import all_setup_steps, setup_progress
from skeleton.tenancy.context import current_context
from skeleton.web.form_layout import natural_form_span, natural_model_span, pack_spans
from skeleton.web.form_widgets import MissingPrerequisite
from skeleton.web.forms import CHANGE_PREFIX, formatted_text_features

UNAVAILABLE = gettext_lazy("Referência indisponível")
# The access fields of SecuredRecord keep Django's default verbose names in the abstract model
# (changing them would touch every migration); the screens name them here (#945).
ACCESS_LABELS = {
    "owner": gettext_lazy("Responsável"),
    "visibility": gettext_lazy("Visibilidade"),
    "owning_group": gettext_lazy("Grupo responsável"),
}
# System columns in Portuguese on the detail page (#1301): the model's verbose_name is the
# English column name, and renaming it would be a migration on every table.
SYSTEM_LABELS = {
    "sysid": gettext_lazy("Identificador"),
    "created_at": gettext_lazy("Criado em"),
    "updated_at": gettext_lazy("Atualizado em"),
    "revision": gettext_lazy("Revisão"),
    "deleted_at": gettext_lazy("Removido em"),
    "created_by": gettext_lazy("Criado por"),
    "updated_by": gettext_lazy("Atualizado por"),
    "deleted_by": gettext_lazy("Removido por"),
}
AUTHOR_FIELDS = ("created_by", "updated_by", "deleted_by")
ACCESS_HELP = {
    "owner": gettext_lazy("Pessoa da organização que responde pelo registro."),
    "owning_group": gettext_lazy("Só vale com a visibilidade Grupo: os membros dele leem o registro."),
}
VISIBILITY_CARDS = {
    "descriptions": {
        "private": gettext_lazy("O responsável e quem recebeu concessão."),
        "group": gettext_lazy("Também os membros do grupo responsável."),
        "organization": gettext_lazy("Todos os membros da organização."),
    },
    "icons": {"private": "lock", "group": "users", "organization": "building"},
}


def _title_field(spec):
    configured = get_model_ui(spec.model._meta.label_lower).list.title_field
    if configured:
        return configured
    return next(
        (
            name
            for name in ("title", "name", "code")
            if name in spec.read_fields and not spec.model._meta.get_field(name).is_relation
        ),
        None,
    )


def safe_record_label(record, spec):
    name = _title_field(spec)
    value = getattr(record, name) if name else None
    return str(value) if isinstance(value, (str, int, float)) and value != "" else str(record.sysid)


def list_fields(spec):
    """Include every service metadata dependency to prevent deferred-load N+1."""
    columns = get_model_ui(spec.model._meta.label_lower).list.columns
    title = _title_field(spec)
    return tuple(
        dict.fromkeys((*SYSTEM_FIELDS, *[name for name in columns if name != "__label__"], *([title] if title else [])))
    )


def _field_label(spec, name):
    if name == "__label__":
        return gettext("Registro")
    for section in get_model_ui(spec.model._meta.label_lower).form.sections:
        for field in section.fields:
            if field.name == name and field.label is not None:
                return field.label
    if name in ACCESS_LABELS:
        return ACCESS_LABELS[name]
    if name in SYSTEM_LABELS:
        return SYSTEM_LABELS[name]
    return str(spec.model._meta.get_field(name).verbose_name).capitalize()


def _value(field, value):
    if value is None:
        return UNAVAILABLE if field.is_relation else "—"
    if field.is_relation:
        return str(value)
    if field.choices:
        label = dict(field.flatchoices).get(value, value)
        return str(label)
    if isinstance(value, bool):
        return gettext("Sim") if value else gettext("Não")
    if isinstance(value, datetime):
        value = timezone.localtime(value) if timezone.is_aware(value) else value
        return formats.date_format(value, "DATETIME_FORMAT")
    if isinstance(value, date):
        return formats.date_format(value, "DATE_FORMAT")
    if isinstance(value, time):
        return formats.time_format(value, "TIME_FORMAT")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(formats.localize(value)) if value != "" else "—"


def _markdown_fields(spec):
    """The fields shown as formatted text, by name, with their features (#826, #1181)."""
    _, sections = _layout(spec)
    declared = {item.name: item for section in sections for item in section.fields}
    fields = {}
    for name in dict.fromkeys((*declared, *spec.read_fields)):
        try:
            features = formatted_text_features(spec, name, declared.get(name))
        except FieldDoesNotExist:
            continue
        if features is not None:
            fields[name] = features
    return fields


def _markdown_entry(entry, value, features):
    """A read-only entry of formatted text: the HTML of the server, never the stored markers."""
    if value in (None, ""):
        return entry
    try:
        # Images only of the organization of the page (#1371); the route authorizes each read.
        images = context_images() if "image" in features else None
        html = render_html(str(value), features=features, image_src=images)
    except MarkdownTooLong:
        return entry  # Shown as escaped text, as every other value.
    # render_html escapes everything typed by a person (skeleton.common.markdown).
    entry["html"] = SafeString(html)
    return entry


def _markdown_plain(value, features):
    if value in (None, ""):
        return value
    try:
        return to_plain_text(str(value), features=features) or "—"
    except MarkdownTooLong:
        return value


LIST_TEXT_LIMIT = 160


def _column_kind(spec, name: str) -> str:
    """How a list column aligns (#469): ``num``, ``date``, ``bool`` or ``text``, from ``_meta`` only."""
    if name == "__label__":
        return "text"
    field = spec.model._meta.get_field(name)
    if field.is_relation or field.choices:
        return "text"
    if isinstance(field, (models.IntegerField, models.DecimalField, models.FloatField)):
        return "num"
    if isinstance(field, (models.DateField, models.TimeField)):  # DateTimeField is a DateField.
        return "date"
    if isinstance(field, models.BooleanField):
        return "bool"
    return "text"


def _list_text(text: str) -> str:
    """Long values are cut in the list only; the detail shows everything."""
    text = str(text)
    return text if len(text) <= LIST_TEXT_LIMIT else text[:LIST_TEXT_LIMIT].rstrip() + "…"


def list_context(spec, records, *, user, params=None):
    ui = get_model_ui(spec.model._meta.label_lower).list
    records = list(records)
    projected = records_data(records, list_fields(spec), user=user)
    kinds = {name: _column_kind(spec, name) for name in ui.columns}
    labels = {name: _field_label(spec, name) for name in ui.columns}
    markdown = _markdown_fields(spec)
    rows = []
    for record, values in zip(records, projected, strict=True):
        rows.append(
            {
                "sysid": str(record.sysid),
                "label": safe_record_label(record, spec),
                "cells": [
                    {
                        "text": _list_text(
                            safe_record_label(record, spec)
                            if name == "__label__"
                            else _value(
                                spec.model._meta.get_field(name),
                                _markdown_plain(values.get(name), markdown[name])
                                if name in markdown
                                else values.get(name),
                            )
                        ),
                        "kind": kinds[name],
                        # The column of the cell, for the stacked table below 640 px (#777).
                        "label": labels[name],
                    }
                    for name in ui.columns
                ],
            }
        )
    params = params or {}
    return {
        "headings": [{"label": labels[name], "kind": kinds[name]} for name in ui.columns],
        "record_rows": rows,
        "filters": [
            {"name": name, "label": _field_label(spec, name), "value": params.get(name, "")} for name in ui.filters
        ],
    }


def grouped_specs(specs):
    """Group already-authorized projected catalogue entries without database work."""
    groups = {}
    for entry in specs:
        app_label = entry["table_key"].split(".", 1)[0]
        if app_label not in groups:
            try:
                label = get_app(app_label).label
            except KeyError:
                label = str(apps.get_app_config(app_label).verbose_name)
            groups[app_label] = {"app_label": app_label, "label": label, "models": []}
        groups[app_label]["models"].append(entry)
    return sorted(groups.values(), key=lambda group: (group["label"].casefold(), group["app_label"]))


def _layout(spec):
    layout = get_model_ui(spec.model._meta.label_lower).form
    # Without declared sections the fields go in one untitled group (#951), never a generic title.
    sections = layout.sections or (
        FormSectionSpec("fields", "", tuple(FieldUISpec(name) for name in spec.write_fields)),
    )
    return layout, sections


def _tabs(layout, sections):
    ids = {section["tab_id"] for section in sections}
    return [{"id": tab.id, "label": tab.label} for tab in layout.tabs if tab.id in ids]


def _picker_url(spec, name, instance, operation):
    organization_id = current_context().organization_id
    if organization_id is None:
        return None
    url = reverse(
        "web:reference-picker",
        kwargs={"organization_id": organization_id, "table_key": spec.model._meta.label_lower, "field_name": name},
    )
    params = {"record": str(instance.pk)} if instance is not None else {}
    if operation == "access":
        params["access"] = "1"
    return url + "?" + urlencode(params)


def _missing_prerequisite(field, *, spec, instance, user, operation):
    """Detect a required ForeignKey with zero authorized target records (#1107).

    Optional FKs are intentionally out of scope. Links are included only when the server
    confirms the actor passes the destination gate (create on the target table or setup wizard).
    """
    if operation not in ("create", "edit"):
        return None
    if not field.is_relation or field.many_to_many or field.one_to_many:
        return None
    if field.null or field.blank:
        return None
    if instance is not None and getattr(instance, field.attname, None) is not None:
        return None
    organization_id = current_context().organization_id
    if organization_id is None:
        return None
    try:
        if target_queryset(field, user=user, source_model=spec.model).exists():
            return None
    except PermissionDenied:
        return None

    related = field.remote_field.model
    target_label = str(related._meta.verbose_name)
    missing = gettext("Nenhum cadastro de %(target)s disponível ainda.") % {"target": target_label}
    action_url = ""
    action_label = ""

    if issubclass(related, SecuredRecord):
        try:
            target_spec = get_spec(related._meta.label_lower)
        except KeyError:
            target_spec = None
        if (
            target_spec is not None
            and target_spec.expose_api
            and target_spec.write_fields
            and has_table_permission(related, user=user, action="create")
        ):
            try:
                action_url = reverse(
                    "web:record-create",
                    kwargs={"organization_id": organization_id, "table_key": related._meta.label_lower},
                )
                action_label = gettext("Cadastrar %(target)s") % {"target": target_label}
            except NoReverseMatch:
                action_url = ""

    if not action_url and all_setup_steps() and has_capability(user, APPS_MANAGE):
        progress = setup_progress(user)
        if progress.steps and not progress.ready:
            try:
                action_url = reverse("web:organization-setup", kwargs={"organization_id": organization_id})
                action_label = gettext("Abrir assistente de configuração")
            except NoReverseMatch:
                action_url = ""

    ask = (
        ""
        if action_url
        else gettext("Peça a quem administra a organização para cadastrar %(target)s.") % {"target": target_label}
    )
    return MissingPrerequisite(missing=missing, action_url=action_url, action_label=action_label, ask=ask)


def _accessible(bound):
    # With an error, the message takes the place of the help below the field (#944), so the
    # control points only at what is on the page.
    if bound.errors:
        bound.field.widget.attrs["aria-invalid"] = "true"
        bound.field.widget.attrs["aria-describedby"] = bound.auto_id + "_error"
    elif bound.help_text:
        bound.field.widget.attrs["aria-describedby"] = bound.auto_id + "_helptext"


def resolve_field_span(col_span, columns, *, wide=False):
    """Resolve the grid once, preserving source order and explicit dimensions."""
    if (
        col_span is not None
        and (type(col_span) is not int or not 1 <= col_span <= 12)
        or type(columns) is not int
        or columns not in (1, 2)
        or type(wide) is not bool
    ):
        raise ValueError("Invalid CRUD field dimensions.")
    return col_span if col_span is not None else (12 if wide or columns == 1 else 6)


def _pack_section(fields, columns):
    """Natural widths packed in rows of 12 for a one-column section (#951); two columns keep 6/12."""
    if columns != 1:
        return
    spans = pack_spans([entry.pop("_width") for entry in fields])
    for entry, span in zip(fields, spans, strict=True):
        entry["col_span"] = span


def _width(item_span, natural):
    return (item_span, *natural)


def _access_controls(form):
    """Translated labels, visibility as radio cards and the group shown only for "Grupo" (#945, #957).

    Presentation only: the access service still validates the combination of visibility and group.
    """
    from skeleton.web.form_widgets import ChoiceCards, show_when

    for name, label in ACCESS_LABELS.items():
        if name in form.fields:
            form.fields[name].label = label
            if name in ACCESS_HELP:
                form.fields[name].help_text = ACCESS_HELP[name]
    visibility = form.fields.get("visibility")
    if visibility is not None and not isinstance(visibility.widget, ChoiceCards):
        visibility.widget = ChoiceCards(
            choices=[(value, label) for value, label in visibility.choices if value != ""], **VISIBILITY_CARDS
        )
    group = form.fields.get("owning_group")
    if group is not None:
        show_when(group, "visibility", "group")


def form_sections(form, spec, *, instance=None, user, operation="edit"):
    if operation in ("delete", "restore"):
        return {"sections": [], "tabs": [], "active_tab": None}
    if operation == "access":
        _access_controls(form)
        fields = []
        for bound in form.visible_fields():
            _accessible(bound)
            entry = {
                "bound": bound,
                "label": ACCESS_LABELS.get(bound.name, bound.label),
                "help_text": ACCESS_HELP.get(bound.name, bound.help_text),
                "read_only": False,
                "col_span": resolve_field_span(None, 1),
                "_width": _width(None, natural_form_span(bound.field)),
            }
            if spec.model._meta.get_field(bound.name).is_relation:
                entry.update(
                    picker_url=_picker_url(spec, bound.name, instance, operation),
                    table_key=spec.model._meta.label_lower,
                    record_id=str(instance.pk) if instance else "",
                )
            fields.append(entry)
        _pack_section(fields, 1)
        return {
            "sections": [
                {"id": "access", "label": gettext("Gerenciar acesso"), "columns": 1, "tab_id": None, "fields": fields}
            ],
            "tabs": [],
            "active_tab": None,
        }
    layout, declared_sections = _layout(spec)
    read_names = tuple(
        item.name
        for section in declared_sections
        for item in section.fields
        if item.read_only and item.name in (set(spec.read_fields) | SYSTEM_READ_FIELDS)
    )
    values = records_data([instance], read_names, user=user)[0] if instance is not None and read_names else {}
    sections = []
    active_tab = None
    for declared in declared_sections:
        fields = []
        for item in declared.fields:
            field = spec.model._meta.get_field(item.name)
            if item.read_only:
                if instance is not None and item.name in values:
                    entry = {
                        "label": item.label or _field_label(spec, item.name),
                        "read_only": True,
                        "value": _value(field, values[item.name]),
                        "help_text": item.help_text if item.help_text is not None else field.help_text,
                        "col_span": resolve_field_span(
                            item.col_span,
                            declared.columns,
                            wide=field.get_internal_type() in ("TextField", "JSONField"),
                        ),
                        "_width": _width(item.col_span, natural_model_span(field)),
                    }
                    features = formatted_text_features(spec, item.name, item)
                    if features is not None:
                        entry = _markdown_entry(entry, values[item.name], features)
                    fields.append(entry)
                continue
            if item.name not in form.fields:
                continue
            bound = form[item.name]
            _accessible(bound)
            entry = {
                "bound": bound,
                "label": bound.label,
                "help_text": bound.help_text,
                "read_only": False,
                "col_span": resolve_field_span(
                    item.col_span, declared.columns, wide=isinstance(bound.field.widget, forms.Textarea)
                ),
                "_width": _width(item.col_span, natural_form_span(bound.field)),
            }
            control = CHANGE_PREFIX + item.name
            if control in form.fields:
                entry["change_bound"] = form[control]
                _accessible(entry["change_bound"])
            if field.is_relation:
                prereq = _missing_prerequisite(field, spec=spec, instance=instance, user=user, operation=operation)
                if prereq is not None:
                    entry["missing_prerequisite"] = prereq
                    entry["col_span"] = 12
                    entry["_width"] = (12, 12, False)
                else:
                    entry["picker_url"] = _picker_url(spec, item.name, instance, operation)
                    entry["table_key"] = spec.model._meta.label_lower
                    entry["record_id"] = str(instance.pk) if instance else ""
            fields.append(entry)
            if bound.errors and active_tab is None and declared.tab_id:
                active_tab = declared.tab_id
        _pack_section(fields, declared.columns)
        if fields:
            sections.append(
                {
                    "id": declared.id,
                    "label": declared.label,
                    "columns": declared.columns,
                    "tab_id": declared.tab_id,
                    "fields": fields,
                }
            )
    tabs = _tabs(layout, sections)
    return {"sections": sections, "tabs": tabs, "active_tab": active_tab or (tabs[0]["id"] if tabs else None)}


def _person_label(person):
    try:
        profile = person.profile
    except ObjectDoesNotExist:
        profile = None
    name = (getattr(profile, "display_name", "") or "").strip() or person.get_full_name().strip()
    return name or person.email


def _relation_labels(record, values, *, user):
    """The detail page names a reference instead of printing its sysid (#1301).

    ``records_data`` already kept only the references the person can read (None for the rest);
    each label is read through the same ``target_queryset``, one query per field. An empty
    reference reads "—", a hidden one "Referência indisponível", never the sysid.
    """
    from skeleton.records.references import reference_label

    labels = {}
    model = type(record)
    # Who created, changed or removed it: plain sysid columns, named only for the organization's
    # active members (the same people the owner picker lists); anyone else keeps "—".
    authors = {values[name] for name in AUTHOR_FIELDS if values.get(name)}
    if authors:
        membership = apps.get_model("sk_tenancy", "Membership")
        active = membership.objects.filter(is_active=True, user_id__in=authors).values("user_id")
        people = {
            person.pk: _person_label(person)
            for person in apps.get_model("sk_accounts", "User")
            .objects.select_related("profile")
            .filter(sysid__in=active)
        }
        for name in AUTHOR_FIELDS:
            if values.get(name):
                labels[name] = people.get(values[name], "—")
    for name, value in values.items():
        try:
            field = model._meta.get_field(name)
        except FieldDoesNotExist:
            continue
        if not field.is_relation or not field.concrete:
            continue
        if getattr(record, field.attname) is None:
            labels[name] = "—"
            continue
        if value is None:
            continue
        try:
            target = (
                target_queryset(field, user=user, source_model=model, access=name in ACCESS_LABELS)
                .filter(pk=value)
                .first()
            )
        except PermissionDenied:
            target = None
        if target is None:
            labels[name] = UNAVAILABLE
        elif target._meta.label_lower == "sk_accounts.user":
            labels[name] = _person_label(target)
        else:
            labels[name] = reference_label(target, user=user)
    return labels


def detail_sections(record, spec, *, user):
    layout, declared_sections = _layout(spec)
    permitted = tuple(dict.fromkeys((*spec.read_fields, *SYSTEM_FIELDS)))
    values = records_data([record], permitted, user=user)[0]
    values.update(_relation_labels(record, values, user=user))
    sections = []
    seen = set()
    for declared in declared_sections:
        fields = []
        for item in declared.fields:
            if item.name not in permitted:
                continue
            field = spec.model._meta.get_field(item.name)
            entry = {
                "label": item.label or _field_label(spec, item.name),
                "help_text": item.help_text if item.help_text is not None else field.help_text,
                "read_only": True,
                "value": _value(field, values.get(item.name)),
                "col_span": resolve_field_span(
                    item.col_span, declared.columns, wide=field.get_internal_type() in ("TextField", "JSONField")
                ),
                "_width": _width(item.col_span, natural_model_span(field)),
            }
            features = formatted_text_features(spec, item.name, item)
            if features is not None:
                entry = _markdown_entry(entry, values.get(item.name), features)
            fields.append(entry)
            seen.add(item.name)
        _pack_section(fields, declared.columns)
        if fields:
            sections.append(
                {
                    "id": declared.id,
                    "label": declared.label,
                    "columns": declared.columns,
                    "tab_id": declared.tab_id,
                    "fields": fields,
                }
            )
    remaining = [name for name in permitted if name not in seen]
    if remaining:
        sections.append(
            {
                "id": "system-details",
                "label": gettext("Outros dados"),
                "columns": 2,
                "tab_id": None,
                "fields": [_other_entry(spec, name, values.get(name)) for name in remaining],
            }
        )
    tabs = _tabs(layout, sections)
    return {"sections": sections, "tabs": tabs, "active_tab": tabs[0]["id"] if tabs else None}


def _other_entry(spec, name, value):
    """A field of "Outros dados": readable, but outside the declared layout."""
    field = spec.model._meta.get_field(name)
    entry = {
        "label": _field_label(spec, name),
        "read_only": True,
        "value": _value(field, value),
        "col_span": resolve_field_span(None, 2, wide=field.get_internal_type() in ("TextField", "JSONField")),
    }
    features = formatted_text_features(spec, name)
    return _markdown_entry(entry, value, features) if features is not None else entry


def _audit_value(value, redacted):
    if redacted:
        return gettext("[redigido]")
    if value is None or value == "":
        return "—"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _table_label(model_label: str) -> str:
    """The table's name from the in-memory registry; the technical label when it is unknown."""
    from skeleton.system.registry import get_spec

    try:
        return str(get_spec(model_label).label)
    except (KeyError, LookupError):
        return model_label


def audit_rows(events):
    """Audit page rows: the REST shape, with the changes as rows Field / Before / After (#287).

    The service already kept only the visible columns and redacted the sensitive ones; this
    only draws them. The template escapes every value.
    """
    from skeleton.audit.presentation import audit_data

    rows = []
    for event in events:
        data = audit_data(event)
        data["changes"] = [
            {
                "field": name,
                "old": _audit_value(change.get("old"), bool(change.get("redacted"))),
                "new": _audit_value(change.get("new"), bool(change.get("redacted"))),
            }
            for name, change in sorted(data["changes"].items())
            if isinstance(change, dict)
        ]
        data["table_label"] = _table_label(data.get("model_label", ""))
        rows.append(data)
    return rows
