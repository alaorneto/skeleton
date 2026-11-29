"""The bounded label of a request: the URL pattern that resolved, never the path (#175, #1014).

Metrics (``skeleton_http_request_duration_seconds``) and the ``http.request`` log share this
label, so a slow route found in one can be looked up in the other.
"""

from __future__ import annotations

from typing import Any

UNRESOLVED_ROUTE = "unresolved"
# Fixed label of a request refused by an organization host (#482): never the host, slug or sysid.
SITE_REFUSED_ROUTE = "organization-site-refused"
MAINTENANCE_ROUTE = "maintenance"
# Probes answer before URL resolution; they keep a fixed label of their own.
PROBE_ROUTES = {"/health/live/": "health/live/", "/health/ready/": "health/ready/"}
MAX_ROUTE_LENGTH = 200


def route_label(request: Any) -> str:
    """The URL pattern that resolved, never the path: ``orgs/<uuid:organization>/`` not its value."""
    if request.path_info in PROBE_ROUTES:
        return PROBE_ROUTES[request.path_info]
    if getattr(request, "skeleton_site_refused", False):
        return SITE_REFUSED_ROUTE
    if getattr(request, "skeleton_maintenance_response", False):
        return MAINTENANCE_ROUTE  # Both maintenance modes (#446): one label, never the path.
    match = getattr(request, "resolver_match", None)
    if match is None:
        # A middleware (tenant, maintenance) answered before URL resolution: resolve the pattern here.
        from django.urls import Resolver404, resolve

        try:
            match = resolve(request.path_info, getattr(request, "urlconf", None))
        except Resolver404:
            return UNRESOLVED_ROUTE
    route = getattr(match, "route", None)
    return str(route)[:MAX_ROUTE_LENGTH] if route else UNRESOLVED_ROUTE
