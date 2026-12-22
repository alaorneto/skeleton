"""``{% organization_menu as menu %}``: the organization's rail with the numbers of pending work (#1483)."""

from __future__ import annotations

from typing import Any

from django import template

from skeleton.web.navigation import organization_menu as build_menu

register = template.Library()


@register.simple_tag(takes_context=True)
def organization_menu(context: Any) -> dict[str, Any]:
    organization_id = context.get("organization_id")
    request = context.get("request")
    if organization_id is None or request is None:
        return {"top": [], "groups": []}
    return build_menu(
        request,
        organization_id,
        list(context.get("application_navigation") or ()),
        tasks_open=context.get("flow_tasks_here") or 0,
    )
