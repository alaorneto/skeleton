"""The fixed routes of the help center (#1278): ``/o/<org>/help/`` and ``/platform/help/``.

The help center is an app (``skeleton.system.help.register_help_center``); the core never imports
it. Here the core mounts the URL modules the center named, cloned with a guard around each view:

- in an organization: login, the tenant context, the owner app effective there (else 404, as
  for any app route) and the administrative MFA gate;
- on the platform: ``platform_page`` for whoever holds a platform role, in the global context.

No center registered means no route: both prefixes answer 404.
"""

from __future__ import annotations

from functools import wraps
from typing import Any

from django.http import Http404
from django.urls import include, path
from django.urls.resolvers import URLPattern, URLResolver

from skeleton.tenancy.routing import ORG

# The query parameter of the page the person came from: a route name, never an address.
ORIGIN_PARAMETER = "from"


def center_effective(center: Any) -> bool:
    """Whether the center's app is effective in the organization of the context (False outside one)."""
    from skeleton.system.applications import application_states
    from skeleton.tenancy.context import current_context

    if center is None or current_context().organization_id is None:
        return False
    state = application_states().get(center.owner_app)
    return bool(state and state.get("effective"))


def _clone(patterns: list[Any], protect: Any) -> list[Any]:
    result: list[Any] = []
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            result.append(
                URLResolver(
                    pattern.pattern,
                    _clone(pattern.url_patterns, protect),
                    default_kwargs=pattern.default_kwargs,
                    app_name=pattern.app_name,
                    namespace=pattern.namespace,
                )
            )
        elif isinstance(pattern, URLPattern):
            result.append(
                URLPattern(
                    pattern.pattern, protect(pattern.callback), default_args=pattern.default_args, name=pattern.name
                )
            )
        else:
            raise TypeError("Unsupported help center URL declaration.")
    return result


def _organization_guard(center: Any) -> Any:
    def protect(callback: Any) -> Any:
        @wraps(callback)
        def guarded(request: Any, *args: Any, **kwargs: Any) -> Any:
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if not center_effective(center):
                raise Http404
            from skeleton.web.app_routing import _administrative_mfa_missing

            if _administrative_mfa_missing(request.user):
                from django.shortcuts import redirect

                return redirect("mfa_index")
            return callback(request, *args, **kwargs)

        return guarded

    return protect


def _platform_guard(callback: Any) -> Any:
    from skeleton.web.platform.guards import platform_page

    return platform_page(any_role=True)(callback)


def _patterns(module_name: str) -> list[Any]:
    module, _app_name, _namespace = include(module_name)
    return list(module.urlpatterns if hasattr(module, "urlpatterns") else module)


def organization_help_urlpatterns() -> list[Any]:
    """``/o/<org>/help/…`` (namespace ``help``) when a center is registered."""
    from skeleton.system.help import help_center

    center = help_center()
    if center is None or not center.urls:
        return []
    guarded = _clone(_patterns(center.urls), _organization_guard(center))
    return [path(f"{ORG}help/", include((guarded, "help"), namespace="help"))]


def platform_help_urlpatterns() -> list[Any]:
    """``/platform/help/…`` (namespace ``platform:help``) when the center serves the platform."""
    from skeleton.system.help import help_center

    center = help_center()
    if center is None or not center.platform_urls:
        return []
    guarded = _clone(_patterns(center.platform_urls), _platform_guard)
    return [path("help/", include((guarded, "help"), namespace="help"))]


def origin_route(request: Any, catalog: Any) -> str:
    """The route key of the page the person came from, when the catalog knows it; else ``""``.

    Only a known route name passes: never an address, so the parameter cannot redirect anywhere.
    """
    value = request.GET.get(ORIGIN_PARAMETER, "")
    return value if isinstance(value, str) and value in catalog.route_keys else ""


def help_link(request: Any, *, organization_id: Any = None, platform: bool = False) -> str:
    """The header's Ajuda URL for this page, with the origin when the catalog explains the page."""
    from urllib.parse import urlencode

    from django.urls import NoReverseMatch, reverse

    from skeleton.system.help import help_catalog

    try:
        url = (
            reverse("platform:help:home")
            if platform
            else reverse("help:home", kwargs={"organization_id": organization_id})
        )
    except NoReverseMatch:
        return ""
    match = getattr(request, "resolver_match", None)
    view_name = match.view_name if match is not None else ""
    if view_name and view_name in help_catalog().route_keys:
        url += "?" + urlencode({ORIGIN_PARAMETER: view_name})
    return url
