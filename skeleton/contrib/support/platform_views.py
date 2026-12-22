"""The platform's screen of the support channel (``/platform/apps/skeleton_support/screens/queue/``).

The core serves it only to the platform administrator (``@platform_page``) and calls this handler
with the request. Without a query, it lists the platform's queue from the core's index, which
holds only the lines; with ``?organization=<id>&ticket=<id>``, it opens one ticket: the index says
the ticket was addressed to the platform, and ``in_organization`` opens that one organization, in
a transaction of its own, to read it or answer it through the same services the organization uses.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, as_uuid
from skeleton.service_api.platform_support import PlatformSupportService

from .presentation import ACTION_LABELS, action_buttons, conversation
from .service_api import SupportService
from .services import as_platform
from .views import MessageForm, person

PAGE_SIZE = 50
PLATFORM_ACTIONS = ("reply", "resolve")
VIEWS = ("platform", "organization", "closed")


def _base() -> str:
    return reverse("platform:app-screen", kwargs={"app_label": "skeleton_support", "screen_id": "queue"})


def _ticket_url(organization_id: UUID, ticket_id: UUID) -> str:
    return f"{_base()}?organization={organization_id}&ticket={ticket_id}"


def queue(request: HttpRequest) -> HttpResponse:
    organization, ticket = request.GET.get("organization"), request.GET.get("ticket")
    if organization or ticket:
        try:
            organization_id = as_uuid(organization, field="organization")
            ticket_id = as_uuid(ticket, field="ticket")
        except InvalidInput:
            raise Http404 from None
        return _ticket(request, organization_id, ticket_id)
    if request.method != "GET":
        raise Http404
    return _queue(request)


def _queue(request: HttpRequest) -> HttpResponse:
    view = request.GET.get("view", "platform")
    if view not in VIEWS:  # Also the former "open": it was these two lists together.
        view = "platform"
    closed = view == "closed"
    service = PlatformSupportService()
    try:
        page = service.queue(
            actor=person(request),
            awaiting=None if closed else view,
            only_closed=closed,
            page_size=PAGE_SIZE,
            cursor=request.GET.get("cursor") or None,
        )
    except InvalidInput:
        raise Http404 from None
    tabs = [
        {"label": label, "url": f"{_base()}?view={code}", "current": view == code}
        for code, label in (
            ("platform", gettext("Esperando você")),
            ("organization", gettext("Esperando a organização")),
            ("closed", gettext("Encerrados")),
        )
    ]
    next_url = f"{_base()}?view={view}&cursor={page.next_cursor}" if page.next_cursor else None
    return render(
        request,
        "skeleton_support/platform_queue.html",
        {
            "platform_section": "apps",
            "entries": [
                {"entry": entry, "url": _ticket_url(entry.organization_id, entry.ticket_id)} for entry in page.items
            ],
            "view": view,
            "totals": service.queue_totals(actor=person(request)),
            "tabs": tabs,
            "next_url": next_url,
        },
    )


def _ticket(request: HttpRequest, organization_id: UUID, ticket_id: UUID) -> HttpResponse:
    try:
        entry = PlatformSupportService().queue_entry(
            actor=person(request), organization_id=organization_id, ticket_id=ticket_id
        )
    except NotFound:
        raise Http404 from None
    form = MessageForm()
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action not in PLATFORM_ACTIONS:
            raise Http404
        form = MessageForm(request.POST)
        if form.is_valid():
            # One organization per request: the answer redirects, and the next request reads it.
            _act(request, organization_id, ticket_id, action, form)
            return redirect(_ticket_url(organization_id, ticket_id))
    elif request.method != "GET":
        raise Http404
    return _render_ticket(request, entry, organization_id, ticket_id, form)


def _act(request: HttpRequest, organization_id: UUID, ticket_id: UUID, action: str, form: MessageForm) -> None:
    service = SupportService()
    data = form.cleaned_data
    try:
        with as_platform(person(request), organization_id):
            method = service.reply if action == "reply" else service.resolve
            method(
                actor=person(request),
                ticket_id=ticket_id,
                body=data["body"],
                expected_revision=data["expected_revision"],
            )
    except (NotFound, Forbidden):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, " ".join(problem for problems in error.errors.values() for problem in problems))
        return
    except Conflict as error:
        messages.error(request, str(error.detail))
        return
    messages.success(request, str(ACTION_LABELS[action].done))


def _render_ticket(
    request: HttpRequest, entry: Any, organization_id: UUID, ticket_id: UUID, form: MessageForm
) -> HttpResponse:
    service = SupportService()
    try:
        with as_platform(person(request), organization_id):
            found = service.ticket(actor=person(request), ticket_id=ticket_id)
            history = service.messages(actor=person(request), ticket_id=ticket_id)
            entries = conversation(found, history)
    except (NotFound, Forbidden):
        raise Http404 from None
    form.initial.setdefault("expected_revision", found.revision)
    url = _ticket_url(organization_id, ticket_id)
    actions = [item for item in found.actions if item in PLATFORM_ACTIONS]
    return render(
        request,
        "skeleton_support/platform_ticket.html",
        {
            "platform_section": "apps",
            "entry": entry,
            "ticket": found,
            "conversation": entries,
            "status": found.status,
            "organization_url": reverse("platform:organization", args=(organization_id,)),
            "form": form,
            "actions": action_buttons(actions, lambda _name: url),
            "queue_url": _base(),
        },
    )
