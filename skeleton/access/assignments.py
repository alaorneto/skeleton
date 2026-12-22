"""Changes to a whole set of links at once (#1485): a person's roles and groups, a group, a role.

The screens show a person, a group or a role as one page, so the change is one operation: the
difference between what is there and what was sent, in one transaction under the organization
lock, through the same rules as ``skeleton.access.services`` (one link at a time, still used by
the REST API). There is no revision of a set, so the page carries a version of it, a digest of the
record's revision and of the live links: another change in between answers ``ConcurrentUpdate``
and nothing is written. Everything here requires ``access.manage`` in the service itself, except
bringing a former member back, which is the people manager's work.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.text import slugify
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.context import current_context

from . import services
from .capabilities import ACCESS_MANAGE, BUILTIN_CODES, INVITATIONS_MANAGE, MEMBERS_MANAGE, require_capability

if TYPE_CHECKING:
    from skeleton.accounts.models import User
    from skeleton.tenancy.models import Membership

    from .models import AccessGroup, Role

BATCH_LIMIT = 50


def _digest(*parts: Any) -> str:
    return hashlib.sha256("\n".join(str(part) for part in parts).encode()).hexdigest()


def _same(expected: str, current: str) -> None:
    if expected != current:
        raise ConcurrentUpdate("The set of links changed.")


def _own(records: Iterable[Any]) -> list[Any]:
    """Distinct live records of the current organization, as every relation of a link must be."""
    found = {record.pk: record for record in records}
    for record in found.values():
        services._tenant_relation(record)
    return list(found.values())


# --- A person's roles and groups ---------------------------------------------------------------


def member_access_version(membership: Membership) -> str:
    """A version of the person's direct roles and groups, for the page that edits them."""
    from .models import GroupMember, MemberRole

    membership_revision = type(membership).objects.filter(pk=membership.pk).values_list("revision", flat=True).first()
    roles = MemberRole.objects.filter(membership=membership).order_by("pk").values_list("pk", flat=True)
    groups = GroupMember.objects.filter(membership=membership).order_by("pk").values_list("pk", flat=True)
    return _digest(membership_revision, "roles", *roles, "groups", *groups)


def set_member_access(
    membership: Membership,
    *,
    user: User,
    roles: Iterable[Role],
    groups: Iterable[AccessGroup],
    expected_version: str,
) -> bool:
    """Leave the person with exactly these direct roles and groups; whether anything changed.

    One transaction: roles and groups change together or not at all, and the last administrator
    of the organization stays (``LastAdministrator``).
    """
    from .models import GroupMember, MemberRole

    with services.organization_lock(user, capability=ACCESS_MANAGE) as organization:
        services._tenant_relation(membership)
        _same(expected_version, member_access_version(membership))
        wanted_roles = {role.pk: role for role in _own(roles)}
        wanted_groups = {group.pk: group for group in _own(groups)}
        changed = False
        for link in MemberRole.objects.filter(membership=membership):
            if wanted_roles.pop(link.role_id, None) is None:
                link.delete()
                changed = True
        for member in GroupMember.objects.filter(membership=membership):
            if wanted_groups.pop(member.group_id, None) is None:
                member.delete()
                changed = True
        for role in wanted_roles.values():
            MemberRole(organization=organization, membership=membership, role=role).save()
            changed = True
        for group in wanted_groups.values():
            GroupMember(organization=organization, membership=membership, group=group).save()
            changed = True
        services.ensure_last_admin()
        return changed


@dataclass(frozen=True, slots=True)
class AccessPreview:
    before: tuple[Any, ...]
    after: tuple[Any, ...]
    administration_before: tuple[tuple[str, str], ...]
    administration_after: tuple[tuple[str, str], ...]


class _Undo(Exception):
    pass


def preview_member_access(
    membership: Membership,
    *,
    user: User,
    roles: Iterable[Role],
    groups: Iterable[AccessGroup],
    expected_version: str,
) -> AccessPreview:
    """What ``set_member_access`` would give and take, answered by the real policies.

    The change runs for real inside a savepoint, the policies answer for the person, and the
    savepoint is rolled back: no row, audit event or notice stays, and no second reading of the
    access rules exists. The same refusals as the change itself come out here.
    """
    from . import overview

    held = overview.holdings([membership])[membership.pk]
    before = tuple(overview.member_access(membership, held))
    administration_before = tuple(overview.administration_rows(held))
    result: list[AccessPreview] = []
    try:
        with transaction.atomic():
            set_member_access(membership, user=user, roles=roles, groups=groups, expected_version=expected_version)
            held = overview.holdings([membership])[membership.pk]
            result.append(
                AccessPreview(
                    before,
                    tuple(overview.member_access(membership, held)),
                    administration_before,
                    tuple(overview.administration_rows(held)),
                )
            )
            raise _Undo
    except _Undo:
        return result[0]


def bring_back_member(
    membership: Membership,
    *,
    user: User,
    role: Role,
    groups: Iterable[AccessGroup] = (),
    expected_revision: int,
) -> Membership:
    """A former member returns with a new role and, for who manages access, groups.

    The same power as an invitation: a delegated manager gives only a role without capabilities
    and no group. The old roles, groups and direct accesses are not restored.
    """
    from skeleton.tenancy.models import Membership as MembershipModel

    from .models import GroupMember

    require_capability(user, INVITATIONS_MANAGE)
    chosen = _own(groups)
    if chosen:
        require_capability(user, ACCESS_MANAGE)
    with services.organization_lock(user, capability=MEMBERS_MANAGE) as organization:
        current = (
            MembershipModel.objects.with_deleted()
            .select_for_update(of=("self",))
            .select_related("user")
            .filter(pk=membership.pk, organization_id=current_context().organization_id)
            .first()
        )
        if current is None:
            raise ValidationError(gettext("Vínculo indisponível."))
        if current.revision != expected_revision:
            raise ConcurrentUpdate("The membership changed.")
        if current.is_active and current.deleted_at is None:
            raise ValidationError({"email": gettext("Esta pessoa já faz parte da organização.")})
        services.require_service_account_manager(user, current)
        services.require_unprivileged_target(user, role=role)
        restored = services.admit_member(organization=organization, user=current.user, role=role)
        for group in chosen:
            if not GroupMember.objects.filter(group=group, membership=restored).exists():
                GroupMember(organization=organization, membership=restored, group=group).save()
        return restored


# --- Groups ------------------------------------------------------------------------------------


def generated_code(model: Any, name: str, *, fallback: str, reserved: Iterable[str] = ()) -> str:
    """A code from the name, unique among the live ones: "Atendimento" gives ``atendimento``."""
    base = slugify(name)[:56].strip("-") or fallback
    taken = {*reserved, *model.objects.filter(code__startswith=base).values_list("code", flat=True)}
    code, number = base, 2
    while code in taken:
        code = f"{base}-{number}"
        number += 1
    return code


def group_version(group: AccessGroup) -> str:
    from .models import AccessGroup as Group
    from .models import GroupRole

    revision = Group.objects.filter(pk=group.pk).values_list("revision", flat=True).first()
    roles = GroupRole.objects.filter(group=group).order_by("pk").values_list("pk", flat=True)
    return _digest(revision, "roles", *roles)


def save_group(
    group: AccessGroup | None,
    *,
    user: User,
    name: str,
    description: str,
    roles: Iterable[Role],
    members: Sequence[Membership] = (),
    expected_version: str = "",
) -> AccessGroup:
    """Create a group with its roles and people, or change its name, description and roles.

    A group of an app's access profile refuses the change (``ManagedRecord``). ``members`` is
    only for a new group; an existing one gains people by ``add_group_members``.
    """
    from .models import AccessGroup as Group
    from .models import GroupMember, GroupRole

    with services.organization_lock(user, capability=ACCESS_MANAGE) as organization:
        wanted = {role.pk: role for role in _own(roles)}
        if group is None:
            group = Group(
                organization=organization,
                code=generated_code(Group, name, fallback="grupo"),
                name=name,
                description=description,
            )
            group.save()
        else:
            services._tenant_relation(group)
            services.require_unmanaged(group)
            _same(expected_version, group_version(group))
            if (group.name, group.description) != (name, description):
                group.name, group.description = name, description
                group.save(update_fields={"name", "description"})
        for link in GroupRole.objects.filter(group=group):
            if wanted.pop(link.role_id, None) is None:
                link.delete()
        for role in wanted.values():
            GroupRole(organization=organization, group=group, role=role).save()
        for membership in _own(members):
            GroupMember(organization=organization, group=group, membership=membership).save()
        services.ensure_last_admin()
        return group


@dataclass(slots=True)
class BatchResult:
    """What a batch did, one record at a time: who changed and who did not, with the reason."""

    done: list[Any] = field(default_factory=list)
    refused: list[tuple[Any, str]] = field(default_factory=list)


def add_group_members(group: AccessGroup, *, user: User, memberships: Sequence[Membership]) -> BatchResult:
    """Put several people in a group; each one in its own savepoint, so one refusal keeps the others."""
    if len(memberships) > BATCH_LIMIT:
        raise ValidationError(gettext("Escolha no máximo %(max)d pessoas por vez.") % {"max": BATCH_LIMIT})
    result = BatchResult()
    with services.organization_lock(user, capability=ACCESS_MANAGE):
        services._tenant_relation(group)
        for membership in memberships:
            try:
                with transaction.atomic():
                    services.add_group_member(user=user, data={"group": group, "membership": membership})
            except ValidationError as error:
                result.refused.append((membership, " ".join(error.messages)))
            else:
                result.done.append(membership)
    return result


# --- Roles and their permissions ---------------------------------------------------------------


def role_tables(role: Role | None) -> list[Any]:
    """The tables of a role's grid: those of apps that are on, and those the role already opens."""
    from skeleton.system.models import TableDefinition

    from .models import TablePermission
    from .overview import closed_apps, exposed_tables

    names = exposed_tables()
    closed = closed_apps()
    held: set[Any] = set()
    if role is not None:
        held = set(TablePermission.objects.filter(role=role).values_list("table_id", flat=True))
    tables: dict[str, Any] = {}
    for table in TableDefinition.objects.filter(model_label__in=list(names), available=True).order_by("pk"):
        if table.model_label in tables:
            continue
        if table.pk in held or names[table.model_label][0] not in closed:
            tables[table.model_label] = table
    return sorted(
        tables.values(),
        key=lambda table: (names[table.model_label][1].casefold(), names[table.model_label][2].casefold()),
    )


def role_version(role: Role | None, tables: Iterable[Any]) -> str:
    """A version of the role, its permissions and the tables the grid showed."""
    from .models import Role as RoleModel
    from .models import TablePermission

    shown = sorted(str(table.pk) for table in tables)
    if role is None:
        return _digest("new", *shown)
    revision = RoleModel.objects.filter(pk=role.pk).values_list("revision", flat=True).first()
    permissions = TablePermission.objects.filter(role=role).order_by("pk").values_list("pk", flat=True)
    return _digest(revision, "tables", *shown, "permissions", *permissions)


def save_role(
    role: Role | None,
    *,
    user: User,
    name: str,
    description: str,
    permissions: Mapping[UUID, Iterable[str]],
    expected_version: str,
) -> Role:
    """Create or change a role and its grid of permissions in one operation.

    ``permissions`` is ``{table sysid: actions}`` of the grid; only the tables the grid shows
    change. A role of an app's access profile refuses the change; the administrator's
    permissions come from the reconciliation and stay out of the grid.
    """
    from .models import Role as RoleModel
    from .models import TablePermission

    with services.organization_lock(user, capability=ACCESS_MANAGE) as organization:
        tables = {table.pk: table for table in role_tables(role)}
        _same(expected_version, role_version(role, tables.values()))
        wanted = {(table_id, action) for table_id, actions in permissions.items() for action in actions}
        for table_id, action in wanted:
            if table_id not in tables:
                raise ValidationError(gettext("Essa tabela ou ação não aceita permissões."))
            services._eligible_table(tables[table_id], action)
        if role is None:
            role = RoleModel(
                organization=organization,
                code=generated_code(RoleModel, name, fallback="papel", reserved=BUILTIN_CODES),
                name=name,
                description=description,
            )
            role.save()
        else:
            services._tenant_relation(role)
            services.require_unmanaged(role)
            if (role.name, role.description) != (name, description):
                role.name, role.description = name, description
                role.save(update_fields={"name", "description"})
        if role.is_builtin and role.code == "organization_admin":
            if wanted:
                raise ValidationError(gettext("O administrador já pode tudo: as permissões dele não mudam."))
            return role
        for permission in TablePermission.objects.filter(role=role, table_id__in=list(tables)):
            key = (permission.table_id, permission.action)
            if key in wanted:
                wanted.discard(key)
            else:
                permission.delete()
        for table_id, action in sorted(wanted, key=lambda item: (str(item[0]), item[1])):
            TablePermission(organization=organization, role=role, table=tables[table_id], action=action).save()
        services.ensure_last_admin()
        return role


# --- Accesses to one record --------------------------------------------------------------------


def revoke_record_grants(grants: Sequence[Any], *, user: User, revisions: Mapping[UUID, int]) -> None:
    """Take back the accesses of one person, group or role to one record; each with its own revision."""
    from .models import RecordGrant

    with services.organization_lock(user, capability=ACCESS_MANAGE):
        for grant in grants:
            locked = RecordGrant.objects.select_for_update().filter(pk=grant.pk).first()
            if locked is None or locked.revision != revisions.get(grant.pk):
                raise ConcurrentUpdate("The record grant changed.")
            services.revoke_link(locked, user=user)
