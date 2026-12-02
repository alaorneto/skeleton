"""System checks for organization setup wizard steps (skeleton.E060, #1106)."""

from uuid import UUID

from django.core.checks import Error, register
from django.core.exceptions import ValidationError
from django.urls import NoReverseMatch, reverse

from ..app_registry import get_app
from ..presentation.model_validation import _validate_application_routes
from ..registry import get_spec
from ..setup_wizard import all_setup_steps


@register()
def setup_wizard_checks(app_configs=None, **kwargs):
    from skeleton.access.capabilities import BUILTIN_ROLES
    from skeleton.access.policies import ACTIONS

    known_capabilities = frozenset().union(*(role.capabilities for role in BUILTIN_ROLES.values()))
    errors = []
    route_cache = {}

    for step in all_setup_steps():
        try:
            manifest = get_app(step.owner_app)
        except KeyError:
            errors.append(
                Error(
                    f"Setup step {step.code!r}: owner_app {step.owner_app!r} is not a registered app.",
                    hint="Register the app manifest before calling register_setup_step(). See docs/checks.md.",
                    id="skeleton.E060",
                )
            )
            continue
        if step.owner_app not in route_cache:
            try:
                route_cache[step.owner_app] = _validate_application_routes(manifest)
            except ValidationError:
                route_cache[step.owner_app] = None
        routes = route_cache[step.owner_app]
        try:
            if routes is None:
                raise NoReverseMatch()
            reverse(step.url_name, urlconf=routes, kwargs={"organization_id": UUID(int=1)})
        except NoReverseMatch:
            errors.append(
                Error(
                    f"Setup step {step.code!r}: url_name {step.url_name!r} does not resolve in {step.owner_app!r}.",
                    hint="Point SetupStep.url_name to a tenant route of the owning app accepting only "
                    "organization_id. See docs/extending.md and docs/checks.md.",
                    id="skeleton.E060",
                )
            )
        if step.capability and step.capability not in known_capabilities:
            errors.append(
                Error(
                    f"Setup step {step.code!r}: unknown capability {step.capability!r}.",
                    hint="Use a known organizational capability or leave capability empty. See docs/checks.md.",
                    id="skeleton.E060",
                )
            )
        if step.table_key:
            try:
                get_spec(step.table_key)
            except KeyError:
                errors.append(
                    Error(
                        f"Setup step {step.code!r}: unknown table_key {step.table_key!r}.",
                        hint="Use a registered TableSpec label or leave table_key empty. See docs/checks.md.",
                        id="skeleton.E060",
                    )
                )
            if step.action not in ACTIONS:
                errors.append(
                    Error(
                        f"Setup step {step.code!r}: unknown table action {step.action!r}.",
                        hint="Use a valid table action (read, create, update, delete, restore, manage_access, audit). "
                        "See docs/checks.md.",
                        id="skeleton.E060",
                    )
                )
    return errors
