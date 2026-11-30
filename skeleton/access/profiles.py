"""Access profiles declared by apps (#1059): managed roles and groups, reconciled per organization.

An app declares in its manifest the profiles it offers (``runtime.access_profiles``: a label and
table permissions on its own tables) and may add permissions on its own tables to a profile of
another app (``runtime.access_profile_contributions``). In each organization, every profile of
an **effective** app becomes a managed ``Role`` (the permissions) and a managed ``AccessGroup``
(the people) linked by a ``GroupRole``; the administrator only puts people in and out of the
group (``skeleton.access.services.require_unmanaged`` refuses everything else).

``reconcile_app_profiles`` brings one organization to that state, idempotently, under the
organization lock and through the models (the audit comes from the database triggers):

1. the permissions wanted for each profile are its own plus the contributions of effective apps;
   a contribution to a profile nobody offers stays inert;
2. a missing role or group is created; a group of the administrator with the same name is never
   taken: the managed one gets the suffix " (app)" and the reconciliation reports it;
3. missing permissions are granted and extra ones revoked (soft delete), so disabling a
   contributing app takes its permissions away in the same transaction;
4. the role of a profile whose app is no longer effective keeps no permission; its group and
   members stay for a reactivation.

Profiles never carry a capability: only builtin roles do, so putting someone in a profile's group
never gives administrative power.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.translation import gettext

from skeleton.tenancy.context import current_context

__all__ = [
    "REASON",
    "DeclaredProfile",
    "declared_profiles",
    "managed_label",
    "profile_permissions",
    "reconcile_app_profiles",
]

REASON = "app-profiles"
# The name of a managed group when the administrator already has a group with the profile's label.
GROUP_SUFFIX = " (app)"


@dataclass(frozen=True)
class DeclaredProfile:
    """One access profile of an installed app, as its manifest declares it."""

    id: str
    owner: str
    label: str
    description: str


def declared_profiles() -> dict[str, DeclaredProfile]:
    """Every profile of every installed app, by ID (unique across apps: ``skeleton.E055``)."""
    from skeleton.system.app_registry import all_apps

    return {
        profile.id: DeclaredProfile(profile.id, manifest.app_label, profile.label, profile.description)
        for manifest in all_apps()
        for profile in manifest.access_profiles
    }


def profile_permissions(effective: Iterable[str]) -> dict[str, set[tuple[str, str]]]:
    """``{profile ID: {(table_key, action)}}`` of the profiles of effective apps, with contributions.

    Only effective apps take part: a profile whose app is not effective is absent, and so is the
    contribution of an app that is not effective or names a profile nobody offers.
    """
    from skeleton.system.app_registry import all_apps

    active = set(effective)
    manifests = [manifest for manifest in all_apps() if manifest.app_label in active]
    wanted: dict[str, set[tuple[str, str]]] = {}
    for manifest in manifests:
        for profile in manifest.access_profiles:
            wanted[profile.id] = _pairs(profile.table_permissions)
    for manifest in manifests:
        for contribution in manifest.access_profile_contributions:
            if contribution.profile in wanted:
                wanted[contribution.profile] |= _pairs(contribution.table_permissions)
    return wanted


def _pairs(permissions: Iterable[Any]) -> set[tuple[str, str]]:
    return {(permission.table_key, action) for permission in permissions for action in permission.actions}


def managed_label(app_label: str | None) -> str:
    """The name of the app that offers a managed record, for "Oferecido por <app>"."""
    from skeleton.system.app_registry import get_app

    if not app_label:
        return ""
    try:
        return str(get_app(app_label).label)
    except KeyError:
        return app_label  # The app left the installation; the record keeps its origin.


def reconcile_app_profiles(*, organization_id: UUID, using: str = "default") -> list[str]:
    """Bring the managed roles and groups of one organization to the declared profiles; return notes.

    In the organization's own context (an activation by its manager, by billing or by the
    platform) it joins the caller's transaction. Without a context (the command, the catalog
    sync after ``migrate``) it opens the system context of that organization only. Another
    organization's context is refused: one transaction per organization.
    """
    context = current_context()
    if context.organization_id == organization_id:
        return _locked(organization_id)
    if context.organization_id is not None:
        raise PermissionDenied("Access profiles are reconciled in their organization's own context.")
    from skeleton.tenancy.context import system_context

    with (
        transaction.atomic(using=using),
        system_context(reason=REASON, organization_id=organization_id, using=using),
    ):
        return _locked(organization_id)


def _locked(organization_id: UUID) -> list[str]:
    from .services import organization_lock

    with organization_lock():
        return _reconcile(organization_id)


def _reconcile(organization_id: UUID) -> list[str]:
    from skeleton.system.applications import application_states, forget_application_states

    from .models import AccessGroup, GroupRole, Role

    forget_application_states()  # Read the activation this transaction has just written.
    effective = {label for label, state in application_states().items() if state["effective"]}
    declared = declared_profiles()
    wanted = profile_permissions(effective)
    roles = {role.profile_id: role for role in Role.objects.filter(profile_id__isnull=False)}
    groups = {group.profile_id: group for group in AccessGroup.objects.filter(profile_id__isnull=False)}
    notes: list[str] = []
    for profile_id in sorted(wanted):
        profile = declared[profile_id]
        role = roles.get(profile_id)
        if role is None:
            role = Role(
                organization_id=organization_id,
                code=_free_code(Role, profile_id),
                name=profile.label,
                description=profile.description,
                managed_by_app=profile.owner,
                profile_id=profile_id,
            )
            role.save()
            roles[profile_id] = role
        elif (role.name, role.description) != (profile.label, profile.description):
            role.name, role.description = profile.label, profile.description
            role.save(update_fields={"name", "description"})
        group = groups.get(profile_id)
        name = _group_name(profile, group, notes)
        if group is None:
            group = AccessGroup(
                organization_id=organization_id,
                code=_free_code(AccessGroup, profile_id),
                name=name,
                description=profile.description,
                managed_by_app=profile.owner,
                profile_id=profile_id,
            )
            group.save()
            groups[profile_id] = group
        elif (group.name, group.description) != (name, profile.description):
            group.name, group.description = name, profile.description
            group.save(update_fields={"name", "description"})
        if not GroupRole.objects.filter(group=group, role=role).exists():
            GroupRole(organization_id=organization_id, group=group, role=role).save()
    _apply_permissions(organization_id, roles, wanted)
    return notes


def _group_name(profile: DeclaredProfile, group: Any, notes: list[str]) -> str:
    """The profile's label, or the label with " (app)" when a group of the administrator has it."""
    from .models import AccessGroup

    taken = AccessGroup.objects.filter(name=profile.label, profile_id__isnull=True).exists()
    if not taken:
        return profile.label
    if group is None or group.name != profile.label + GROUP_SUFFIX:
        notes.append(
            gettext(
                "%(profile)s: já existe um grupo %(name)s da organização; o grupo do aplicativo se chama %(managed)s."
            )
            % {"profile": profile.id, "name": profile.label, "managed": profile.label + GROUP_SUFFIX}
        )
    return profile.label + GROUP_SUFFIX


def _free_code(model: Any, profile_id: str) -> str:
    """A live code for a new managed record: the profile ID as a slug, with a suffix when taken."""
    base = profile_id.replace(".", "-").replace("_", "-")[:56]
    for candidate in (base, *(f"{base}-app{index or ''}" for index in range(10))):
        if not model.objects.filter(code=candidate).exists():
            return candidate
    raise PermissionDenied("No free code for the access profile.")  # Ten taken variants: refuse, never guess.


def _apply_permissions(organization_id: UUID, roles: dict[str, Any], wanted: dict[str, set[tuple[str, str]]]) -> None:
    """Grant what each managed role lacks and revoke what it no longer has, in a fixed order."""
    from skeleton.common.models import SecuredRecord
    from skeleton.system.models import TableDefinition
    from skeleton.system.registry import get_spec

    from .models import TablePermission
    from .policies import ACTIONS

    labels = {table_key for pairs in wanted.values() for table_key, _ in pairs}
    tables: dict[str, Any] = {}
    for table in TableDefinition.objects.filter(model_label__in=labels, available=True).order_by("sysid"):
        tables.setdefault(table.model_label, table)

    def eligible(table_key: str, action: str) -> bool:
        try:
            spec = get_spec(table_key)
        except KeyError:
            return False
        return table_key in tables and spec.expose_api and issubclass(spec.model, SecuredRecord) and action in ACTIONS

    existing: dict[UUID, dict[tuple[UUID, str], Any]] = {}
    for permission in TablePermission.objects.filter(role__in=list(roles.values())):
        existing.setdefault(permission.role_id, {})[(permission.table_id, permission.action)] = permission
    for profile_id in sorted(roles):
        role = roles[profile_id]
        want = {
            (tables[table_key].pk, action)
            for table_key, action in wanted.get(profile_id, ())
            if eligible(table_key, action)
        }
        have = existing.get(role.pk, {})
        for table_id, action in sorted(want - set(have), key=str):
            TablePermission(organization_id=organization_id, role=role, table_id=table_id, action=action).save()
        for key in sorted(set(have) - want, key=str):
            have[key].delete()
