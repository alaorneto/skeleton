from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST
from rest_framework.response import Response

from skeleton.api.openapi import INTEGER, UUID, Operation, nullable, obj, string
from skeleton.api.views import TenantAPI, request_fields
from skeleton.service_api import Conflict
from skeleton.service_api.applications import ApplicationService
from skeleton.web.fragments import render_fragment
from skeleton.web.views import tenant_page

from .service_api import NoteService
from .slots import slots_available


@tenant_page()
def home(request, organization_id):
    service = NoteService()
    configuration = ApplicationService().my_configuration(actor=request.user, app_label="example_notes")
    notes = service.list_notes(actor=request.user, page_size=10).items
    return render(
        request,
        "example_notes/home.html",
        {"heading": configuration.get("heading"), "organization_id": organization_id, "notes": notes},
    )


@tenant_page()
def summary(request, organization_id):
    """The count card of the home page, as a deferred region (#1162): the page does not wait for it."""
    count = NoteService().note_count(actor=request.user)
    return render_fragment(
        request,
        "example_notes/summary.html",
        {"count": count, "organization_id": organization_id},
        title=gettext("Resumo das anotações"),
        back_url=reverse("example_notes:home", kwargs={"organization_id": organization_id}),
    )


@tenant_page()
def note(request, organization_id, note_id):
    """The page of one note, with the slot example_notes.note_highlights (#1056)."""
    from skeleton.service_api.flows import FlowService

    found = NoteService().get_note(actor=request.user, note_id=note_id)  # NotFound answers 404.
    heading = ApplicationService().my_configuration(actor=request.user, app_label="example_notes").get("heading")
    breadcrumbs = [
        {"label": heading, "url": reverse("example_notes:home", kwargs={"organization_id": organization_id})},
        {"label": found.title},
    ]
    context = {
        "organization_id": organization_id,
        "note": found,
        "processes": FlowService().subject_processes(actor=request.user, table_key="example_notes.note", sysid=note_id)
        if hasattr(FlowService, "subject_processes")
        else (),
        "breadcrumbs": breadcrumbs,
        "slots_available": slots_available(),  # Without slots the page opens without highlights (#1063).
    }
    return render(request, "example_notes/note.html", context)


@tenant_page()
@require_POST
@transaction.atomic
def request_publication(request, organization_id, note_id):
    """Starts the publication flow; the request then appears in the author's task inbox."""
    try:
        with transaction.atomic():
            NoteService().request_publication(actor=request.user, note_id=note_id)
    except Conflict:
        messages.error(request, gettext("Esta anotação já tem um pedido de publicação em andamento."))
        return redirect("example_notes:home", organization_id=organization_id)
    messages.success(request, gettext("Pedido de publicação iniciado. Preencha-o na sua caixa de tarefas."))
    return redirect("flows:tasks", organization_id=organization_id)


class SummaryView(TenantAPI):
    # Documented in /api/v1/openapi.json (#178) for actors where the app is active.
    openapi = {"GET": Operation("Resumo das anotações", obj({"count": INTEGER, "heading": nullable(string())}))}

    def get(self, request, organization_id):
        count = NoteService().note_count(actor=request.user)
        configuration = ApplicationService().my_configuration(actor=request.user, app_label="example_notes")
        return Response({"count": count, "heading": configuration.get("heading")})


PUBLICATION = obj({"instance": UUID, "number": string(), "status": string(), "outcome": string(), "revision": INTEGER})


class PublicationView(TenantAPI):
    """``POST {"note": "<uuid>"}`` starts the publication flow; ``GET ?note=<uuid>`` reads its state."""

    openapi = {
        "GET": Operation(
            "Pedido de publicação de uma anotação",
            obj({"publication": nullable(PUBLICATION)}),
            query=(("note", UUID, "Anotação."),),
        ),
        "POST": Operation(
            "Pede a publicação de uma anotação (201 ao criar, 200 se já havia pedido igual)",
            obj({"publication": PUBLICATION}),
            status="2XX",
            request=obj({"note": UUID, "idempotency_key": string()}, required=("note",)),
        ),
    }

    def get(self, request, organization_id):
        status = NoteService().publication_status(actor=request.user, note_id=request.query_params.get("note"))
        return Response({"publication": _status(status)})

    @transaction.atomic
    def post(self, request, organization_id):
        data = request_fields(request)
        status = NoteService().request_publication(
            actor=request.user, note_id=data.get("note"), idempotency_key=data.get("idempotency_key")
        )
        return Response({"publication": _status(status)}, status=201 if status.created else 200)


def _status(status):
    if status is None:
        return None
    return {
        "instance": status.instance_id,
        "number": status.number,
        "status": status.status,
        "outcome": status.outcome,
        "revision": status.revision,
    }


@tenant_page()
@require_POST
def search_options(request, organization_id):
    """Opções da própria organização para um campo com busca no servidor."""
    from skeleton.web.live_search import LiveOption, live_search_response

    def options(term):
        page = NoteService().search_notes(actor=request.user, term=term, page_size=21)
        return (LiveOption(str(note.sysid), note.title, note.code) for note in page.items)

    return live_search_response(request, options)
