"""OpenAPI of the generic gateway and of the access administration (#178, #929).

``sensitive_fields`` never appear, not even by name, as properties, filters or reference pickers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from skeleton.common.schema import (
    UUID,
    Schema,
    field_schema,
    model_fields,
    obj,
    ref,
    results,
    string,
)

from .openapi_audience import (
    Audience,
)
from .openapi_routes import Expanded, Operation, Route


def _required_on_create(model_field: Any) -> bool:
    return not model_field.null and not model_field.blank and not model_field.has_default()


# --- Generic gateway -------------------------------------------------------------------------


def _visible_specs(audience: Audience) -> list[tuple[Any, frozenset[str]]]:
    from skeleton.common.models import SecuredRecord
    from skeleton.system.registry import all_specs

    result = []
    for spec in all_specs():
        if not spec.expose_api or not issubclass(spec.model, SecuredRecord):
            continue
        actions = audience.table_actions(spec.model._meta.label_lower)
        if actions:
            result.append((spec, actions))
    return result


def _record_name(spec: Any) -> str:
    return f"Record.{spec.model._meta.label_lower}"


def _input_name(spec: Any) -> str:
    return f"RecordInput.{spec.model._meta.label_lower}"


def record_schema(spec: Any) -> Schema:
    """What the gateway renders for one record of ``spec``, without its sensitive fields."""
    from skeleton.records.services import system_fields

    sensitive = set(spec.sensitive_fields)
    # A sealable table (#527) also shows sealed_at and sealed_by; a write to a frozen column answers 409.
    names = [name for name in dict.fromkeys((*system_fields(spec.model), *spec.read_fields)) if name not in sensitive]
    properties = {name: field_schema(spec.model._meta.get_field(name), hidden_references=True) for name in names}
    # A sensitive read field is rendered but never described, so the object stays open.
    closed = not sensitive & set(spec.read_fields)
    schema = obj(properties, closed=closed)
    schema["title"] = str(spec.label or spec.model._meta.verbose_name)
    return schema


def record_input_schema(spec: Any, *, creating: bool) -> Schema:
    sensitive = set(spec.sensitive_fields)
    names = [name for name in spec.write_fields if name not in sensitive]
    fields = {name: spec.model._meta.get_field(name) for name in names}
    required = tuple(name for name, item in fields.items() if creating and _required_on_create(item))
    return obj(
        {name: field_schema(item) for name, item in fields.items()},
        required=required,
        closed=not sensitive & set(spec.write_fields),
    )


def access_schema(model: Any) -> Schema:
    from skeleton.records.services import ACCESS_FIELDS, SYSTEM_FIELDS

    return model_fields(model, (*SYSTEM_FIELDS, *ACCESS_FIELDS))


def access_input_schema(model: Any) -> Schema:
    from skeleton.records.services import ACCESS_FIELDS

    return obj({name: field_schema(model._meta.get_field(name)) for name in ACCESS_FIELDS}, required=())


def _filters(spec: Any) -> tuple[tuple[str, Schema, str], ...]:
    """The equality filters ``filter_records`` accepts, minus the sensitive fields."""
    from django.db import models

    sensitive = set(spec.sensitive_fields)
    names = [
        name
        for name in spec.read_fields
        if name not in sensitive
        and not spec.model._meta.get_field(name).is_relation
        and not isinstance(spec.model._meta.get_field(name), models.JSONField)
    ]
    result = []
    for name in dict.fromkeys(("sysid", "owner", "visibility", *names)):
        schema = field_schema(spec.model._meta.get_field(name))
        result.append((name, schema, f"Igualdade em {name}."))
    if getattr(spec, "search_fields", ()):
        result.append(
            (
                "q",
                string(),
                f"Busca textual em {', '.join(spec.search_fields)} (2 a 200 caracteres, até 8 termos). Radical, prefixos, fragmentos, aproximação, aspas, exclusão com - e OU/OR.",
            )
        )
    return tuple(result)


REFERENCE_OPTION = obj({"sysid": UUID, "label": string()})


@dataclass(frozen=True)
class TableRoutes:
    """``openapi`` of the gateway views: one path per visible table instead of ``{table_key}``."""

    kind: str

    def expand(self, route: Route, audience: Audience) -> Iterator[Expanded]:
        for spec, actions in _visible_specs(audience):
            path = route.path.replace("{table_key}", spec.model._meta.label_lower)
            yield from getattr(self, "_" + self.kind.replace("-", "_"))(spec, actions, route, path)

    def _records(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        record, label = ref(_record_name(spec)), spec.label or spec.model._meta.label_lower
        if "sysid" not in route.parameters:
            if "read" in actions:
                yield path, "GET", Operation(f"Lista {label}", record, paginated=True, query=_filters(spec))
            if "create" in actions:
                yield (
                    path,
                    "POST",
                    Operation(
                        f"Cria {label}", record, status=201, etag=True, request=ref(_input_name(spec) + ".create")
                    ),
                )
            return
        if "read" in actions:
            yield path, "GET", Operation(f"Lê {label}", record, etag=True)
        if "update" in actions:
            yield (
                path,
                "PATCH",
                Operation(
                    f"Altera {label}", record, etag=True, if_match=True, request=ref(_input_name(spec) + ".update")
                ),
            )
        if "delete" in actions:
            yield path, "DELETE", Operation(f"Remove {label} (soft delete)", None, status=204, if_match=True)

    def _restore(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "restore" in actions:
            yield (
                path,
                "POST",
                Operation(
                    f"Restaura {spec.label or spec.model._meta.label_lower}",
                    ref(_record_name(spec)),
                    etag=True,
                    if_match=True,
                ),
            )

    def _access(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "manage_access" not in actions:
            return
        model = spec.model
        yield path, "GET", Operation("Lê dono, visibilidade e grupo", lambda: access_schema(model), etag=True)
        yield (
            path,
            "PATCH",
            Operation(
                "Altera dono, visibilidade ou grupo",
                lambda: access_schema(model),
                etag=True,
                if_match=True,
                request=lambda: access_input_schema(model),
            ),
        )

    def _references(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        from skeleton.records.references import ACCESS_REFERENCE_FIELDS

        sensitive = set(spec.sensitive_fields)
        names = []
        if actions & {"create", "update"}:
            names.extend(name for name in spec.write_fields if name not in sensitive)
        if "manage_access" in actions:
            names.extend(sorted(ACCESS_REFERENCE_FIELDS))
        for name in dict.fromkeys(names):
            model_field = spec.model._meta.get_field(name)
            if not model_field.is_relation or model_field.many_to_many or model_field.one_to_many:
                continue
            query = (
                ("record", UUID, "Registro de origem; obrigatório com access=1."),
                ("access", string(enum=["0", "1"]), "1 para escolher dono ou grupo de um registro."),
                (
                    "q",
                    string(),
                    "Rótulo por prefixos, fragmento ou aproximação. Aceita aspas, - e OU/OR (2 a 200 caracteres, até 8 termos).",
                ),
            )
            yield (
                path.replace("{field_name}", name),
                "GET",
                Operation(f"Opções da referência {name}", REFERENCE_OPTION, paginated=True, query=query),
            )

    def _attachments(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" not in actions:
            return
        yield path, "GET", Operation("Lista os anexos do registro", results(ref("Attachment")), scope="files:read")
        if spec.attachments is None:
            return  # Uploads need the table's AttachmentPolicy; listing and removal do not.
        yield (
            path,
            "POST",
            Operation(
                "Envia um anexo (campo file)",
                ref("Attachment"),
                status=201,
                etag=True,
                multipart=True,
                scope="files:write",
            ),
        )

    def _attachment(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" in actions:
            yield path, "DELETE", Operation("Remove o anexo", None, status=204, if_match=True, scope="files:write")

    def _attachment_restore(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" in actions:
            yield (
                path,
                "POST",
                Operation("Restaura o anexo", ref("Attachment"), etag=True, if_match=True, scope="files:write"),
            )

    def _comments(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" not in actions or spec.comments is None:
            return
        yield path, "GET", Operation("Lista os comentários do registro", results(ref("Comment")), scope="comments:read")
        yield (
            path,
            "POST",
            Operation(
                "Comenta o registro",
                ref("Comment"),
                status=201,
                etag=True,
                request=obj({"body": string()}),
                scope="comments:write",
            ),
        )

    def _comment(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" not in actions or spec.comments is None:
            return
        yield (
            path,
            "PATCH",
            Operation(
                "Edita o comentário (só o autor)",
                ref("Comment"),
                etag=True,
                if_match=True,
                request=obj({"body": string()}),
                scope="comments:write",
            ),
        )
        yield (
            path,
            "DELETE",
            Operation(
                "Exclui o comentário (autor ou administrador)", None, status=204, if_match=True, scope="comments:write"
            ),
        )

    def _comment_mentionable(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" in actions and spec.comments is not None:
            person = obj({"sysid": UUID, "name": string(), "token": string()})
            yield (
                path,
                "GET",
                Operation("Membros que podem ser mencionados no registro", results(person), scope="comments:read"),
            )

    def _comment_restore(self, spec: Any, actions: frozenset[str], route: Route, path: str) -> Iterator[Expanded]:
        if "read" in actions and spec.comments is not None:
            yield (
                path,
                "POST",
                Operation("Restaura o comentário", ref("Comment"), etag=True, if_match=True, scope="comments:write"),
            )


# --- Access administration (DedicatedView) ------------------------------------------------


def dedicated_schema(resource: str) -> Schema:
    """What ``dedicated_data`` renders for ``resource``."""
    from django.apps import apps

    from skeleton.access.resources import DEDICATED
    from skeleton.records.dedicated import DEDICATED_EXTRA
    from skeleton.records.services import SYSTEM_FIELDS

    label, fields = DEDICATED[resource]
    model = apps.get_model(label)
    extra = {}
    if resource == "memberships":
        extra["account_type"] = field_schema(apps.get_model("sk_accounts", "User")._meta.get_field("account_type"))
    return model_fields(model, (*SYSTEM_FIELDS, *fields, *DEDICATED_EXTRA.get(resource, ())), **extra)


def dedicated_input_schema(resource: str, *, creating: bool) -> Schema:
    from django.apps import apps

    from skeleton.access.resources import DEDICATED
    from skeleton.records.dedicated import dedicated_required

    label, fields = DEDICATED[resource]
    model = apps.get_model(label)
    if resource == "memberships" and not creating:
        fields = ("is_active",)
    required = dedicated_required(resource, model, fields) if creating else ()
    return obj({name: field_schema(model._meta.get_field(name)) for name in fields}, required=required)


@dataclass(frozen=True)
class DedicatedRoutes:
    """``openapi`` of ``DedicatedView``: one path per resource instead of ``{resource}``."""

    def expand(self, route: Route, audience: Audience) -> Iterator[Expanded]:
        from skeleton.access.capabilities import RESOURCE_CAPABILITIES, RESOURCE_VIEW_CAPABILITIES
        from skeleton.access.resources import DEDICATED, LINKS

        detail = "sysid" in route.parameters
        for resource in DEDICATED:
            path = route.path.replace("{resource}", resource)
            view, change = RESOURCE_VIEW_CAPABILITIES[resource], RESOURCE_CAPABILITIES[resource]
            data = ref(f"Dedicated.{resource}")

            def schema(resource: str = resource, creating: bool = True) -> Callable[[], Schema]:
                return lambda: dedicated_input_schema(resource, creating=creating)

            if not detail:
                yield path, "GET", Operation(f"Lista {resource}", data, paginated=True, capability=view)
                yield (
                    path,
                    "POST",
                    Operation(f"Cria {resource}", data, status=201, etag=True, request=schema(), capability=change),
                )
                continue
            yield path, "GET", Operation(f"Lê {resource}", data, etag=True, capability=view)
            if resource not in LINKS and resource != "invitations":
                yield (
                    path,
                    "PATCH",
                    Operation(
                        f"Altera {resource}",
                        data,
                        etag=True,
                        if_match=True,
                        request=schema(creating=False),
                        capability=change,
                    ),
                )
            yield path, "DELETE", Operation(f"Remove {resource}", None, status=204, if_match=True, capability=change)
