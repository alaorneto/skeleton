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

``{% operation_status %}`` (#1163) follows a long operation the person started:

    {% operation_status "platform:updates-preview-status" plan_id message=preparing %}

It draws the "em andamento" box with ``message`` and ``site.js`` asks the status route (an
``operation_status_response``) at growing intervals, writing each new message in place, until the
operation ends: then it opens ``next_url`` or reloads the page. ``maintenance`` is what the box says
while the site itself answers 503 in maintenance (#1492): an operation that stops the site is still
going on, so the box waits for it instead of giving up. Without JavaScript, the page keeps
its ``<noscript>`` refresh and the box offers a link to reload it.
"""

from __future__ import annotations

from typing import Any

from django import template
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.safestring import SafeString

from skeleton.web.fragments import DEFAULT_TIMEOUT, MAX_TIMEOUT, MIN_REFRESH, deferred_region_html

register = template.Library()

OPTIONS = frozenset({"label", "title", "timeout", "refresh"})


def _reverse(tag: str, route: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    if not isinstance(route, str) or not route or "/" in route:
        raise template.TemplateSyntaxError(f"{tag}: give a route name, never a URL.")
    try:
        return reverse(route, args=args or None, kwargs=kwargs or None)
    except NoReverseMatch:
        raise template.TemplateSyntaxError(f"{tag}: unknown route {route!r}.") from None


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
    url = _reverse("deferred_region", route, args, kwargs)
    timeout = _seconds(options.get("timeout", DEFAULT_TIMEOUT), name="timeout", minimum=1, maximum=MAX_TIMEOUT)
    refresh = options.get("refresh")
    if refresh is not None:
        refresh = _seconds(refresh, name="refresh", minimum=MIN_REFRESH, maximum=24 * 3600)
    return deferred_region_html(
        url,
        request=context.get("request"),
        label=options.get("label"),
        title=options.get("title"),
        timeout=timeout,
        refresh=refresh,
    )


@register.simple_tag(takes_context=True)
def operation_status(context: template.Context, route: str, *args: Any, **kwargs: Any) -> SafeString:
    """The box that follows a long operation through its status route (#1163)."""
    message = kwargs.pop("message", None)
    maintenance = kwargs.pop("maintenance", None)
    url = _reverse("operation_status", route, args, kwargs)
    request = context.get("request")
    return render_to_string(
        "skeleton/web/components/operation-status.html",
        {
            "url": url,
            "message": message,
            "maintenance": maintenance,
            "page_url": request.get_full_path() if request is not None else "",
        },
        request=request,
    )
