"""``{% deferred_region %}``: a part of the page that loads after it (#1162).

    {% load skeleton_deferred %}
    {% deferred_region "platform:updates-panel" label=_("Carregando o agente…") %}
    {% deferred_region "example_notes:summary" organization_id=organization.pk refresh=30 %}

The first argument is a route name, reversed here with the remaining keyword arguments: the region
never points at a URL written in the template or sent by the client. The other options:

- ``label``: what the placeholder says while it loads (default "Carregando…");
- ``title``: the name of the link that opens the region without JavaScript;
- ``timeout``: seconds before the load is given up (default 15);
- ``refresh``: seconds between reloads of a region already shown (default none).
"""

from __future__ import annotations

from typing import Any

from django import template
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.safestring import SafeString

register = template.Library()

DEFAULT_TIMEOUT = 15
MAX_TIMEOUT = 120
MIN_REFRESH = 5
OPTIONS = frozenset({"label", "title", "timeout", "refresh"})


def _seconds(value: Any, *, name: str, minimum: int, maximum: int) -> int:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        raise template.TemplateSyntaxError(f"deferred_region: {name} must be a whole number of seconds.") from None
    if not minimum <= seconds <= maximum:
        raise template.TemplateSyntaxError(f"deferred_region: {name} must be between {minimum} and {maximum}.")
    return seconds


@register.simple_tag(takes_context=True)
def deferred_region(context: template.Context, route: str, *args: Any, **kwargs: Any) -> SafeString:
    """The placeholder of a region whose content ``site.js`` fetches from ``route``."""
    options = {name: kwargs.pop(name) for name in OPTIONS & kwargs.keys()}
    if not isinstance(route, str) or not route or "/" in route:
        raise template.TemplateSyntaxError("deferred_region: give a route name, never a URL.")
    try:
        url = reverse(route, args=args or None, kwargs=kwargs or None)
    except NoReverseMatch:
        raise template.TemplateSyntaxError(f"deferred_region: unknown route {route!r}.") from None
    timeout = _seconds(options.get("timeout", DEFAULT_TIMEOUT), name="timeout", minimum=1, maximum=MAX_TIMEOUT)
    refresh = options.get("refresh")
    if refresh is not None:
        refresh = _seconds(refresh, name="refresh", minimum=MIN_REFRESH, maximum=24 * 3600)
    return render_to_string(
        "skeleton/web/components/deferred-region.html",
        {
            "url": url,
            "label": options.get("label"),
            "title": options.get("title"),
            "timeout_ms": timeout * 1000,
            "refresh_ms": refresh * 1000 if refresh else None,
        },
        request=context.get("request"),
    )
