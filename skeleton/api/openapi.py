"""OpenAPI 3.1 schema of ``/api/v1/`` (#178), generated from the code on every request.

Three sources, no hand-maintained document:

- the generic gateway (records, restore, access, references, attachments) comes from each
  exposed ``TableSpec``: ``read_fields`` and ``write_fields`` typed by ``_meta`` with
  :func:`skeleton.common.migration_operations.field_internal_type`. ``sensitive_fields`` never
  appear, not even by name, as properties, filters or reference pickers;
- the access administration (``DedicatedView``) comes from ``skeleton.access.resources.DEDICATED``;
- every other API view declares ``openapi``: a mapping of HTTP method to :class:`Operation`.
  Views that serve a collection and a detail route mark operations with ``detail``.

The routes are the real URL tree (``get_resolver``), so views outside ``skeleton/api/urls.py``
(notifications, apps, webhooks, tokens, app API URLs) are described where they are mounted.
A view under ``/api/v1/`` without ``openapi`` still appears, with an open body and
``x-skeleton-undocumented: true``.

``GET /api/v1/openapi.json`` (``OpenAPIView``) describes only what the actor reaches
(:func:`audience_for`): it reads each of the actor's organizations in its own read-only context
(``for_each_organization``), so a table appears only with a TablePermission of the actor there,
an operation only with its capability, an app route only where the app is active, and a token
sees only the methods in ``token_methods`` and the actions of its scopes. Nothing from an
organization the actor does not belong to is read. :func:`full_audience` describes everything
for the contract tests (``skeleton.testing.openapi``); no HTTP request can select it.

The audience lives in ``openapi_audience``, the declared operations and the URL tree in
``openapi_routes`` and the generic gateway and access administration in ``openapi_gateway``
(#929); this module builds the document and re-exports every name, so views and apps keep
importing from ``skeleton.api.openapi``.
"""

from __future__ import annotations

import re
from typing import Any

# The JSON Schema builders and field types live in skeleton.common.schema (#927); re-exported here.
from skeleton.common.schema import (  # noqa: F401 - public names of this module
    ANY,
    BOOLEAN,
    DATETIME,
    INTEGER,
    OBJECT,
    UUID,
    Schema,
    SchemaSource,
    array,
    field_schema,
    internal_type_schema,
    model_fields,
    model_label_fields,
    nullable,
    obj,
    ref,
    results,
    string,
)

from .openapi_audience import ORGANIZATION_ADMIN as ORGANIZATION_ADMIN
from .openapi_audience import TABLE_ACTIONS as TABLE_ACTIONS
from .openapi_audience import Audience as Audience
from .openapi_audience import _organization_audience as _organization_audience
from .openapi_audience import _reaches_platform as _reaches_platform
from .openapi_audience import audience_for as audience_for
from .openapi_audience import full_audience as full_audience
from .openapi_gateway import REFERENCE_OPTION as REFERENCE_OPTION
from .openapi_gateway import DedicatedRoutes as DedicatedRoutes
from .openapi_gateway import TableRoutes as TableRoutes
from .openapi_gateway import _filters as _filters
from .openapi_gateway import _input_name as _input_name
from .openapi_gateway import _record_name as _record_name
from .openapi_gateway import _required_on_create as _required_on_create
from .openapi_gateway import _visible_specs as _visible_specs
from .openapi_gateway import access_input_schema as access_input_schema
from .openapi_gateway import access_schema as access_schema
from .openapi_gateway import dedicated_input_schema as dedicated_input_schema
from .openapi_gateway import dedicated_schema as dedicated_schema
from .openapi_gateway import record_input_schema as record_input_schema
from .openapi_gateway import record_schema as record_schema
from .openapi_routes import _CONVERTERS as _CONVERTERS
from .openapi_routes import _PARAMETER as _PARAMETER
from .openapi_routes import API_PREFIX as API_PREFIX
from .openapi_routes import Expanded as Expanded
from .openapi_routes import Operation as Operation
from .openapi_routes import Route as Route
from .openapi_routes import _resolve as _resolve
from .openapi_routes import _view_operations as _view_operations
from .openapi_routes import api_routes as api_routes

OPENAPI_VERSION = "3.1.0"
UNDOCUMENTED = "x-skeleton-undocumented"


# --- Document --------------------------------------------------------------------------------


def _components(audience: Audience, specs: list[tuple[Any, frozenset[str]]]) -> dict[str, Any]:
    from django.conf import settings

    from skeleton.access.resources import DEDICATED
    from skeleton.comments.services import comment_schema
    from skeleton.files.services import attachment_schema

    schemas: dict[str, Schema] = {
        "Error": obj(
            {
                "code": string(description="Código estável do erro."),
                "detail": string(description="Mensagem para pessoas."),
                "fields": {
                    "type": "object",
                    "description": "Erros por campo.",
                    "additionalProperties": {"anyOf": [array(string()), string()]},
                },
                # Only the maintenance answer (503, code "maintenance") carries it, always null since #674.
                "ends_at": {
                    "type": ["string", "null"],
                    "format": "date-time",
                    "description": "Previsão de término da manutenção (UTC), nula sem horário.",
                },
            },
            required=("code", "detail"),
        ),
        "Page": obj(
            {
                "count": {"type": "integer", "minimum": 0},
                "page": {"type": "integer", "minimum": 1},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 100},
                "results": array({}),
            },
            closed=False,
        ),
        "Attachment": attachment_schema(),
    }
    if any(spec.comments is not None and "read" in actions for spec, actions in specs):
        # Only an audience that reaches a commentable table sees the comment shape (#187).
        schemas["Comment"] = comment_schema()
    for spec, _ in specs:
        schemas[_record_name(spec)] = record_schema(spec)
        schemas[_input_name(spec) + ".create"] = record_input_schema(spec, creating=True)
        schemas[_input_name(spec) + ".update"] = record_input_schema(spec, creating=False)
    for resource in DEDICATED:
        schemas[f"Dedicated.{resource}"] = dedicated_schema(resource)
    error = {"description": "Erro {code, detail, fields}.", "content": {"application/json": {"schema": ref("Error")}}}
    return {
        "schemas": schemas,
        "parameters": {
            "Page": {
                "name": "page",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "default": 1},
            },
            "PageSize": {
                "name": "page_size",
                "in": "query",
                "required": False,
                "schema": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "IfMatch": {
                "name": "If-Match",
                "in": "header",
                "required": True,
                "description": 'Revisão atual entre aspas, como o ETag da leitura: "3".',
                "schema": string(pattern='^"[0-9]+(-[0-9]+)?"$'),
            },
        },
        "headers": {
            "ETag": {
                "description": 'Revisão do recurso entre aspas ("3"); devolva-a em If-Match para alterar.',
                "schema": string(),
            }
        },
        "responses": {
            "Error": error,
            "PreconditionFailed": {**error, "description": "412 revision_conflict: a revisão mudou."},
            "PreconditionRequired": {**error, "description": "428 revision_required: envie If-Match."},
        },
        "securitySchemes": {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "Token de API (#45); vale só nos métodos que a operação aceita por token.",
            },
            "sessionAuth": {
                "type": "apiKey",
                "in": "cookie",
                "name": settings.SESSION_COOKIE_NAME,
                "description": "Sessão do navegador; métodos de escrita exigem o token CSRF.",
            },
        },
    }


def _operation_id(method: str, path: str) -> str:
    return method.lower() + "_" + re.sub(r"[^A-Za-z0-9]+", "_", path.strip("/")).strip("_")


def _openapi_operation(route: Route, path: str, method: str, operation: Operation, undocumented: bool) -> Schema:
    parameters: list[Schema] = []
    for name in re.findall(r"{(\w+)}", path):
        schema = _CONVERTERS.get(route.parameters.get(name, "str"), string())
        parameters.append({"name": name, "in": "path", "required": True, "schema": dict(schema)})
    for name, schema, description in operation.query:
        parameters.append(
            {"name": name, "in": "query", "required": False, "schema": schema, "description": description}
        )
    if operation.paginated:
        parameters.extend([{"$ref": "#/components/parameters/Page"}, {"$ref": "#/components/parameters/PageSize"}])
    if operation.if_match:
        if operation.if_match_optional:
            parameters.append(
                {
                    "name": "If-Match",
                    "in": "header",
                    "required": False,
                    "description": "Obrigatório quando o recurso já existe.",
                    "schema": string(),
                }
            )
        else:
            parameters.append({"$ref": "#/components/parameters/IfMatch"})
    success: Schema = {"description": operation.summary}
    body = _resolve(operation.response)
    if body is not None and operation.status != 204:
        if operation.paginated:
            page = obj(
                {"results": array(body), **operation.page_extra}, required=tuple(operation.page_extra), closed=False
            )
            body = {"allOf": [ref("Page"), page]}
        success["content"] = {"application/json": {"schema": body}}
    if operation.etag:
        success["headers"] = {"ETag": {"$ref": "#/components/headers/ETag"}}
    responses: Schema = {str(operation.status): success}
    for status, description in operation.extra_responses.items():
        responses[status] = {**_error_response(), "description": description}
    if operation.if_match:
        responses["412"] = {"$ref": "#/components/responses/PreconditionFailed"}
        responses["428"] = {"$ref": "#/components/responses/PreconditionRequired"}
    responses["default"] = {"$ref": "#/components/responses/Error"}
    token = method in tuple(getattr(route.view, "token_methods", ()) or ())
    result: Schema = {
        "operationId": _operation_id(method, path),
        "summary": operation.summary,
        "tags": [_tag(route)],
        "parameters": parameters,
        "responses": responses,
        "security": [{"bearerAuth": []}, {"sessionAuth": []}] if token else [{"sessionAuth": []}],
    }
    if operation.description:
        result["description"] = operation.description
    request = _resolve(operation.request)
    if operation.multipart:
        result["requestBody"] = {
            "required": True,
            "content": {
                "multipart/form-data": {"schema": obj({"file": string(contentMediaType="application/octet-stream")})}
            },
        }
    elif request is not None:
        result["requestBody"] = {
            "required": operation.request_required,
            "content": {"application/json": {"schema": request}},
        }
    if undocumented:
        result[UNDOCUMENTED] = True
    return result


def _error_response() -> Schema:
    return {"content": {"application/json": {"schema": ref("Error")}}}


def _tag(route: Route) -> str:
    if getattr(route.view, "platform_scope", ""):
        return "Plataforma"
    if route.application:
        return f"apps.{route.application}"
    module = route.view.__module__.split(".")
    return module[1] if len(module) > 1 and module[0] == "skeleton" else module[0]


def build_schema(audience: Audience, *, urlconf: str | None = None, oidc_discovery: str | None = None) -> Schema:
    """The OpenAPI 3.1 document of what ``audience`` reaches."""
    from skeleton.versioning import core_version

    paths: dict[str, dict[str, Schema]] = {}
    for route in api_routes(urlconf):
        if not audience.allows_application(route.application):
            continue
        undocumented = getattr(route.view, "openapi", None) is None
        platform_scope = getattr(route.view, "platform_scope", "")
        if platform_scope and not (
            audience.everything or (audience.platform and audience.allows_scope(platform_scope))
        ):
            continue  # The platform API exists only for who reaches it (#711).
        for path, method, operation in _view_operations(route, audience):
            if not audience.allows_method(route.view, method):
                continue
            if not audience.allows_capability(operation.capability) or not audience.allows_scope(operation.scope):
                continue
            item = paths.setdefault(path, {})
            if method.lower() in item:
                continue  # The first route that resolves wins, as in Django.
            item[method.lower()] = _openapi_operation(route, path, method, operation, undocumented)
    components = _components(audience, _visible_specs(audience))
    if oidc_discovery:
        # Native clients (#604): the same Bearer header, with an access token of the OIDC provider.
        components["securitySchemes"]["openIdConnect"] = {
            "type": "openIdConnect",
            "openIdConnectUrl": oidc_discovery,
            "description": "Access token OIDC de cliente nativo; vale onde o token de API vale.",
        }
        for item in paths.values():
            for operation_schema in item.values():
                security = operation_schema["security"]
                if {"bearerAuth": []} in security:
                    security.insert(1, {"openIdConnect": []})
    return {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "Skeleton API",
            "version": core_version()["version"] or "0",
            "description": (
                "Contrato de /api/v1/ gerado do código: só as tabelas, operações e apps que o ator "
                "alcança. Erros seguem {code, detail, fields}."
            ),
        },
        "servers": [{"url": "/"}],
        "paths": {path: paths[path] for path in sorted(paths)},
        "components": components,
    }
