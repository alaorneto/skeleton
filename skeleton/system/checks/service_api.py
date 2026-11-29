"""Service API checks: the declared API (E018) and the import boundary (E019/W019).

``skeleton.system`` does not import ``skeleton.service_api`` (rule R2), so E018 inspects the API
through the inspector that ``skeleton.service_api.inspection`` registers in ``ready()`` (#976).
Without an inspector E018 fails closed: every declared API is reported as unverifiable.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.apps import apps
from django.core.checks import Error, Warning, register

from ..app_registry import all_apps


@dataclass(frozen=True)
class ServiceAPIInspector:
    """How E018 resolves and inspects a declared service API."""

    # (app_label, app_id, module, classes) -> name -> attribute; raises ``declaration_error``.
    resolve: Callable[[str, str, str, tuple[str, ...]], dict[str, object]]
    # The structural problems of one service class (empty: well formed).
    problems: Callable[[object], list[str]]
    declaration_error: type[Exception]


_inspector: ServiceAPIInspector | None = None


def register_service_api_inspector(inspector: ServiceAPIInspector) -> None:
    """Register the single inspector (``skeleton.service_api`` in ``ready()``); a different second one is refused."""
    global _inspector
    if _inspector is not None and _inspector != inspector:
        raise ValueError("A service API inspector is already registered.")
    _inspector = inspector


@register()
def service_api_checks(app_configs=None, **kwargs):
    """E018: every registered app publishes a well-formed service API (docs/service-api.md)."""
    inspector = _inspector
    errors = []
    for manifest in all_apps():
        label = manifest.app_label
        if manifest.service_api is None:
            # Two-step obligation: historical signed manifests keep loading until the core that
            # makes runtime.service_api mandatory; new releases are refused by build and doctor.
            errors.append(
                Warning(
                    f"{label}: the manifest does not declare runtime.service_api; publish service_api.py and "
                    "docs/service-api.md before the next release.",
                    id="skeleton.W018",
                )
            )
            continue
        module = manifest.service_api.module
        if inspector is None:
            # Fail closed: an API nobody can inspect is never reported as well formed.
            errors.append(
                Error(
                    f"{label}: service API {module} cannot be verified: no service API inspector is registered "
                    "(skeleton.service_api.inspection).",
                    id="skeleton.E018",
                )
            )
            continue
        try:
            app_module = apps.get_app_config(label).name
        except LookupError:
            app_module = None
        if app_module and not (module == app_module or module.startswith(app_module + ".")):
            errors.append(
                Error(f"{label}: service API module {module} is outside the app package.", id="skeleton.E018")
            )
            continue
        try:
            classes = inspector.resolve(label, manifest.app_id or label, module, manifest.service_api.classes)
        except inspector.declaration_error as exc:
            errors.append(Error(f"{label}: {exc}", id="skeleton.E018"))
            continue
        for name, service_class in classes.items():
            if getattr(service_class, "__module__", None) != module and not str(
                getattr(service_class, "__module__", "")
            ).startswith(module + "."):
                errors.append(Error(f"{label}: {name} must be defined in {module}.", id="skeleton.E018"))
                continue
            problems = inspector.problems(service_class)
            if not problems and service_class.app_label != label:
                # app_label makes every method require the provider app enabled in the organization.
                problems = [f"app_label must be {label!r} so calls require the app enabled (Unavailable)."]
            for problem in problems:
                errors.append(Error(f"{label}: {name}: {problem}", id="skeleton.E018"))
    return errors


def _boundary_providers(manifests):
    from ..import_boundary import Provider

    providers = {}
    for label, manifest in manifests.items():
        try:
            app_module = apps.get_app_config(label).name
        except LookupError:
            continue
        packages = {app_module}
        if manifest.package_name:
            packages.add(f"applications.{manifest.package_name}")
        services = set()
        if manifest.service_api is not None:
            module = manifest.service_api.module
            services.add(module)
            for package in packages:
                if module.startswith(app_module + "."):
                    services.add(package + module[len(app_module) :])
        providers[label] = Provider(
            identity=label, packages=tuple(sorted(packages)), service_modules=tuple(sorted(services))
        )
    return providers


@register()
def import_boundary_checks(app_configs=None, **kwargs):
    """E019/W019: apps import other apps only through their declared service_api (docs/service-api.md)."""
    from ..app_registry import get_app
    from ..import_boundary import scan_application

    manifests = {manifest.app_label: manifest for manifest in all_apps()}
    providers = _boundary_providers(manifests)
    errors = []
    for label in sorted(manifests):
        if label not in providers:
            continue
        config = apps.get_app_config(label)
        own = providers[label]
        # get_app() resolves dependency app IDs to registered labels.
        dependencies = set(get_app(label).dependencies)
        violations = scan_application(
            config.path,
            package=config.name,
            aliases=[package for package in own.packages if package != config.name],
            providers=[provider for other, provider in providers.items() if other != label],
            dependencies=dependencies,
        )
        for violation in violations:
            message = f"{label}: {violation.path}:{violation.line}: {violation.message}"
            if violation.is_error:
                errors.append(Error(message, id="skeleton.E019"))
            else:
                # Non-public core surfaces are a warning first, an error in a later core.
                errors.append(Warning(message, id="skeleton.W019"))
    return errors
