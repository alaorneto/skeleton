"""Inbox pages and the session API; work without JavaScript (plain forms with CSRF)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.http import require_POST
from rest_framework.response import Response

from skeleton.access.policies import require_credential_scope
from skeleton.api.errors import BoundaryError
from skeleton.api.openapi import BOOLEAN, INTEGER, OBJECT, UUID, Operation, array, obj, string
from skeleton.api.views import SessionAPI, TenantAPI, request_fields
from skeleton.tenancy.aggregate import aggregate_route
from skeleton.tenancy.context import memberships_for_user
from skeleton.tenancy.routing import site_organization_id
from skeleton.web.undo import undo_message
from skeleton.web.views import pagination, tenant_page

from . import inbox
from .scopes import INBOX_READ, INBOX_WRITE


def _back(request, organization_id):
    if request.POST.get("from") == "global":
        return redirect("notifications:global")
    return redirect("notifications:organization", organization_id=organization_id)


def _chips(archived):
    """Inbox or archived: the only place that switches between them."""
    return [
        {"label": gettext("Caixa de entrada"), "url": "?", "current": not archived},
        {"label": gettext("Arquivadas"), "url": "?archived=1", "current": archived},
    ]


def _render_inbox(request, *, organization_id=None):
    archived = request.GET.get("archived") == "1"
    filters = {"archived": "1"} if archived else {}
    rows = pagination(request, inbox.inbox_queryset(request.user, only_archived=archived), validated_filters=filters)
    rows.object_list = [inbox.row_data(row) for row in rows]
    # On an organization's own address, or inside one, every row is of that organization.
    with_organization = organization_id is None and site_organization_id() is None
    if with_organization and rows.object_list:
        names = {row["organization_id"]: row["organization_name"] for row in memberships_for_user(request.user)}
        for row in rows.object_list:
            row["organization_name"] = names.get(row["organization_id"], "")
    return render(
        request,
        "skeleton/notifications/inbox.html",
        {
            "title": gettext("Notificações"),
            "rows": rows,
            "organization_id": organization_id,
            "scope": "organization" if organization_id else "global",
            "archived": archived,
            "chips": _chips(archived),
            "with_organization": with_organization,
            "columns": 5 if with_organization else 4,
        },
    )


@login_required
def global_inbox(request):
    return _render_inbox(request)


@tenant_page()
def organization_inbox(request, organization_id):
    return _render_inbox(request, organization_id=organization_id)


@tenant_page()
@require_POST
@transaction.atomic
def change(request, organization_id, sysid, action):
    if action == "read":
        inbox.mark_read(request.user, [sysid])
    elif action == "unread":
        inbox.mark_read(request.user, [sysid], read=False)
    elif action == "archive":
        inbox.archive(request.user, [sysid])
        undo_message(
            request,
            gettext("Notificação arquivada."),
            reverse(
                "notifications:change",
                kwargs={"organization_id": organization_id, "sysid": sysid, "action": "unarchive"},
            ),
            fields={"from": "global"} if request.POST.get("from") == "global" else None,
        )
    elif action == "unarchive":
        inbox.unarchive(request.user, [sysid])
        messages.success(request, gettext("A notificação voltou para a caixa de entrada."))
    else:
        raise Http404
    return _back(request, organization_id)


@tenant_page()
@require_POST
@transaction.atomic
def read_all(request, organization_id):
    inbox.mark_all_read(request.user)
    return _back(request, organization_id)


@aggregate_route
@login_required
@require_POST
def read_all_everywhere(request):
    """The person's own rows, one transaction per organization (#1484)."""
    inbox.mark_all_read_everywhere(request.user, request_id=request.request_id)
    return redirect("notifications:global")


def _safe_local_redirect(url: str | None, organization_id):
    if url is None:
        return None
    if not url_has_allowed_host_and_scheme(url, allowed_hosts=set()) or url.startswith("//") or "\\" in url:
        return reverse("notifications:organization", kwargs={"organization_id": organization_id})
    return url


@tenant_page()
@transaction.atomic
def open_notification(request, organization_id, sysid):
    url = _safe_local_redirect(inbox.open_target(request.user, sysid), organization_id)
    if url is not None:
        return redirect(url)
    # Lost access or removed target: a generic page that reveals no title or snapshot.
    return render(
        request,
        "skeleton/notifications/unavailable.html",
        {"title": gettext("Conteúdo indisponível"), "organization_id": organization_id},
    )


@tenant_page()
@transaction.atomic
def open_item(request, organization_id, notification_id):
    """The ``{link}`` of a notification's text (#806): re-authorizes the person on every click."""
    url = _safe_local_redirect(inbox.open_item(request.user, notification_id), organization_id)
    if url is not None:
        return redirect(url)
    return render(
        request,
        "skeleton/notifications/unavailable.html",
        {"title": gettext("Conteúdo indisponível"), "organization_id": organization_id},
    )


def _inbox_row():
    from skeleton.api.openapi import model_fields

    from .models import NotificationRecipient

    return model_fields(
        NotificationRecipient,
        {
            "sysid": "sysid",
            "organization_id": "organization",
            "type_code": "type_code",
            "count": "count",
            "created_at": "created_at",
            "updated_at": "updated_at",
        },
        label=string(),
        title=string(),
        text=string(),
        snapshot=OBJECT,
        payload=OBJECT,
        read=BOOLEAN,
        archived=BOOLEAN,
    )


def _api_row(row) -> dict:
    """The REST shape of an inbox row: the rendered body is ``text`` (#783)."""
    data = inbox.row_data(row)
    data["text"] = data.pop("body")
    return data


class InboxAPI(SessionAPI):
    # Native clients read the person's own inbox with a token (#605).
    token_methods = ("GET",)
    openapi = {
        "GET": Operation(
            "Caixa de notificações do ator, de todas as organizações",
            _inbox_row,
            paginated=True,
            page_extra={"unread": INTEGER},
            query=(("archived", string(enum=["0", "1"]), "1 inclui as arquivadas."),),
            scope=INBOX_READ,
        )
    }

    def get(self, request):
        from skeleton.api.views import page

        require_credential_scope(INBOX_READ)

        if set(request.query_params) - {"page", "page_size", "archived"}:
            raise BoundaryError("invalid_filter", gettext("Filtro não permitido."))
        archived = request.query_params.get("archived", "0")
        if archived not in {"0", "1"}:
            raise BoundaryError("invalid_filter", gettext("Filtro inválido."))
        response = page(inbox.inbox_queryset(request.user, include_archived=archived == "1"), request, _api_row)
        response.data["unread"] = inbox.unread_count(request.user)
        return response


class InboxActionAPI(TenantAPI):
    # Marking as read is this POST; a token may do it on the person's own rows (#605).
    token_methods = ("POST",)
    ACTIONS = {"read", "unread", "archive", "read_all"}
    openapi = {
        "POST": Operation(
            "Marca como lidas, não lidas ou arquivadas",
            obj({"changed": INTEGER, "unread": INTEGER}),
            request=obj(
                {"action": string(enum=sorted(ACTIONS)), "ids": {**array(UUID), "minItems": 1, "maxItems": 100}},
                required=("action",),
            ),
            scope=INBOX_WRITE,
        )
    }

    @transaction.atomic
    def post(self, request, organization_id):
        require_credential_scope(INBOX_WRITE)
        data = request_fields(request)
        action = data.get("action")
        if action not in self.ACTIONS or set(data) - {"action", "ids"}:
            raise BoundaryError("invalid_request", gettext("Informe action e ids."))
        if action == "read_all":
            changed = inbox.mark_all_read(request.user)
        else:
            ids = data.get("ids")
            if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
                raise BoundaryError("invalid_request", gettext("Informe de 1 a 100 ids."))
            if action == "archive":
                changed = inbox.archive(request.user, ids)
            else:
                changed = inbox.mark_read(request.user, ids, read=action == "read")
        return Response({"changed": changed, "unread": inbox.unread_count(request.user)})


def inbox_url(organization_id=None):
    if organization_id is None:
        return reverse("notifications:global")
    return reverse("notifications:organization", kwargs={"organization_id": organization_id})
