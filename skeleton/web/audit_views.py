"""The audit of the organization (#184, #1488): who changed what, found by the name of the record.

The names come from two live searches (records and people), sent by ``POST``; the address of the
page only carries identifiers. Reading goes through ``AuditLogService`` with the filters of
``parse_audit_filters``, so nothing here widens what ``authorized_audit_queryset`` allows.
"""

from __future__ import annotations

from datetime import timedelta

from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache

from skeleton.web.form_widgets import LiveChoiceField
from skeleton.web.live_search import LiveOption, live_search_response
from skeleton.web.people import people_labels
from skeleton.web.views import can_action, service_pagination, tenant_page

DEFAULT_PERIOD = "30"
PERIODS = (
    ("7", gettext_lazy("Últimos 7 dias")),
    ("30", gettext_lazy("Últimos 30 dias")),
    ("90", gettext_lazy("Últimos 90 dias")),
    ("365", gettext_lazy("Último ano")),
    ("all", gettext_lazy("Todo o período")),
)
RECORDS_FOUND = 20
PEOPLE_FOUND = 20


def _period_filters(params):
    """``(params of the audit filters, period)``: the period of the page becomes its ``from``.

    Opened without filters, the page shows the last 30 days; a link that already filters (a record,
    a request) shows everything it points to, unless it says a period.
    """
    values = {name: value for name, value in params.items() if value != ""}
    period = values.pop("period", None)
    narrowed = set(values) - {"page", "page_size"}
    if period is None:
        period = "all" if narrowed else DEFAULT_PERIOD
    if period not in dict(PERIODS):
        raise ValidationError({"period": gettext("Período desconhecido.")})
    if period != "all" and not {"from", "to"} & narrowed:
        first = timezone.localdate() - timedelta(days=int(period) - 1)
        values["from"] = first.isoformat()
    elif {"from", "to"} & narrowed:
        period = ""  # The dates of the folded filters say it.
    return values, period


def _record_choice(value, chosen):
    """The record already chosen, named only when a row of the page showed its name to the person."""
    known = chosen.get(value)
    return known or LiveOption(value, gettext("Registro escolhido"), value)


def _record_option(spec, sysid, label, deleted):
    from skeleton.records.labels import table_label

    table = table_label(spec)
    detail = gettext("%(table)s · removido") % {"table": table} if deleted else table
    return LiveOption(str(sysid), label, detail)


def _people_options(values, *, user):
    named = people_labels(values, actor=user)
    return [LiveOption(value, named.get(value) or gettext("Pessoa indisponível")) for value in values]


class AuditFilterForm(forms.Form):
    """What the page filters by, in words; the technical filters stay folded."""

    record_sysid = forms.Field()
    actor = forms.Field()
    operation = forms.ChoiceField(required=False, label=gettext_lazy("O que fez"))
    period = forms.ChoiceField(required=False, label=gettext_lazy("Quando"))

    def __init__(self, *args, organization_id, user, operations, period, chosen, **kwargs):
        super().__init__(*args, auto_id="audit-%s", **kwargs)
        self.fields["record_sysid"] = LiveChoiceField(
            label=gettext_lazy("Registro"),
            source=reverse("web:audit-search", kwargs={"organization_id": organization_id, "kind": "records"}),
            resolve=lambda values: [_record_choice(value, chosen) for value in values],
            placeholder=gettext_lazy("Buscar registro pelo nome"),
            required=False,
        )
        self.fields["actor"] = LiveChoiceField(
            label=gettext_lazy("Quem"),
            source=reverse("web:audit-search", kwargs={"organization_id": organization_id, "kind": "people"}),
            resolve=lambda values: _people_options(values, user=user),
            placeholder=gettext_lazy("Todas as pessoas"),
            required=False,
        )
        self.fields["operation"].choices = [("", gettext_lazy("Tudo")), *operations]
        self.fields["period"].choices = [*PERIODS] if period else [("", gettext_lazy("Datas escolhidas")), *PERIODS]


@tenant_page()
def audit(request, organization_id):
    from skeleton.access.policies import is_organization_admin
    from skeleton.audit.filters import operation_choices, parse_audit_filters
    from skeleton.records.changes import audited_records, audited_specs, readable_changes
    from skeleton.records.labels import table_label, table_label_of
    from skeleton.service_api.audit import AuditLogService
    from skeleton.system.registry import get_spec

    params, period = _period_filters(request.GET.dict())
    filters = parse_audit_filters(params)
    administrator = is_organization_admin(request.user)
    rows = service_pagination(
        request,
        lambda **page: AuditLogService().events(actor=request.user, **filters, **page),
        validated_filters={
            **{name: value for name, value in request.GET.dict().items() if value != ""},
            **({"period": period} if period else {}),
        },
    )
    events = list(rows)
    changes = readable_changes(((event.model_label, _changes(event)) for event in events), user=request.user)
    records = audited_records(((event.model_label, event.record_sysid) for event in events), user=request.user)
    restorable = _restorable(events, records, user=request.user)
    rows.object_list = [
        {
            "event": event,
            "changes": changed,
            "record": records.get((event.model_label, event.record_sysid)),
            "table_label": table_label_of(event.model_label),
            "restorable": (event.model_label, event.record_sysid) in restorable and event.operation == "soft_delete",
        }
        for event, changed in zip(events, changes, strict=True)
    ]
    # Domain events of the same request, still retained, for the administrator (#184).
    related = ()
    if "request_id" in filters and administrator:
        related = AuditLogService().related_domain_events(actor=request.user, request_id=filters["request_id"])
    operations = operation_choices()
    form = AuditFilterForm(
        initial={**request.GET.dict(), "period": period},
        organization_id=organization_id,
        user=request.user,
        operations=operations,
        period=period,
        chosen={
            str(sysid): _record_option(get_spec(model_label), sysid, record.label, record.deleted)
            for (model_label, sysid), record in records.items()
            if record.label
        },
    )
    return render(
        request,
        "skeleton/web/audit.html",
        {
            "title": gettext("Auditoria"),
            "rows": rows,
            "organization_id": organization_id,
            "form": form,
            "filters": request.GET,
            "filtered": bool(set(params) - {"page", "page_size", "from"} or request.GET.get("from")),
            "tables": sorted(
                ((spec.model._meta.label_lower, table_label(spec)) for spec in audited_specs(request.user)),
                key=lambda item: item[1].casefold(),
            ),
            "related_events": related,
            # Actors by name, one lookup for the page (#475).
            "people": people_labels((event.actor_sysid for event in events), actor=request.user),
            # The filtered audit as CSV, for the administrator (#186); the period goes as its date.
            "can_export_audit": administrator,
            "export_filters": {name: value for name, value in params.items() if name not in {"page", "page_size"}},
        },
    )


def _changes(event):
    import json

    return {name: change for name, change in json.loads(event.changes_json).items() if isinstance(change, dict)}


def _restorable(events, records, *, user):
    """The deleted records of the page the person may bring back, by the restore page and its version."""
    from skeleton.system.registry import get_spec

    allowed: dict[str, bool] = {}
    result = set()
    for event in events:
        key = (event.model_label, event.record_sysid)
        if key not in records or not records[key].deleted:
            continue
        if event.model_label not in allowed:
            allowed[event.model_label] = can_action(get_spec(event.model_label), user, "restore")
        if allowed[event.model_label]:
            result.add(key)
    return result


@tenant_page()
@never_cache
def audit_search(request, organization_id, kind):
    """The options of the two live filters: records by name, and members by name."""
    from skeleton.records.changes import find_audited_records

    if kind == "records":
        return live_search_response(
            request,
            lambda term: [
                _record_option(*found)
                for found in find_audited_records(term, user=request.user, limit=RECORDS_FOUND + 1)
            ],
            limit=RECORDS_FOUND,
        )
    if kind == "people":
        return live_search_response(request, lambda term: _find_people(term, user=request.user), limit=PEOPLE_FOUND)
    raise Http404


def _find_people(term, *, user):
    """Active members by name; the e-mail is neither searched nor shown."""
    from skeleton.records.changes import audited_specs
    from skeleton.system.search import search_people_rows
    from skeleton.tenancy.models import Membership

    if not audited_specs(user):
        return []  # Who sees no history has nobody to filter by.
    rows = Membership.objects.filter(is_active=True, user__is_active=True, user__deleted_at__isnull=True)
    found = search_people_rows(rows, term, membership=True, email=False).order_by("user__first_name", "pk")
    identifiers = [str(user_id) for user_id in found.values_list("user_id", flat=True)[: PEOPLE_FOUND + 1]]
    return _people_options(identifiers, user=user)
