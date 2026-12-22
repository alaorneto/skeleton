"""``{% platform_navigation as nav %}``: the areas of the trilho of /platform/ and the tabs of the current area (#1277)."""

from __future__ import annotations

from typing import Any

from django import template

from skeleton.web.platform.areas import navigation

register = template.Library()


@register.simple_tag(takes_context=True)
def platform_navigation(context: Any) -> dict[str, Any]:
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    notice = context.get("platform_update_notice") or {}
    mode = notice.get("mode") if hasattr(notice, "get") else getattr(notice, "mode", None)

    def fact(name: str) -> Any:
        return notice.get(name) if hasattr(notice, "get") else getattr(notice, name, None)

    unread = context.get("platform_unread")  # Lazy: counted only when the rail is drawn.
    facts = {
        "unread": unread + 0 if unread else 0,
        "core_update": int(bool(mode == "agent" and fact("core") or mode == "informative")),
        "apps_update": int(fact("apps") or 0) if mode == "agent" else 0,
    }
    result = navigation(
        admin=bool(context.get("platform_admin")),
        capabilities=context.get("platform_capabilities") or (),
        section=str(context.get("platform_section") or ""),
        url_name=getattr(match, "url_name", "") or "",
        facts=facts,
    )
    support = context.get("platform_support_screen")
    if support:  # The tickets of the support channel (#1483) stand with the notices, not among the apps.
        result["top"].append(dict(support))
    return result
