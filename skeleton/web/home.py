"""The configurable internal home of an organization (#624): the published blocks or the default.

Only presentation. The core blocks read with the same authorized queries as their full screens
(``skeleton.flows.inbox`` for the person's tasks, ``skeleton.notifications.inbox`` for their
notifications), always in the request's tenant context and limited to five rows. A ``widget``
block shows only a widget that ``visible_widgets`` returns to this person; a widget of an app
turned off, or whose gate the person does not pass, simply disappears, and a widget that fails
becomes the neutral box (``skeleton.web.widgets``). A deferred widget (the default, #1166) is only
its frame and a deferred region here: its ``context`` runs in ``web:dashboard-widget``.

The widgets with a ``region`` (#1483) come by themselves for the people they are for: ``now`` on
top, ``main`` before the blocks and ``side`` beside them. When some app fills ``main`` for the
person, its content takes the place of the default blocks; blocks the administrator published stay.
"""

from __future__ import annotations

from typing import Any

from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext

__all__ = ["HOME_ROWS", "home_blocks", "home_regions", "render_home"]

HOME_ROWS = 5


def home_blocks(request: Any, organization_id: Any, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blocks ready for ``pages/blocks.html``: data of the core blocks and the widgets' HTML."""
    from skeleton.system.dashboard_widgets import visible_widgets

    from .widgets import render_widget

    kwargs = {"organization_id": organization_id}
    widgets: dict[str, Any] | None = None
    result = []
    for block in blocks:
        kind = block.get("type")
        if kind == "tasks":
            from skeleton.flows.inbox import organization_open_tasks

            rows = organization_open_tasks(request.user, organization_id, limit=HOME_ROWS)
            result.append({**block, "rows": rows, "url": reverse("flows:tasks", kwargs=kwargs)})
        elif kind == "notifications":
            from skeleton.notifications.inbox import unread_rows

            rows = unread_rows(request.user, limit=HOME_ROWS)
            result.append({**block, "rows": rows, "url": reverse("notifications:organization", kwargs=kwargs)})
        elif kind == "widget":
            if widgets is None:
                widgets = {widget.name: widget for widget in visible_widgets(request.user)}
            widget = widgets.get(block.get("name", ""))
            if widget is None or widget.region:
                continue  # App off or gate not passed: the box disappears, the page stays valid.
            if widget.deferred:
                html = _deferred(request, organization_id, widget)
            else:
                html = render_widget(request, widget)
            result.append({**block, "label": widget.label, "html": html})
        else:
            result.append(block)
    return result


def _deferred(request: Any, organization_id: Any, widget: Any) -> Any:
    from .fragments import deferred_region_html

    url = reverse("web:dashboard-widget", kwargs={"organization_id": organization_id, "name": widget.name})
    return deferred_region_html(url, request=request, label=gettext("Carregando…"), title=widget.label)


def home_regions(request: Any, organization_id: Any) -> dict[str, list[dict[str, Any]]]:
    """``{now, main, side}`` (#1483): the boxes the apps have for this person, each ``{name, label, html}``."""
    from skeleton.system.dashboard_widgets import HOME_REGIONS, visible_widgets

    from .widgets import render_region_widget

    regions: dict[str, list[dict[str, Any]]] = {region: [] for region in HOME_REGIONS}
    for widget in visible_widgets(request.user):
        if widget.region not in regions:
            continue
        html = _deferred(request, organization_id, widget) if widget.deferred else render_region_widget(request, widget)
        if html is not None:
            regions[widget.region].append({"name": widget.name, "label": widget.label, "html": html})
    return regions


def render_home(
    request: Any,
    organization_id: Any,
    document: dict[str, Any],
    *,
    organization: Any = None,
    default: bool = False,
    **extra: Any,
):
    """The internal home with ``document`` (the published page, the default or a preview).

    ``default`` says nobody published ``document``: its blocks give way to what an app shows in
    ``main`` to this person.
    """
    from skeleton.system.dashboard_widgets import home_heading

    if organization is None:
        from skeleton.service_api.organizations import OrganizationService

        organization = OrganizationService().current(actor=request.user)
    wizard_card = None
    if not extra.get("preview"):
        from .setup_wizard import setup_wizard_home_card

        wizard_card = setup_wizard_home_card(request.user, organization_id)
    regions = home_regions(request, organization_id)
    blocks = [] if default and regions["main"] else list(document.get("blocks", []))
    return render(
        request,
        "skeleton/web/dashboard.html",
        {
            "organization": organization,
            "organization_id": organization_id,
            "blocks": home_blocks(request, organization_id, blocks),
            "regions": regions,
            "heading": home_heading(request.user),
            "setup_wizard_card": wizard_card,
            **extra,
        },
    )
