"""What the actor reaches, which the OpenAPI document of ``/api/v1/`` describes (#178, #929)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

ORGANIZATION_ADMIN = "organization_admin"
TABLE_ACTIONS = ("read", "create", "update", "delete", "restore", "manage_access")


# --- Audience: what the actor reaches -------------------------------------------------------


@dataclass(frozen=True)
class Audience:
    """Union over the actor's organizations of what the schema may describe."""

    tables: Mapping[str, frozenset[str]] = field(default_factory=dict)
    capabilities: frozenset[str] = frozenset()
    organization_admin: bool = False
    applications: frozenset[str] = frozenset()
    token_scopes: frozenset[str] | None = None
    everything: bool = False
    # The platform API (#711): the platform administrator's session or a ``platform`` token.
    platform: bool = False

    def table_actions(self, key: str) -> frozenset[str]:
        if self.everything:
            return frozenset(TABLE_ACTIONS)
        return self.tables.get(key, frozenset())

    def allows_capability(self, capability: str | None) -> bool:
        if capability is None or self.everything:
            return True
        if capability == ORGANIZATION_ADMIN:
            return self.organization_admin
        return capability in self.capabilities

    def allows_scope(self, scope: str | None) -> bool:
        return scope is None or self.everything or self.token_scopes is None or scope in self.token_scopes

    def allows_application(self, app_label: str | None) -> bool:
        return app_label is None or self.everything or app_label in self.applications

    def allows_method(self, view: type, method: str) -> bool:
        if self.everything or self.token_scopes is None:
            return True
        return method in tuple(getattr(view, "token_methods", ()) or ())


def full_audience() -> Audience:
    """Everything, unfiltered: only for the contract tests, never for an HTTP request."""
    return Audience(everything=True)


def _organization_audience(user: Any) -> dict[str, Any]:
    """What ``user`` reaches in the current tenant context (materialized values only)."""
    from django.core.exceptions import PermissionDenied

    from skeleton.access.capabilities import capabilities_for
    from skeleton.access.policies import has_table_permission, is_organization_admin
    from skeleton.common.exceptions import ApplicationUnavailable
    from skeleton.common.models import SecuredRecord
    from skeleton.system.app_registry import all_apps
    from skeleton.system.applications import require_application_enabled
    from skeleton.system.record_operations import require_operation
    from skeleton.system.registry import all_specs

    def enabled(app_label: str) -> bool:
        try:
            require_application_enabled(app_label)
        except (ApplicationUnavailable, PermissionDenied):
            return False
        return True

    tables = {}
    for spec in all_specs():
        if not spec.expose_api or not issubclass(spec.model, SecuredRecord):
            continue
        if not enabled(spec.model._meta.app_label):
            continue
        actions = set()
        for action in TABLE_ACTIONS:
            if action in {"create", "update", "delete", "restore"}:
                try:
                    require_operation(spec, action)
                except PermissionDenied:
                    continue  # A declared business service without this operation always denies.
            if has_table_permission(spec.model, user=user, action=action):
                actions.add(action)
        if actions:
            tables[spec.model._meta.label_lower] = frozenset(actions)
    return {
        "tables": tables,
        "capabilities": capabilities_for(user),
        "organization_admin": is_organization_admin(user),
        "applications": frozenset(manifest.app_label for manifest in all_apps() if enabled(manifest.app_label)),
    }


def audience_for(request: Any) -> Audience:
    """The actor's audience, one read-only context per organization (an aggregate route, #74).

    A token adds its scopes to each context, so a table action outside them is absent; a token
    bound to an organization reads only that one.
    """
    from skeleton.tenancy.aggregate import for_each_organization

    token = getattr(request, "api_token", None)
    scopes = frozenset(token.scopes) if token is not None else None
    bound = token.bound_organization_id if token is not None else None
    source = token.audit_source if token is not None else "http"

    def read(organization_id: Any) -> dict[str, Any] | None:
        if bound is not None and organization_id != bound:
            return None
        return _organization_audience(request.user)

    tables: dict[str, frozenset[str]] = {}
    capabilities: set[str] = set()
    organization_admin = False
    applications: set[str] = set()
    for result in for_each_organization(
        request.user, read, source=source, request_id=request.request_id, credential_scopes=scopes
    ):
        value = result.value
        if value is None:
            continue
        for key, actions in value["tables"].items():
            tables[key] = tables.get(key, frozenset()) | actions
        capabilities |= value["capabilities"]
        organization_admin = organization_admin or value["organization_admin"]
        applications |= value["applications"]
    return Audience(
        tables=tables,
        capabilities=frozenset(capabilities),
        organization_admin=organization_admin,
        applications=frozenset(applications),
        token_scopes=scopes,
        platform=_reaches_platform(request.user, token),
    )


def _reaches_platform(user: Any, token: Any) -> bool:
    from skeleton.accounts.platform import is_platform_admin

    if token is not None:
        return token.kind == "platform"
    return is_platform_admin(user)
