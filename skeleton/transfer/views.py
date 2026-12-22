"""Pages of the CSV transfers (#182, #183, #1488): export, import and the list of my files.

An import has three steps on one address: the file (``import``), then the check and the result
(``detail``), which follows the job, draws the lines and the errors from the stored files and holds
the button that applies. Nothing is written before that button.

Only the requester sees and downloads a transfer (anyone else gets 404, as if it did not exist);
every download rereads the requester's read permission on the table, so a revocation after the
export stops the download. The file leaves through ``DetachedFileResponse``, always as an
attachment with ``nosniff``, ``sandbox`` and ``no-store``.
"""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.utils.translation import gettext, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.web.errors import error_response
from skeleton.web.views import tenant_page


@tenant_page()
@require_POST
def export_request(request, organization_id, table_key):
    from .exports import request_export

    params = {name: value for name, value in request.POST.items() if name != "csrfmiddlewaretoken"}
    try:
        with transaction.atomic():
            request_export(user=request.user, table_key=table_key, params=params)
    except PermissionDenied:
        raise Http404 from None
    except ValidationError:
        return error_response(request, gettext("Verifique os filtros informados."), status=400)
    messages.success(request, gettext("Preparando o arquivo. Ele aparece aqui quando estiver pronto."))
    return redirect("transfer:list", organization_id=organization_id)


@tenant_page()
@require_POST
def audit_export_request(request, organization_id):
    """Export the audit page's filtered events (#186), for the organization administrator."""
    from .audit_export import request_audit_export

    params = {name: value for name, value in request.POST.items() if name != "csrfmiddlewaretoken"}
    try:
        with transaction.atomic():
            request_audit_export(user=request.user, params=params)
    except PermissionDenied:
        raise Http404 from None
    except ValidationError:
        return error_response(request, gettext("Verifique os filtros informados."), status=400)
    messages.success(request, gettext("Preparando o arquivo. Ele aparece aqui quando estiver pronto."))
    return redirect("transfer:list", organization_id=organization_id)


def _mine(request):
    """The transfers of the person, still kept: anyone else's answers as if it did not exist."""
    from .models import TransferJob

    return TransferJob.objects.filter(requester=request.user, expires_at__gt=timezone.now())


@tenant_page()
@never_cache
@require_safe
def transfer_list(request, organization_id):
    from django.db.models import Case, IntegerField, Value, When

    from .columns import importable_specs
    from .models import TransferJob
    from .status import badge, failure_text, table_name

    # What waits for a decision comes first: a checked import nobody applied yet.
    decision = When(state=TransferJob.State.PREVIEWED, error_count=0, then=Value(0))
    transfers = _mine(request).order_by(
        Case(decision, default=Value(1), output_field=IntegerField()), "-created_at", "pk"
    )[:50]
    rows = []
    for transfer in transfers:
        code, label = badge(transfer)
        rows.append(
            {
                "transfer": transfer,
                "table": table_name(transfer.table_key),
                "badge": code,
                "badge_label": label,
                "failure": failure_text(transfer),
                "action": _row_action(transfer),
            }
        )
    return render(
        request,
        "skeleton/transfer/list.html",
        {"organization_id": organization_id, "rows": rows, "can_import": bool(importable_specs(request.user))},
    )


def _row_action(transfer):
    """The one button of a row, by its situation; a finished or waiting transfer has none."""
    if transfer.kind == transfer.Kind.EXPORT:
        return "download" if transfer.state == transfer.State.READY and transfer.file_key else ""
    if transfer.state == transfer.State.PREVIEWED and not transfer.error_count:
        return "apply"
    return "errors" if transfer.state in (transfer.State.PREVIEWED, transfer.State.FAILED) else ""


@tenant_page()
@require_safe
def transfer_download(request, organization_id, sysid):
    from skeleton.files.responses import DetachedFileResponse
    from skeleton.records.services import record_queryset

    from .exports import exportable_spec
    from .models import TransferJob

    transfer = TransferJob.objects.filter(
        pk=sysid, requester=request.user, state=TransferJob.State.READY, expires_at__gt=timezone.now()
    ).first()
    if transfer is None or not transfer.file_key:
        raise Http404
    from .audit_export import AUDIT_KEY, can_download

    if transfer.table_key == AUDIT_KEY:
        if not can_download(request.user):
            raise Http404
    else:
        try:
            record_queryset(exportable_spec(transfer.table_key), user=request.user, action="read")
        except PermissionDenied:
            raise Http404 from None
    return DetachedFileResponse(storage_key=transfer.file_key, filename=transfer.filename, content_type="text/csv")


def _import_crumbs(organization_id, *, title):
    return [
        {
            "label": gettext("Importações e exportações"),
            "url": reverse("transfer:list", kwargs={"organization_id": organization_id}),
        },
        {"label": title},
    ]


def _steps(current):
    labels = (gettext("Arquivo"), gettext("Conferência"), gettext("Resultado"))
    return [
        {"number": number, "label": label, "current": number == current, "done": number < current}
        for number, label in enumerate(labels, start=1)
    ]


def _import_title(table):
    return gettext("Importar %(table)s") % {"table": table[:1].lower() + table[1:]}


@tenant_page()
@require_safe
def import_start(request, organization_id):
    """Where an import begins without a table: the person picks one of those they may import into."""
    from skeleton.records.labels import table_label

    from .columns import importable_specs

    specs = importable_specs(request.user)
    keys = {spec.model._meta.label_lower for spec in specs}
    chosen = request.GET.get("table", "")
    if not chosen and len(keys) == 1:
        [chosen] = keys
    if chosen:
        if chosen not in keys:
            raise Http404
        return redirect("transfer:import", organization_id=organization_id, table_key=chosen)
    title = gettext("Importar planilha")
    return render(
        request,
        "skeleton/transfer/import_start.html",
        {
            "organization_id": organization_id,
            "title": title,
            "tables": sorted(
                ({"key": spec.model._meta.label_lower, "label": table_label(spec)} for spec in specs),
                key=lambda item: item["label"].casefold(),
            ),
            "breadcrumbs": _import_crumbs(organization_id, title=title),
        },
    )


@tenant_page()
@never_cache
@require_http_methods(["GET", "POST"])
def import_request(request, organization_id, table_key):
    """Upload a CSV; the preview job validates it without writing anything."""
    from skeleton.records.labels import join_words, table_label
    from skeleton.records.services import record_queryset

    from .columns import column_titles, importable_columns, required_columns
    from .exports import exportable_spec
    from .imports import request_import

    try:
        spec = exportable_spec(table_key)
        record_queryset(spec, user=request.user, action="create")
    except PermissionDenied:
        raise Http404 from None
    errors = []
    status = 200
    if request.method == "POST":
        upload = request.FILES.get("file")
        if getattr(request, "skeleton_upload_exceeded", False):
            errors, status = [gettext("O arquivo excede o limite permitido.")], 413
        elif upload is None:
            errors, status = [gettext("Escolha um arquivo CSV.")], 400
        else:
            try:
                with transaction.atomic():
                    transfer = request_import(user=request.user, table_key=table_key, upload=upload)
            except PermissionDenied:
                raise Http404 from None
            except ValidationError as exc:
                from skeleton.web.forms import validation_messages

                errors, status = validation_messages(exc), 400
            else:
                return redirect("transfer:detail", organization_id=organization_id, sysid=transfer.pk)
    titles, required = column_titles(spec), required_columns(spec)
    names = [
        gettext("%(column)s (obrigatória)") % {"column": titles[name]} if name in required else titles[name]
        for name in importable_columns(spec)
    ]
    title = _import_title(table_label(spec))
    return render(
        request,
        "skeleton/transfer/import.html",
        {
            "organization_id": organization_id,
            "table_key": table_key,
            "title": title,
            "columns": join_words(names),
            "identifier": titles["sysid"],
            "revision": titles["revision"],
            "steps": _steps(1),
            "breadcrumbs": _import_crumbs(organization_id, title=title),
            "errors": errors,
        },
        status=status,
    )


@tenant_page()
@never_cache
@require_safe
def import_example(request, organization_id, table_key):
    """The sample spreadsheet: the right columns and two rows filled in, for who may import."""
    from skeleton.records.services import record_queryset

    from .exports import exportable_spec
    from .sample import sample_csv, sample_filename

    try:
        spec = exportable_spec(table_key)
        record_queryset(spec, user=request.user, action="create")
    except PermissionDenied:
        raise Http404 from None
    response = HttpResponse(sample_csv(spec, user=request.user), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = content_disposition_header(True, sample_filename(spec))
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _my_import(request, sysid):
    """An import of the person, with its table still readable by them; otherwise 404."""
    from skeleton.records.services import record_queryset

    from .exports import exportable_spec
    from .models import TransferJob

    transfer = _mine(request).filter(pk=sysid, kind=TransferJob.Kind.IMPORT).first()
    if transfer is None:
        raise Http404
    try:
        spec = exportable_spec(transfer.table_key)
        record_queryset(spec, user=request.user, action="read")
    except PermissionDenied:
        raise Http404 from None
    return transfer, spec


@tenant_page()
@never_cache
@require_safe
def transfer_detail(request, organization_id, sysid):
    """The check of an import and its result; an export lives in the list."""
    from skeleton.access.policies import has_table_permission
    from skeleton.records.labels import table_label

    from .models import TransferJob
    from .status import failure_text

    if _mine(request).filter(pk=sysid, kind=TransferJob.Kind.EXPORT).exists():
        return redirect("transfer:list", organization_id=organization_id)
    transfer, spec = _my_import(request, sysid)
    table = table_label(spec)
    title = _import_title(table)
    state = transfer.State
    applied = transfer.state == state.APPLIED
    return render(
        request,
        "skeleton/transfer/detail.html",
        {
            "organization_id": organization_id,
            "transfer": transfer,
            "table": table,
            "table_key": transfer.table_key,
            "title": title,
            "steps": _steps(3 if applied or transfer.state == state.APPLYING else 2),
            "breadcrumbs": _import_crumbs(organization_id, title=title),
            "waiting": transfer.state in (state.QUEUED, state.RUNNING, state.APPLYING),
            "waiting_message": _waiting_message(transfer),
            "ready": transfer.state == state.PREVIEWED and not transfer.error_count,
            "applied": applied,
            "failure": failure_text(transfer),
            "problems": bool(transfer.report_key),
            "can_audit": applied and has_table_permission(spec.model, user=request.user, action="audit"),
            "consequences": [
                ngettext(
                    "A linha é gravada de uma vez",
                    "As %(count)s linhas são gravadas de uma vez",
                    transfer.row_count,
                )
                % {"count": transfer.row_count},
                gettext("Para desfazer, cada registro precisa ser corrigido ou excluído"),
            ],
        },
    )


def _waiting_message(transfer):
    if transfer.state == transfer.State.APPLYING:
        return gettext("Gravando as linhas…")
    return gettext("Conferindo a planilha…")


@tenant_page()
@never_cache
@require_safe
def transfer_status(request, organization_id, sysid):
    """What ``{% operation_status %}`` asks while the job checks or writes the file."""
    from skeleton.web.fragments import operation_status_response

    transfer, _spec = _my_import(request, sysid)
    state = transfer.State
    if transfer.state in (state.QUEUED, state.RUNNING, state.APPLYING):
        return operation_status_response("running", _waiting_message(transfer))
    # The page tells the outcome, errors included; the box only takes the person there.
    url = reverse("transfer:detail", kwargs={"organization_id": organization_id, "sysid": transfer.pk})
    return operation_status_response("done", "", url)


FIRST_LINES = 5
PAGE_LINES = 50


def _region_page(request, total):
    """``(offset, limit, page)``: the first lines inside the page, pages of 50 when opened alone."""
    from django.core.paginator import Paginator

    from skeleton.web.fragments import is_fragment_request

    if is_fragment_request(request):
        return 0, FIRST_LINES, None
    page = Paginator(range(total), PAGE_LINES).get_page(request.GET.get("page"))
    for name, number in (
        ("previous_url", page.number - 1 if page.has_previous() else None),
        ("next_url", page.number + 1 if page.has_next() else None),
    ):
        setattr(page, name, f"?page={number}" if number else "")
    return max(page.start_index() - 1, 0), PAGE_LINES, page


@tenant_page()
@never_cache
@require_safe
def import_lines(request, organization_id, sysid):
    """The lines of a checked file and what each one does (a deferred region of the check)."""
    from skeleton.web.fragments import render_fragment

    from .preview import preview_lines

    transfer, spec = _my_import(request, sysid)
    if transfer.state != transfer.State.PREVIEWED or transfer.error_count:
        raise Http404
    offset, limit, page = _region_page(request, transfer.row_count)
    headings, lines = preview_lines(spec, transfer.file_key, user=request.user, offset=offset, limit=limit)
    return render_fragment(
        request,
        "skeleton/transfer/lines.html",
        {
            "organization_id": organization_id,
            "transfer": transfer,
            "headings": headings,
            "lines": [(line, list(zip(headings, line.cells, strict=True))) for line in lines],
            "rows": page,
            "more": page is None and transfer.row_count > limit,
        },
        title=gettext("Linhas de %(file)s") % {"file": transfer.filename},
        back_url=reverse("transfer:detail", kwargs={"organization_id": organization_id, "sysid": transfer.pk}),
    )


@tenant_page()
@never_cache
@require_safe
def import_problems(request, organization_id, sysid):
    """The errors of a file: line, column, what came and how to fix it (a deferred region)."""
    from skeleton.web.fragments import render_fragment

    from .preview import read_problems

    transfer, _spec = _my_import(request, sysid)
    if not transfer.report_key:
        raise Http404
    # One more than the page says whether the list goes on: the row only counts the lines.
    problems = read_problems(transfer.report_key, limit=PAGE_LINES + 1)
    return render_fragment(
        request,
        "skeleton/transfer/problems.html",
        {
            "organization_id": organization_id,
            "transfer": transfer,
            "problems": problems[:PAGE_LINES],
            "more": len(problems) > PAGE_LINES,
        },
        title=gettext("O que corrigir em %(file)s") % {"file": transfer.filename},
        back_url=reverse("transfer:detail", kwargs={"organization_id": organization_id, "sysid": transfer.pk}),
    )


@tenant_page()
@require_http_methods(["GET", "HEAD", "POST"])
def import_confirm(request, organization_id, sysid):
    """Apply a checked import; a GET (an old link) goes to the check, where the button is."""
    from .imports import confirm_import
    from .models import TransferJob

    transfer = _mine(request).filter(pk=sysid, kind=TransferJob.Kind.IMPORT).first()
    if transfer is None:
        raise Http404
    if request.method != "POST":
        return redirect("transfer:detail", organization_id=organization_id, sysid=transfer.pk)
    try:
        with transaction.atomic():
            confirm_import(user=request.user, transfer=transfer)
    except PermissionDenied:
        raise Http404 from None
    except ValidationError:
        return error_response(request, gettext("Só uma conferência sem erros pode ser aplicada."), status=409)
    return redirect("transfer:detail", organization_id=organization_id, sysid=transfer.pk)


@tenant_page()
@require_safe
def report_download(request, organization_id, sysid):
    from skeleton.files.responses import DetachedFileResponse
    from skeleton.records.services import record_queryset

    from .exports import exportable_spec

    transfer = _mine(request).filter(pk=sysid).first()
    if transfer is None or not transfer.report_key:
        raise Http404
    try:
        record_queryset(exportable_spec(transfer.table_key), user=request.user, action="read")
    except PermissionDenied:
        raise Http404 from None
    return DetachedFileResponse(
        storage_key=transfer.report_key,
        filename=f"erros-{transfer.filename or 'importacao.csv'}",
        content_type="text/csv",
    )
