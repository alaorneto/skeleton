"""Presentation checks against Django models, routes and handlers. Only metadata, never records."""

from dataclasses import asdict

from .routes import _validate_owned_routes, _validate_reserved_routes
from .runtime import validate_runtime_presentation
from .specs import SYSTEM_READ_FIELDS, ModelUISpec


def _widget_allowed(field, widget):
    from django.db import models

    if isinstance(field, models.FileField):
        return False
    if widget is None:
        return isinstance(
            field,
            (
                models.CharField,
                models.TextField,
                models.IntegerField,
                models.FloatField,
                models.DecimalField,
                models.BooleanField,
                models.DateField,
                models.TimeField,
                models.UUIDField,
                models.JSONField,
                models.ForeignKey,
            ),
        )
    if field.is_relation:
        return widget == "reference"
    if widget == "select":
        return bool(field.choices)
    if widget == "text":
        return isinstance(field, (models.CharField, models.TextField))
    if widget in ("textarea", "markdown"):
        return isinstance(field, (models.CharField, models.TextField))
    if widget == "number":
        return isinstance(field, (models.IntegerField, models.FloatField, models.DecimalField))
    if widget == "checkbox":
        return isinstance(field, models.BooleanField) and not field.null
    if widget == "datetime":
        return isinstance(field, models.DateTimeField)
    if widget == "date":
        return isinstance(field, models.DateField) and not isinstance(field, models.DateTimeField)
    if widget == "time":
        return isinstance(field, models.TimeField)
    if widget == "uuid":
        return isinstance(field, models.UUIDField)
    if widget == "json":
        return isinstance(field, models.JSONField)
    return False


def _owned_spec(manifest, key):
    from django.core.exceptions import ValidationError

    from skeleton.common.models import SecuredRecord

    from ..registry import get_spec

    try:
        spec = get_spec(key)
    except KeyError as exc:
        raise ValidationError(f"{key}: presentation references an unknown model.") from exc
    if (
        spec.model._meta.app_label != manifest.app_label
        or spec.scope != "organization"
        or not spec.expose_api
        or not issubclass(spec.model, SecuredRecord)
    ):
        raise ValidationError(f"{key}: presentation requires an owned exposed SecuredRecord.")
    return spec


def _validate_list_presentation(key, spec, ui, concrete, readable):
    from django.core.exceptions import ValidationError
    from django.db import models

    for name in (*ui.list.columns, *ui.list.filters, *((ui.list.title_field,) if ui.list.title_field else ())):
        if name == "__label__" and name in ui.list.columns:
            continue
        if name not in concrete or name not in readable:
            raise ValidationError(f"{key}.{name}: list fields must be concrete and readable.")
    if ui.list.title_field:
        field = concrete[ui.list.title_field]
        if (
            field.is_relation
            or isinstance(field, (models.JSONField, models.FileField))
            or not _widget_allowed(field, None)
        ):
            raise ValidationError(f"{key}.{ui.list.title_field}: title field must be a readable scalar.")
    for name in ui.list.filters:
        field = concrete[name]
        if (
            name not in set(spec.read_fields) | {"sysid", "owner", "visibility"}
            or isinstance(field, models.JSONField)
            or (field.is_relation and name != "owner")
        ):
            raise ValidationError(f"{key}.{name}: unsupported exact filter.")


def _validate_form_entry(key, spec, entry, concrete, readable, editable):
    from django import forms
    from django.core.exceptions import ValidationError

    if entry.name not in concrete:
        raise ValidationError(f"{key}.{entry.name}: unknown form field.")
    if entry.read_only:
        if entry.name not in readable:
            raise ValidationError(f"{key}.{entry.name}: read-only form field is not readable.")
    else:
        if entry.name not in spec.write_fields:
            raise ValidationError(f"{key}.{entry.name}: form field is not writable.")
        editable.append(entry.name)
    if not _widget_allowed(concrete[entry.name], entry.widget):
        raise ValidationError(f"{key}.{entry.name}: incompatible or unsupported widget.")
    if entry.rows is not None:
        field = concrete[entry.name]
        if entry.read_only or field.is_relation:
            raise ValidationError("rows requires an editable textarea widget.")
        if entry.widget is None:
            formfield = field.formfield()
            if formfield is None or not isinstance(formfield.widget, forms.Textarea):
                raise ValidationError("rows requires an editable textarea widget.")


def _validate_form_presentation(key, spec, ui, concrete, readable):
    from django.core.exceptions import ValidationError

    editable = []
    for section in ui.form.sections:
        for entry in section.fields:
            _validate_form_entry(key, spec, entry, concrete, readable, editable)
    if ui.form.sections and (len(editable) != len(set(editable)) or set(editable) != set(spec.write_fields)):
        raise ValidationError(f"{key}: form must cover every writable field exactly once.")
    for name in spec.write_fields:
        if name not in concrete or not _widget_allowed(concrete[name], None):
            raise ValidationError(f"{key}.{name}: unsupported generic form field.")


def _validate_model_presentation(manifest):
    """Every exposed table of the app against its list and form presentation."""
    from django.core.exceptions import ValidationError

    from ..registry import all_specs

    declared = {item.table_key: item for item in manifest.model_ui}
    for key in declared:
        _owned_spec(manifest, key)
    for spec in all_specs():
        key = spec.model._meta.label_lower
        if spec.model._meta.app_label != manifest.app_label or not spec.expose_api:
            continue
        if len(spec.write_fields) != len(set(spec.write_fields)):
            raise ValidationError(f"{key}: duplicate writable fields.")
        _owned_spec(manifest, key)
        ui = declared.get(key, ModelUISpec(key))
        concrete = {field.name: field for field in spec.model._meta.concrete_fields}
        readable = set(spec.read_fields) | SYSTEM_READ_FIELDS
        _validate_list_presentation(key, spec, ui, concrete, readable)
        _validate_form_presentation(key, spec, ui, concrete, readable)


def _validate_application_routes(manifest):
    """Own namespaces, reserved roots and owned code; returns the tenant routes, if any."""
    from django.apps import apps
    from django.core.exceptions import ValidationError
    from django.urls import include, path

    from skeleton.tenancy.routing import ORG

    if not any((manifest.urls, manifest.api_urls, manifest.portal_urls, manifest.user_urls)):
        return None
    package = apps.get_app_config(manifest.app_label).name
    routes = None
    if manifest.urls:
        module, app_name, namespace = include(manifest.urls)
        if app_name != manifest.app_label or namespace not in (None, manifest.app_label):
            raise ValidationError("Application URLs require their own app-label namespace.")
        patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
        _validate_reserved_routes(patterns)
        _validate_owned_routes(patterns, package)
        routes = (
            path(
                ORG + "apps/" + manifest.app_label + "/",
                include((patterns, app_name), namespace=manifest.app_label),
            ),
        )
    if manifest.api_urls:
        module, app_name, namespace = include(manifest.api_urls)
        own_names = (manifest.app_label, manifest.app_label + "_api")
        if app_name not in own_names or namespace not in (None, app_name):
            raise ValidationError("Application API URLs require their own app-label namespace.")
        patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
        _validate_owned_routes(patterns, package)
    if manifest.portal_urls:
        module, app_name, namespace = include(manifest.portal_urls)
        own_names = (None, manifest.app_label, manifest.app_label + "_portal")
        if app_name not in own_names or namespace not in (None, app_name):
            raise ValidationError("Application portal URLs require their own app-label namespace.")
        patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
        _validate_reserved_routes(patterns)
        _validate_owned_routes(patterns, package)
    if manifest.portal_api_urls:
        module, app_name, namespace = include(manifest.portal_api_urls)
        own_names = (None, manifest.app_label, manifest.app_label + "_portal", manifest.app_label + "_portal_api")
        if app_name not in own_names or namespace not in (None, app_name):
            raise ValidationError("Application portal API URLs require their own app-label namespace.")
        patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
        _validate_owned_routes(patterns, package)
    if manifest.user_urls:
        if not manifest.bundled:
            raise ValidationError("Only bundled first-party apps may declare user_urls.")
        module, app_name, namespace = include(manifest.user_urls)
        own_names = (manifest.app_label, manifest.app_label + "_me")
        if app_name not in own_names or namespace not in (None, app_name):
            raise ValidationError("Application user URLs require their own app-label namespace.")
        patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
        _validate_reserved_routes(patterns)
        _validate_owned_routes(patterns, package)
    return routes


def _validate_navigation(manifest, routes):
    from uuid import UUID

    from django.core.exceptions import ValidationError
    from django.urls import NoReverseMatch, reverse

    for entry in manifest.navigation:
        _owned_spec(manifest, entry.table_key)
        try:
            if routes is None or not entry.url_name.startswith(manifest.app_label + ":"):
                raise NoReverseMatch()
            for name in (entry.url_name, *(variant.url_name for variant in entry.variants if variant.url_name)):
                reverse(name, urlconf=routes, kwargs={"organization_id": UUID(int=1)})
        except NoReverseMatch as exc:
            raise ValidationError("Application navigation must resolve within its own namespace.") from exc


def _collect_route_names(patterns, prefix=""):
    """Every ``namespace:name`` defined inside a URL pattern tree (including routes with extra kwargs, #1103)."""
    from django.urls.resolvers import URLPattern, URLResolver

    names = set()
    for pattern in patterns or ():
        if isinstance(pattern, URLResolver):
            ns = pattern.namespace or pattern.app_name
            nested = f"{prefix}:{ns}" if prefix and ns else (ns or prefix)
            names.update(_collect_route_names(pattern.url_patterns, nested))
        elif isinstance(pattern, URLPattern) and pattern.name:
            names.add(f"{prefix}:{pattern.name}" if prefix else pattern.name)
    return names


def _validate_screens(manifest, routes):
    from uuid import UUID

    from django.core.exceptions import ValidationError
    from django.urls import NoReverseMatch, reverse

    from skeleton.access.capabilities import BUILTIN_ROLES

    from . import get_admin_handler, get_admin_requirement  # The package registry: tests patch it there.

    defined_routes = _collect_route_names(routes)
    known_capabilities = frozenset().union(*(role.capabilities for role in BUILTIN_ROLES.values()))

    for screen in manifest.administration.screens:
        if screen.handler_id:
            try:
                get_admin_handler(manifest.app_label, screen.handler_id)
            except KeyError as exc:
                raise ValidationError(f"{screen.id}: administrative handler is not registered.") from exc
        if screen.require:
            try:
                get_admin_requirement(screen.require)
            except KeyError as exc:
                raise ValidationError(
                    f"{screen.id}: screen requirement {screen.require} is not registered "
                    "(register_admin_requirement in AppConfig.ready())."
                ) from exc
        if screen.capability and screen.capability not in known_capabilities:
            raise ValidationError(f"{screen.id}: unknown capability {screen.capability!r}.")
        if screen.permission:
            table_key, _action = screen.permission.split(":", 1)
            _owned_spec(manifest, table_key)
        if screen.url_name:
            try:
                if routes is None:
                    raise NoReverseMatch()
                reverse(screen.url_name, urlconf=routes, kwargs={"organization_id": UUID(int=1)})
            except NoReverseMatch as exc:
                raise ValidationError(f"{screen.id}: custom URL cannot resolve within its application.") from exc
        for route_name in screen.routes:
            if route_name not in defined_routes:
                raise ValidationError(
                    f"{screen.id}: declared route {route_name!r} does not exist in {manifest.app_label}."
                )


def navigation_configuration_warnings(manifest) -> list[str]:
    """Warn when a ``navigation`` entry points to an organization configuration screen or sub-route (#1105)."""
    from uuid import UUID

    from django.core.exceptions import ValidationError
    from django.urls import NoReverseMatch, reverse

    if not manifest.navigation or not manifest.administration.screens:
        return []
    try:
        routes = _validate_application_routes(manifest)
    except ValidationError:
        return []
    if routes is None:
        return []
    sample = UUID(int=1)
    screen_route_names: set[str] = set()
    screen_prefixes: list[tuple[str, str]] = []
    for screen in manifest.administration.screens:
        if screen.scope != "organization" or screen.kind != "custom":
            continue
        if screen.url_name:
            screen_route_names.add(screen.url_name)
            try:
                resolved = reverse(screen.url_name, urlconf=routes, kwargs={"organization_id": sample})
            except NoReverseMatch:
                resolved = ""
            if resolved:
                prefix = resolved if resolved.endswith("/") else resolved + "/"
                screen_prefixes.append((screen.id, prefix))
        screen_route_names.update(screen.routes)

    warnings = []
    for entry in manifest.navigation:
        if entry.url_name in screen_route_names:
            warnings.append(
                f"{manifest.app_label}: navigation entry {entry.label!r} ({entry.url_name}) points to a "
                "configuration screen or sub-route declared in administration.screens."
            )
            continue
        try:
            nav_path = reverse(entry.url_name, urlconf=routes, kwargs={"organization_id": sample})
        except NoReverseMatch:
            continue
        for screen_id, prefix in screen_prefixes:
            if nav_path == prefix.rstrip("/") or nav_path.startswith(prefix):
                warnings.append(
                    f"{manifest.app_label}: navigation entry {entry.label!r} ({entry.url_name}) points under "
                    f"configuration screen {screen_id!r}."
                )
                break
    return warnings


def validate_presentation(manifest) -> None:
    """Django model/route/handler checks. Only metadata is inspected, never records."""
    from django.core.exceptions import ValidationError

    validate_runtime_presentation(
        {
            "administration": asdict(manifest.administration),
            "model_ui": [asdict(item) for item in manifest.model_ui],
            "configuration_fields": [asdict(item) for item in manifest.configuration_fields],
        },
        manifest.app_label,
        error_class=ValidationError,
    )
    _validate_model_presentation(manifest)
    routes = _validate_application_routes(manifest)
    _validate_navigation(manifest, routes)
    _validate_screens(manifest, routes)
    _validate_library_routes(manifest)


def _route_names(patterns, prefix=""):
    """Qualified names of the routes in ``patterns`` (``None`` for an unnamed route), includes walked."""
    from django.urls import URLResolver

    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            namespace = f"{prefix}{pattern.namespace}:" if pattern.namespace else prefix
            yield from _route_names(pattern.url_patterns, namespace)
        else:
            yield f"{prefix}{pattern.name}" if pattern.name else None


def _validate_library_routes(manifest) -> None:
    """A library's organization routes are its settings screens only (#1113).

    A first-party library provides tables, services and APIs to the apps built on it, and the apps
    show the screens: every route of ``runtime.urls`` belongs to an organization ``custom`` screen
    of ``administration.screens`` (its ``url_name`` or one of its ``routes``), reached from
    Settings → Apps with ``apps.manage``. API routes stay allowed; ``user_urls`` only for data
    endpoints such as calendar feeds (checked by each library's tests).
    """
    from django.core.exceptions import ValidationError
    from django.urls import include

    if not manifest.library or not manifest.urls:
        return
    module, _, _ = include(manifest.urls)
    patterns = module.urlpatterns if hasattr(module, "urlpatterns") else module
    screen_routes = set()
    for screen in manifest.administration.screens:
        if screen.scope == "organization" and screen.kind == "custom":
            screen_routes.update(name for name in (screen.url_name, *screen.routes) if name)
    loose = sorted(
        name or "(unnamed)" for name in _route_names(patterns, f"{manifest.app_label}:") if name not in screen_routes
    )
    if loose:
        raise ValidationError(
            f"{manifest.app_label}: a first-party library has no member pages; route(s) "
            f"{', '.join(loose)} must belong to an organization settings screen in administration.screens."
        )
