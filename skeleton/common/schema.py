"""JSON Schema builders and Django field types as the API renders them (#178, #927).

Neutral ground: ``skeleton.api.openapi`` describes the routes with these builders, and the
services of other subsystems (comments, files) declare their DTO schemas with them without
importing the API surface. ``skeleton.api.openapi`` re-exports every name.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

Schema = dict[str, Any]
SchemaSource = Schema | Callable[[], Schema] | None


# --- JSON Schema builders ------------------------------------------------------------------


def string(**keywords: Any) -> Schema:
    return {"type": "string", **keywords}


UUID: Schema = {"type": "string", "format": "uuid"}
DATETIME: Schema = {"type": "string", "format": "date-time"}
INTEGER: Schema = {"type": "integer"}
BOOLEAN: Schema = {"type": "boolean"}
ANY: Schema = {}
OBJECT: Schema = {"type": "object"}


def nullable(schema: Schema) -> Schema:
    """The same schema accepting ``null``."""
    result = dict(schema)
    if "enum" in result and None not in result["enum"]:
        result["enum"] = [*result["enum"], None]
    kind = result.get("type")
    if isinstance(kind, str):
        result["type"] = [kind, "null"]
    elif isinstance(kind, list) and "null" not in kind:
        result["type"] = [*kind, "null"]
    elif "$ref" in result:
        return {"anyOf": [result, {"type": "null"}]}
    return result


def array(items: Schema) -> Schema:
    return {"type": "array", "items": items}


def obj(properties: Mapping[str, Schema], *, required: tuple[str, ...] | None = None, closed: bool = True) -> Schema:
    """An object; every property is required unless ``required`` says otherwise."""
    schema: Schema = {"type": "object", "properties": dict(properties)}
    names = tuple(properties) if required is None else required
    if names:
        schema["required"] = list(names)
    if closed:
        schema["additionalProperties"] = False
    return schema


def ref(name: str) -> Schema:
    return {"$ref": f"#/components/schemas/{name}"}


def results(items: Schema) -> Schema:
    """``{"results": [...]}`` of the unpaginated lists."""
    return obj({"results": array(items)})


# --- Field types from _meta ----------------------------------------------------------------

_INTEGER_TYPES = {
    "AutoField",
    "BigAutoField",
    "SmallAutoField",
    "IntegerField",
    "BigIntegerField",
    "SmallIntegerField",
}
_POSITIVE_TYPES = {"PositiveIntegerField", "PositiveBigIntegerField", "PositiveSmallIntegerField"}
_STRING_FORMATS = {
    "UUIDField": "uuid",
    "DateTimeField": "date-time",
    "DateField": "date",
    "TimeField": "time",
    "EmailField": "email",
    "URLField": "uri",
}
_STRING_TYPES = {"CharField", "TextField", "SlugField", "FilePathField", "GenericIPAddressField", "DurationField"}


def internal_type_schema(kind: str, model_field: Any = None) -> Schema:
    """JSON Schema of a Django internal type, as the API renders it (``rest_framework`` JSON).

    Unknown types are documented as any value rather than guessed.
    """
    if kind in _INTEGER_TYPES:
        return dict(INTEGER)
    if kind in _POSITIVE_TYPES:
        return {"type": "integer", "minimum": 0}
    if kind in {"FloatField", "DecimalField"}:
        return {"type": "number"}
    if kind == "BooleanField":
        return dict(BOOLEAN)
    if kind in _STRING_FORMATS:
        return string(format=_STRING_FORMATS[kind])
    if kind in _STRING_TYPES:
        schema = string()
        max_length = getattr(model_field, "max_length", None)
        if kind in {"CharField", "SlugField"} and isinstance(max_length, int):
            schema["maxLength"] = max_length
        return schema
    if kind == "JSONField":
        return {}
    if kind == "ArrayField" and model_field is not None and hasattr(model_field, "base_field"):
        return array(field_schema(model_field.base_field))
    return {}


def field_schema(model_field: Any, *, hidden_references: bool = False) -> Schema:
    """Schema of one concrete field; a relation is its target's key (a UUID).

    ``hidden_references``: the gateway answers ``null`` for a reference the actor cannot read
    (``records_data``), so every relation it renders accepts ``null``.
    """
    from skeleton.common.migration_operations import field_internal_type

    kind = field_internal_type(model_field)
    target = model_field.target_field if model_field.is_relation else model_field
    schema = internal_type_schema(kind, target)
    choices = getattr(model_field, "flatchoices", None) if not model_field.is_relation else None
    if choices:
        schema["enum"] = [value for value, _ in choices]
    if model_field.null or (hidden_references and model_field.is_relation):
        schema = nullable(schema)
    return schema


def model_fields(model: Any, names: Mapping[str, str] | tuple[str, ...], **extra: Schema) -> Schema:
    """Closed object of ``model`` fields; ``names`` maps the rendered name to the field name."""
    mapping = names if isinstance(names, Mapping) else {name: name for name in names}
    properties = {key: field_schema(model._meta.get_field(name)) for key, name in mapping.items()}
    properties.update(extra)
    return obj(properties)


def model_label_fields(label: str, names: Mapping[str, str] | tuple[str, ...], **extra: Schema) -> Callable[[], Schema]:
    """Lazy :func:`model_fields` by model label, for ``openapi`` declarations at import time."""

    def build() -> Schema:
        from django.apps import apps

        return model_fields(apps.get_model(label), names, **extra)

    return build
