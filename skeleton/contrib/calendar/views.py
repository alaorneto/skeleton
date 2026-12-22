"""The calendar's only screen: its settings in the organization settings area (#1111).

The calendar is a library: it has no member pages and no menu entry. The apps built on it show
calendars and events through ``CalendarService``. This screen (``administration.screens``,
``organization_admin_only``) is reached from Settings → Apps; the core checks ``apps.manage``
before the view runs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_POST, require_safe

from skeleton.service_api import Forbidden
from skeleton.web.views import tenant_page

if TYPE_CHECKING:
    from uuid import UUID

APP_LABEL = "skeleton_calendar"


@require_safe
@tenant_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    from skeleton.service_api.access import AccessService
    from skeleton.system.applications import application_state

    from .services import MEMBER_ACTIONS

    service, person = AccessService(), cast(Any, request.user)
    granted = service.member_table_access(actor=person, table_key="skeleton_calendar.calendar")
    return render(
        request,
        "skeleton_calendar/settings.html",
        {
            "organization_id": organization_id,
            "used_by": [application_state(label)["label"] for label in application_state(APP_LABEL)["used_by"]],
            # Everything the button gives is already there, or only part of it (an older grant).
            "members_have_access": set(MEMBER_ACTIONS) <= set(granted),
            "members_read": "read" in granted,
            "can_grant": "access.manage" in service.capabilities(actor=person),
        },
    )


@require_POST
@tenant_page()
@transaction.atomic
def member_access(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    from .services import grant_member_access

    try:
        granted = grant_member_access(actor=request.user)
    except Forbidden:
        raise Http404 from None
    messages.success(
        request,
        gettext("Calendário liberado para os membros.") if granted else gettext("Os membros já tinham acesso."),
    )
    return redirect("skeleton_calendar:settings", organization_id=organization_id)
