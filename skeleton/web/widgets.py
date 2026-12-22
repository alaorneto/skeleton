"""Rendering of the dashboard widgets that apps register (#620), as panels of ``skeleton.dashboard`` (#1055).

Only widgets that ``visible_widgets`` returned reach here. Each one runs as its contribution to
the core's panel slot (``skeleton.web.slots.panel_html``): ``context`` runs in the request's
tenant context, inside a savepoint, and whatever the app raises becomes the neutral box "Este
quadro não está disponível agora.", never a 500 and never a detail. An unexpected error is logged
as ``dashboard.widget_failed`` with ``log_internal_error`` (class and sanitized stack only); a
refusal of the app's service API (not found, forbidden, unavailable) is not an internal error, is
not logged and also shows the box. The frame around it (card and title) is the dashboard's
``widget`` block.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from django.template.loader import render_to_string
from django.utils.safestring import SafeString

from skeleton.system.dashboard_widgets import DASHBOARD_SLOT, DashboardWidget, widget_contribution
from skeleton.tenancy.context import current_context

from .slots import PanelOptions, panel_html

__all__ = ["DASHBOARD_PANELS", "UNAVAILABLE_TEMPLATE", "render_region_widget", "render_widget"]

UNAVAILABLE_TEMPLATE = "skeleton/web/pages/widget-unavailable.html"
DASHBOARD_PANELS = PanelOptions(
    unavailable_template=UNAVAILABLE_TEMPLATE,
    refusal_shows_box=True,
    failed_event="dashboard.widget_failed",
    source="web:dashboard",
)


_REGION_PANELS = replace(DASHBOARD_PANELS, refusal_shows_box=False)


def render_region_widget(request: Any, widget: DashboardWidget) -> SafeString | None:
    """A widget of a region of the home (#1483): ``None`` when it has nothing for the person or refuses them."""
    subject = {"organization_id": current_context().organization_id}
    return panel_html(
        request, DASHBOARD_SLOT, widget_contribution(widget), subject, options=_REGION_PANELS, extra={"widget": widget}
    )


def render_widget(request: Any, widget: DashboardWidget) -> SafeString:
    """The HTML of ``widget.template`` with its ``context``, or the neutral box when anything fails.

    The template gets the app's mapping plus ``organization_id`` and ``widget`` (and the slot's
    ``slot`` and ``contribution``); no context processor runs (the page around it already has the
    shell). The organization comes from the tenant context, never from the client.
    """
    subject = {"organization_id": current_context().organization_id}
    html = panel_html(
        request,
        DASHBOARD_SLOT,
        widget_contribution(widget),
        subject,
        options=DASHBOARD_PANELS,
        extra={"widget": widget},
    )
    if html is None:  # A widget's context always returns a mapping (WidgetContext); kept for safety.
        html = SafeString(render_to_string(UNAVAILABLE_TEMPLATE, {"widget": widget}))
    return html
