"""Labels of the table and field catalog (#929)."""

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system.catalog_labels import update_catalog_labels
from skeleton.web.views import form_error, pagination

from .forms import (
    CatalogLabelForm,
)
from .guards import platform_page
from .helpers import _model, _search

# --------------------------------------------------------------------------- catalog


def _label_form(request, record):
    return CatalogLabelForm(
        request.POST or None,
        initial={"label": record.label, "description": record.description, "expected_revision": record.revision},
    )


@platform_page(capability="inventory.read")
@require_safe
def catalog(request):
    query, filters = _search(request)
    queryset = _model("sk_system.TableDefinition").objects.order_by("db_table")
    if query:
        queryset = queryset.filter(
            Q(db_table__icontains=query) | Q(label__icontains=query) | Q(model_label__icontains=query)
        )
    return render(
        request,
        "skeleton/web/platform/catalog.html",
        {"platform_section": "catalog", "rows": pagination(request, queryset, validated_filters=filters), "q": query},
    )


@platform_page(capability="inventory.read")
@require_http_methods(["GET", "POST"])
@transaction.atomic
def catalog_table(request, sysid):
    TableDefinition = _model("sk_system.TableDefinition")
    table = get_object_or_404(TableDefinition.objects, pk=sysid)
    form = _label_form(request, table)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            revision = data.pop("expected_revision")
            try:
                table = update_catalog_labels(TableDefinition, table.pk, data, expected_revision=revision)
            except ConcurrentUpdate as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("Rótulo da tabela atualizado."))
                return redirect("platform:catalog-table", sysid=table.pk)
        else:
            status = 400
    fields = _model("sk_system.FieldDefinition").objects.filter(table=table).order_by("name")
    return render(
        request,
        "skeleton/web/platform/catalog_table.html",
        {"platform_section": "catalog", "table": table, "fields": fields, "form": form},
        status=status,
    )


@platform_page(capability="inventory.read")
@require_http_methods(["GET", "POST"])
@transaction.atomic
def catalog_field(request, sysid):
    FieldDefinition = _model("sk_system.FieldDefinition")
    field = get_object_or_404(FieldDefinition.objects.select_related("table"), pk=sysid)
    form = _label_form(request, field)
    status = 200
    table_url = reverse("platform:catalog-table", kwargs={"sysid": field.table_id})
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            revision = data.pop("expected_revision")
            try:
                update_catalog_labels(FieldDefinition, field.pk, data, expected_revision=revision)
            except ConcurrentUpdate as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("Rótulo do campo %(name)s atualizado.") % {"name": field.name})
                return redirect(table_url)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "catalog",
            "form": form,
            "title": gettext("Campo %(name)s") % {"name": field.name},
            "eyebrow": gettext("Catálogo · %(label)s") % {"label": field.table.label},
            "description": gettext(
                "Somente rótulo e descrição são editáveis; tipo, coluna e sensibilidade vêm do código."
            ),
            "submit_label": gettext("Salvar"),
            "cancel_url": table_url,
        },
        status=status,
    )
