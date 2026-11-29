"""Operations declared by views and the ``/api/v1/`` routes of the URL tree (#178, #929)."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from skeleton.common.schema import (
    INTEGER,
    UUID,
    Schema,
    SchemaSource,
)

from .openapi_audience import (
    Audience,
)

# --- Operations declared by views ----------------------------------------------------------


@dataclass(frozen=True)
class Operation:
    """One documented operation of a view.

    ``response`` and ``request`` are JSON Schemas, or callables returning one (evaluated when the
    schema is built, so they may read ``_meta``). ``response=None`` means no body (``204``).
    ``paginated`` wraps ``response`` as the items of a page; ``etag`` documents the ``ETag``
    header; ``if_match`` the required ``If-Match`` with the ``412``/``428`` answers.
    ``capability`` (or :data:`ORGANIZATION_ADMIN`) and ``scope`` (a named token scope) hide the
    operation from an actor that lacks them. ``detail`` restricts it to routes with (``True``) or
    without (``False``) the view's ``openapi_detail`` parameter.
    """

    summary: str
    response: SchemaSource = None
    status: int | str = 200
    request: SchemaSource = None
    request_required: bool = True
    paginated: bool = False
    page_extra: Mapping[str, Schema] = field(default_factory=dict)
    etag: bool = False
    if_match: bool = False
    if_match_optional: bool = False
    detail: bool | None = None
    query: tuple[tuple[str, Schema, str], ...] = ()
    multipart: bool = False
    capability: str | None = None
    scope: str | None = None
    description: str = ""
    extra_responses: Mapping[str, str] = field(default_factory=dict)


def _resolve(source: SchemaSource) -> Schema | None:
    return source() if callable(source) else source


# --- Routes -------------------------------------------------------------------------------

_PARAMETER = re.compile(r"<(?:(?P<converter>[^>:]+):)?(?P<name>\w+)>")
_CONVERTERS: dict[str, Schema] = {"uuid": UUID, "int": INTEGER}
API_PREFIX = "api/v1/"


@dataclass(frozen=True)
class Route:
    """One ``/api/v1/`` URL pattern: its OpenAPI path, parameters and view class."""

    path: str
    parameters: Mapping[str, str]
    view: type
    application: str | None


def api_routes(urlconf: str | None = None, *, portal: bool = False) -> tuple[Route, ...]:
    """Every ``/api/v1/`` URL pattern of the URL tree, in resolution order.

    The portal of external people (``/api/v1/portal/``, #533) is a separate surface: its routes
    never enter the members' schema, and ``portal=True`` lists only them.
    """
    from django.urls import get_resolver
    from django.urls.resolvers import RoutePattern, URLResolver

    from skeleton.system.app_registry import all_apps

    api_apps = tuple(manifest.app_label for manifest in all_apps() if manifest.api_urls)
    found: list[Route] = []

    def walk(patterns: Any, prefix: str) -> None:
        for pattern in patterns:
            if not isinstance(pattern.pattern, RoutePattern):
                continue  # Regex routes are not part of the API.
            route = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                if API_PREFIX.startswith(route) or route.startswith(API_PREFIX) or not route:
                    walk(pattern.url_patterns, route)
                continue
            if not route.startswith(API_PREFIX):
                continue
            if route.startswith(f"{API_PREFIX}portal/") != portal:
                continue
            callback = pattern.callback
            view = getattr(callback, "view_class", None) or getattr(callback, "cls", None)
            if view is None:
                continue
            application = next(
                (
                    label
                    for label in api_apps
                    if route.startswith(f"{API_PREFIX}o/<uuid:organization_id>/apps/{label}/")
                ),
                None,
            )
            parameters = {match["name"]: match["converter"] or "str" for match in _PARAMETER.finditer(route)}
            found.append(Route("/" + _PARAMETER.sub(r"{\g<name>}", route), parameters, view, application))

    walk(get_resolver(urlconf).url_patterns, "")
    return tuple(found)


Expanded = tuple[str, str, Operation]  # (path, method, operation)


def _view_operations(route: Route, audience: Audience) -> Iterator[Expanded]:
    document = getattr(route.view, "openapi", None)
    if hasattr(document, "expand"):
        yield from document.expand(route, audience)
        return
    if isinstance(document, Mapping):
        detail = getattr(route.view, "openapi_detail", "sysid") in route.parameters
        for method, declared in document.items():
            for operation in declared if isinstance(declared, tuple) else (declared,):
                if operation.detail is None or operation.detail == detail:
                    yield route.path, method.upper(), operation
        return
    for method in getattr(route.view, "http_method_names", ()):
        if method not in {"head", "options"} and hasattr(route.view, method):
            yield route.path, method.upper(), Operation(summary=f"{route.view.__name__}.{method}", status="2XX")
