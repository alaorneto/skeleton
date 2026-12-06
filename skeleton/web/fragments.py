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
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control, patch_vary_headers

FRAGMENT_HEADER = "X-Skeleton-Fragment"
DEFAULT_BASE = "skeleton/web/base.html"
PAGE_TEMPLATE = "skeleton/web/fragment-page.html"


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
