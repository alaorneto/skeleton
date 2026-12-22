"""The routes that load deferred dashboard widgets and slot panels (#1166).

The page draws only the frame and a deferred region; these routes run the widget's or the
contribution's ``context`` in a request of their own, so a slow app never delays the page. Each
one is a tenant page (login, the organization of the route, never ``system_context``) and checks
everything again: the name exists, it is deferred, the owner app is effective and the person
passes the gate (``visible_widgets`` / ``visible_contributions``). A name that does not exist and
one the person may not see answer the same 404. The slot route takes nothing but the organization,
the slot, the contribution and the subject's ``sysid`` values, by exactly the slot's subject names.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.http import Http404, QueryDict
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import SafeString
from django.views.decorators.http import require_safe

from skeleton.system.dashboard_widgets import DASHBOARD_SLOT, get_dashboard_widget, visible_widgets
from skeleton.system.slots import Slot, get_contribution, get_slot, visible_contributions

from .fragments import render_fragment
from .views import tenant_page

__all__ = ["dashboard_widget", "slot_panel"]

TEMPLATE = "skeleton/web/components/html-fragment.html"


def _options() -> Any:
    from dataclasses import replace

    from .slots import SLOT_PANELS

    return replace(SLOT_PANELS, refusal_is_404=True, source="web:slot-panel")


DEFERRED_PANELS = _options()


@tenant_page()
@require_safe
def dashboard_widget(request: Any, organization_id: UUID, name: str) -> Any:
    """``/o/<org>/dashboard/widgets/<name>/``: one deferred widget of the dashboard, with its neutral box."""
    from .widgets import render_region_widget, render_widget

    widget = get_dashboard_widget(name)
    if widget is None or widget.deferred is not True or request.GET:
        raise Http404
    if name not in {item.name for item in visible_widgets(request.user)}:
        raise Http404  # App off or gate not passed: the same answer as an unknown name.
    if widget.region:  # Its place in the home is already drawn: "nothing now" is one line there.
        html = render_region_widget(request, widget) or render_to_string("skeleton/web/components/nothing-pending.html")
    else:
        html = render_widget(request, widget)
    return render_fragment(
        request,
        TEMPLATE,
        {"html": html},
        title=widget.label,
        back_url=reverse("web:dashboard", kwargs={"organization_id": organization_id}),
    )


def _subject(slot: Slot, query: QueryDict) -> dict[str, UUID]:
    """The subject from the query: exactly the slot's names, one ``UUID`` each; 404 otherwise."""
    if set(query) != set(slot.subject):
        raise Http404
    values = {}
    for name in slot.subject:
        given = query.getlist(name)
        if len(given) != 1:
            raise Http404
        try:
            values[name] = UUID(given[0])
        except ValueError:
            raise Http404 from None
    return values


@tenant_page()
@require_safe
def slot_panel(request: Any, organization_id: UUID, slot: str, name: str) -> Any:
    """``/o/<org>/slots/<slot>/<name>/?<subject>``: one deferred panel of a slot, or nothing when hidden."""
    from .slots import panel_html

    declared = get_slot(slot)
    contribution = get_contribution(name)
    if (
        declared is None
        or declared.name == DASHBOARD_SLOT.name  # Widgets load through their own route.
        or declared.kind != "panel"
        or declared.audience != "member"
        or contribution is None
        or contribution.slot != declared.name
        or contribution.deferred is not True
    ):
        raise Http404
    subject = _subject(declared, request.GET)
    if contribution not in visible_contributions(declared.name, user=request.user, subject=subject):
        raise Http404
    # A refusal of the contributing app answers like an unknown name; None from context is "nothing now".
    html = panel_html(request, declared, contribution, subject, options=DEFERRED_PANELS)
    return render_fragment(
        request,
        TEMPLATE,
        {"html": html if html is not None else SafeString("")},  # Empty: site.js hides the frame.
        title=contribution.label,
    )
