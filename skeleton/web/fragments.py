"""Deferred regions of a page (#1162): the page opens at once, slow parts arrive afterwards.

A page draws ``{% deferred_region "<route name>" %}`` (``skeleton_deferred`` tags): a placeholder
with "Carregando…" that ``site.js`` replaces with the answer of that route. The route is an
ordinary view with the same guards as its page (authentication, context, permission); it answers
with :func:`render_fragment`:

- asked by ``site.js`` (header ``X-Skeleton-Fragment: 1``): only the HTML of the region, never
  stored by a shared cache, marked with the same header so the script knows it is a fragment;
- opened as a link (the ``<noscript>`` way, without JavaScript): the same HTML inside the shell,
  in ``fragment_base`` (the page's own base template) under ``fragment_title``.

A fragment never trusts the page that asked for it: it is a request of its own and checks
everything again. The route comes from a name reversed on the server, never from the client.

A long operation the person started (#1163) is followed the same way: the page draws
``{% operation_status "<status route>" %}`` and ``site.js`` asks that route, at growing intervals
(1 s up to 5 s), for :func:`operation_status_response`: the closed JSON ``{state, message,
next_url}``. ``message`` is plain text already translated here (the script only sets
``textContent``); ``next_url`` is only ever a local path, where the page goes when the operation
ends. The status route has the same guards as the operation it reports.

Code that already reversed the route on the server (a dashboard widget or a slot panel, #1166)
draws the same placeholder with :func:`deferred_region_html`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.functional import Promise
from django.utils.safestring import SafeString

FRAGMENT_HEADER = "X-Skeleton-Fragment"
OPERATION_STATES = frozenset({"pending", "running", "done", "failed"})
MAX_MESSAGE = 500
DEFAULT_BASE = "skeleton/web/base.html"
PAGE_TEMPLATE = "skeleton/web/fragment-page.html"
REGION_TEMPLATE = "skeleton/web/components/deferred-region.html"
DEFAULT_TIMEOUT = 15
MAX_TIMEOUT = 120
MIN_REFRESH = 5


def deferred_region_html(
    url: str,
    *,
    request: HttpRequest | None = None,
    label: Any = None,
    title: Any = None,
    timeout: int = DEFAULT_TIMEOUT,
    refresh: int | None = None,
) -> SafeString:
    """The placeholder of a region that ``site.js`` fills from ``url``, a local path the server reversed.

    The same block as ``{% deferred_region %}``: ``label`` while it loads, ``title`` for the link
    without JavaScript, ``timeout`` and ``refresh`` in seconds. ``ValueError`` for a URL that is not
    a local path or an option out of range: a programming error of the page, never client input.
    ``request`` is accepted and not used: the block needs nothing of it, and rendering with it would
    run every context processor of the shell again, with their queries, for each region (#1333).
    """
    if local_path(url) is None:
        raise ValueError("deferred_region_html takes a local path reversed on the server.")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError(f"timeout must be between 1 and {MAX_TIMEOUT} seconds.")
    if refresh is not None and (
        isinstance(refresh, bool) or not isinstance(refresh, int) or not MIN_REFRESH <= refresh <= 24 * 3600
    ):
        raise ValueError(f"refresh must be at least {MIN_REFRESH} seconds.")
    return SafeString(
        render_to_string(
            REGION_TEMPLATE,
            {
                "url": url,
                "label": label,
                "title": title,
                "timeout_ms": timeout * 1000,
                "refresh_ms": refresh * 1000 if refresh else None,
            },
        )
    )


def is_fragment_request(request: HttpRequest) -> bool:
    """True when ``site.js`` asked for the region alone."""
    return request.headers.get(FRAGMENT_HEADER) == "1"


def render_fragment(
    request: HttpRequest,
    template_name: str,
    context: Mapping[str, Any] | None = None,
    *,
    title: str,
    base_template: str = DEFAULT_BASE,
    back_url: str | None = None,
    status: int = 200,
) -> HttpResponse:
    """The region alone for ``site.js``, or the region inside the shell for a plain visit."""
    values = dict(context or {})
    fragment = is_fragment_request(request)
    if fragment:
        response = render(request, template_name, values, status=status)
        response[FRAGMENT_HEADER] = "1"
    else:
        values.update(
            fragment_template=template_name,
            fragment_title=title,
            fragment_base=base_template,
            fragment_back=back_url,
        )
        response = render(request, PAGE_TEMPLATE, values, status=status)
    mark_private(response)
    return response


def mark_private(response: HttpResponse) -> HttpResponse:
    """A fragment belongs to one person: never kept by a shared cache, varies with the header."""
    patch_cache_control(response, private=True, no_store=True)
    patch_vary_headers(response, (FRAGMENT_HEADER, "Cookie"))
    return response


def local_path(value: object) -> str | None:
    """``value`` when it is a path of this site (``/…``), never a URL to another host."""
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//") or len(value) > 2048:
        return None
    if "\\" in value or any(ord(character) < 32 or ord(character) == 127 for character in value):
        return None
    return value


def operation_status_response(state: str, message: str = "", next_url: str | None = None) -> JsonResponse:
    """The state of a long operation for ``{% operation_status %}`` (#1163).

    ``state`` is ``pending``, ``running``, ``done`` or ``failed``; ``message`` is plain text for the
    person, never a code; ``next_url`` is the local path to open when the operation ends (``None``
    reloads the page). Anything else is a programming error and raises ``ValueError``.
    """
    if state not in OPERATION_STATES:
        raise ValueError(f"Unknown operation state: {state!r}.")
    if isinstance(message, Promise):
        message = str(message)  # A lazy translation, in the language of this request.
    if not isinstance(message, str):
        raise ValueError("The message of an operation status is plain text.")
    if next_url is not None and local_path(next_url) is None:
        raise ValueError("next_url must be a local path.")
    response = JsonResponse({"state": state, "message": message[:MAX_MESSAGE], "next_url": next_url})
    return mark_private(response)
