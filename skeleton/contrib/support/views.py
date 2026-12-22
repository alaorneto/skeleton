"""The organization's pages of the tickets (``/o/<org>/apps/skeleton_support/``).

Every page goes through ``SupportService``: the service decides what the person reads and which
side the person is on, and the page only draws it. Changes are ``POST`` with CSRF and carry the
revision the person saw (``expected_revision``), so two answers to the same state have one winner.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.platform_support import ticket_draft
from skeleton.web.form_widgets import ChoiceCards
from skeleton.web.views import tenant_page

from .presentation import ACTION_LABELS, action_buttons, conversation, process_history, ticket_steps
from .service_api import QueueInfo, SupportService

PAGE_SIZE = 25
STATUS_FILTERS = ("open", "in_progress", "waiting_requester", "resolved", "closed", "cancelled")


class TicketForm(forms.Form):
    queue = forms.ChoiceField(label=gettext_lazy("Fila"))
    category = forms.ChoiceField(label=gettext_lazy("Categoria"), required=False)
    priority = forms.ChoiceField(
        label=gettext_lazy("Prioridade"),
        initial="normal",
        choices=(
            ("low", gettext_lazy("Baixa")),
            ("normal", gettext_lazy("Normal")),
            ("high", gettext_lazy("Alta")),
            ("urgent", gettext_lazy("Urgente")),
        ),
        # The impact as choice cards (board 71): what each level means for the person.
        widget=ChoiceCards(
            descriptions={
                "low": gettext_lazy("Pode esperar"),
                "normal": gettext_lazy("Atrapalha, mas não impede"),
                "high": gettext_lazy("Impede parte do trabalho"),
                "urgent": gettext_lazy("Estou sem conseguir trabalhar"),
            }
        ),
    )
    subject = forms.CharField(label=gettext_lazy("Assunto"), max_length=200)
    body = forms.CharField(
        label=gettext_lazy("Descrição"),
        max_length=20000,
        widget=forms.Textarea(attrs={"rows": 8}),
        help_text=gettext_lazy("Conte o que aconteceu, o que esperava e como reproduzir. Aceita Markdown."),
    )
    # A new key per page view: a second submission of the same page returns the first ticket.
    token = forms.UUIDField(widget=forms.HiddenInput)
    # Board 71: what happened first, then where it goes and how urgent it is.
    sections = (
        (gettext_lazy("O que aconteceu"), ("subject", "body")),
        (gettext_lazy("Para quem e com que urgência"), (("queue", 6), ("category", 6), "priority")),
    )

    def __init__(self, *args: Any, queues: tuple[QueueInfo, ...], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field: Any = self.fields["queue"]
        field.choices = [(queue.key, queue.label) for queue in queues]
        if len(queues) == 1:
            field.initial = queues[0].key
        category: Any = self.fields["category"]
        category.choices = [("", gettext("Sem categoria"))] + [
            (queue.label, [(item.id, item.label) for item in queue.categories]) for queue in queues if queue.categories
        ]
        if not self.is_bound:
            self.initial["token"] = uuid4()


class MessageForm(forms.Form):
    body = forms.CharField(label=gettext_lazy("Mensagem"), max_length=20000, widget=forms.Textarea(attrs={"rows": 5}))
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)


def person(request: HttpRequest) -> Any:
    """The signed-in person (the page's guard already refused anonymous visitors)."""
    return request.user


def _url(name: str, organization_id: UUID, **kwargs: Any) -> str:
    return reverse(f"skeleton_support:{name}", kwargs={"organization_id": organization_id, **kwargs})


def _tabs(request: HttpRequest, status: str | None, mine: bool) -> list[dict[str, Any]]:
    from .models import Ticket

    labels = dict(Ticket.Status.choices)
    tabs: list[dict[str, Any]] = [
        {"label": gettext("Todos"), "url": "?mine=1" if mine else "?", "current": status is None}
    ]
    for code in STATUS_FILTERS:
        tabs.append(
            {"label": labels[code], "url": f"?status={code}" + ("&mine=1" if mine else ""), "current": status == code}
        )
    return tabs


@tenant_page()
def home(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    service = SupportService()
    status = request.GET.get("status") or None
    if status not in STATUS_FILTERS:
        status = None
    mine = request.GET.get("mine") == "1"
    page = service.tickets(
        actor=person(request), status=status, mine=mine, page_size=PAGE_SIZE, cursor=request.GET.get("cursor") or None
    )
    next_url = None
    if page.next_cursor:
        query = request.GET.copy()
        query["cursor"] = page.next_cursor
        next_url = f"{request.path}?{query.urlencode()}"
    return render(
        request,
        "skeleton_support/home.html",
        {
            "organization_id": organization_id,
            "tickets": page.items,
            "next_url": next_url,
            "tabs": _tabs(request, status, mine),
            "mine": mine,
            "mine_url": "?"
            + "&".join(part for part in (f"status={status}" if status else "", "" if mine else "mine=1") if part),
            "can_open": bool(service.queues(actor=person(request))),
        },
    )


@tenant_page()
def new(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    service = SupportService()
    queues = service.queues(actor=person(request))
    if not queues:
        raise PermissionDenied
    initial: dict[str, Any] = {}
    if request.method != "POST" and "draft" in request.GET:
        # A screen of the core asked for this ticket (#1489): the person checks the text and sends it.
        draft = ticket_draft(actor=person(request), code=request.GET["draft"], ref=request.GET.get("ref", ""))
        if draft is not None:
            initial = {"subject": draft.subject, "body": draft.body}
    form = TicketForm(request.POST if request.method == "POST" else None, queues=queues, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                ticket = service.open_ticket(
                    actor=person(request),
                    queue=data["queue"],
                    subject=data["subject"],
                    body=data["body"],
                    category=data["category"],
                    priority=data["priority"],
                    idempotency_key=str(data["token"]),
                )
        except InvalidInput as error:
            for field, problems in error.errors.items():
                for problem in problems:
                    form.add_error(field if field in form.fields else None, problem)
        except (Conflict, Forbidden) as error:
            form.add_error(None, str(error.detail))
        else:
            messages.success(request, gettext("Chamado %(code)s aberto.") % {"code": ticket.code})
            return redirect(_url("ticket", organization_id, ticket_id=ticket.sysid))
    return render(
        request,
        "skeleton_support/new.html",
        {"organization_id": organization_id, "form": form, "queues": queues},
    )


@tenant_page()
def ticket(request: HttpRequest, organization_id: UUID, ticket_id: UUID) -> HttpResponse:
    return _detail(request, organization_id, ticket_id, MessageForm())


def _detail(request: HttpRequest, organization_id: UUID, ticket_id: UUID, form: MessageForm) -> HttpResponse:
    service = SupportService()
    found = service.ticket(actor=person(request), ticket_id=ticket_id)
    form.initial.setdefault("expected_revision", found.revision)
    history: tuple[Any, ...] = ()
    if found.flow_instance is not None:
        from skeleton.service_api.flows import FlowService

        try:
            history = FlowService().history(actor=person(request), instance_id=found.flow_instance, page_size=50).items
        except (NotFound, Forbidden):
            history = ()  # The process is the agents' and the requester's: others read only the ticket.
    return render(
        request,
        "skeleton_support/ticket.html",
        {
            "organization_id": organization_id,
            "ticket": found,
            "conversation": conversation(found, service.messages(actor=person(request), ticket_id=ticket_id)),
            "steps": ticket_steps(found.status),
            "history": process_history(history),
            "form": form,
            "actions": action_buttons(
                found.actions, lambda name: _url("action", organization_id, ticket_id=ticket_id, action=name)
            ),
            "breadcrumbs": [
                {"label": gettext("Chamados"), "url": _url("home", organization_id)},
                {"label": found.code},
            ],
        },
    )


@tenant_page()
@require_POST
def action(request: HttpRequest, organization_id: UUID, ticket_id: UUID, action: str) -> HttpResponse:
    """Reply, resolve, confirm, reopen or cancel: the service decides whether the person may."""
    if action not in ACTION_LABELS:
        raise Http404
    form = MessageForm(request.POST)
    needs_text = action in ("reply", "resolve", "reopen")
    if not needs_text:
        form.fields["body"].required = False
    if not form.is_valid():
        return _detail(request, organization_id, ticket_id, form)
    data = form.cleaned_data
    service = SupportService()
    common = {"actor": request.user, "ticket_id": ticket_id, "expected_revision": data["expected_revision"]}
    try:
        with transaction.atomic():
            if action == "reply":
                service.reply(**common, body=data["body"])
            elif action == "resolve":
                service.resolve(**common, body=data["body"])
            elif action == "confirm":
                service.confirm(**common)
            elif action == "reopen":
                service.reopen(**common, body=data["body"])
            else:
                service.cancel(**common, reason=data["body"] or "")
    except InvalidInput as error:
        for problems in error.errors.values():
            for problem in problems:
                form.add_error("body" if "body" in form.fields else None, problem)
        return _detail(request, organization_id, ticket_id, form)
    except Conflict as error:
        messages.error(request, str(error.detail))
    else:
        messages.success(request, str(ACTION_LABELS[action].done))
    return redirect(_url("ticket", organization_id, ticket_id=ticket_id))
