"""Who uses each app (#1486): people by access profile, and by the roles that open its tables.

Reads only, for the current organization, over the same links the policies read. "Uses" leaves out
two groups: who has access only because they administer the organization (the ``organization_admin``
role opens every table) and accounts that are not a person. ``None`` people means the app has no
table that takes permissions: roles do not decide who uses it.

The screens call it after requiring ``members.view`` or ``access.manage`` (``may_see_people``); the
names of the people come only with one of them. A fixed number of queries whatever the number of
apps, profiles or people. It never opens ``system_context`` and never decides access.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db.models import Count, F, Window
from django.db.models.functions import RowNumber

from .capabilities import ACCESS_MANAGE, MEMBERS_VIEW, capabilities_for

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from skeleton.accounts.models import User
    from skeleton.tenancy.models import Membership

    from .models import AccessGroup

NAMES = 3


@dataclass(frozen=True, slots=True)
class ProfileUse:
    """One access profile of the app: its managed group and who is in it."""

    profile_id: str
    label: str
    description: str
    group: AccessGroup | None  # None until the reconciliation creates it.
    people: int
    first: tuple[Any, ...]  # Accounts of the first ones, by e-mail.


@dataclass(frozen=True, slots=True)
class RoleUse:
    """Another role that opens some table of the app, and how many people hold it."""

    role_id: UUID
    name: str
    people: int


@dataclass(frozen=True, slots=True)
class AppUse:
    """Everything the page of an app says about who uses it."""

    profiles: tuple[ProfileUse, ...]
    roles: tuple[RoleUse, ...]
    people: int | None


def may_see_people(user: User) -> bool:
    """Whether the person may read who uses an app: the gate of the people or of the access screens."""
    return bool({MEMBERS_VIEW, ACCESS_MANAGE} & capabilities_for(user))


def _people() -> QuerySet[Membership]:
    from skeleton.accounts.models import AccountType

    from .overview import active_members

    return active_members().filter(user__account_type=AccountType.HUMAN)


def _opening_roles(app_labels: Iterable[str]) -> dict[str, dict[UUID, str]]:
    """``{app_label: {role id: role name}}`` of the roles with some permission on the app's tables."""
    from .models import TablePermission
    from .overview import exposed_tables

    wanted = set(app_labels)
    owner = {key: app_label for key, (app_label, _, _) in exposed_tables().items() if app_label in wanted}
    found: dict[str, dict[UUID, str]] = {app_label: {} for app_label in owner.values()}
    if not owner:
        return found
    rows = (
        TablePermission.objects.filter(
            table__model_label__in=list(owner),
            table__available=True,
            table__deleted_at__isnull=True,
            role__deleted_at__isnull=True,
        )
        .exclude(role__is_builtin=True, role__code="organization_admin")
        .values_list("table__model_label", "role_id", "role__name")
        .distinct()
    )
    for key, role_id, name in rows:
        found[owner[key]][role_id] = name
    return found


def people_counts(app_labels: Iterable[str]) -> dict[str, int | None]:
    """How many people use each app; two queries for any number of apps."""
    from skeleton.common.db import count_together

    from .overview import with_access

    labels = list(dict.fromkeys(app_labels))
    opening = _opening_roles(labels)
    counted = [label for label in labels if opening.get(label)]
    totals = (
        count_together(
            *(_people().filter(with_access(opening[label])).select_related(None).values("pk") for label in counted)
        )
        if counted
        else ()
    )
    result: dict[str, int | None] = {label: 0 if label in opening else None for label in labels}
    result.update(zip(counted, totals, strict=True))
    return result


def _in_groups(groups: list[AccessGroup]) -> tuple[dict[UUID, int], dict[UUID, list[Any]]]:
    """``(people, first accounts)`` of each group: two queries for any number of groups."""
    from .models import GroupMember

    links = GroupMember.objects.filter(group__in=groups, membership__in=_people().select_related(None))
    counts = dict(links.values_list("group_id").annotate(total=Count("pk")).values_list("group_id", "total"))
    first: dict[UUID, list[Any]] = defaultdict(list)
    ranked = (
        links.annotate(
            position=Window(RowNumber(), partition_by=[F("group_id")], order_by=[F("membership__user__email"), F("pk")])
        )
        .filter(position__lte=NAMES)
        .select_related("membership__user__profile")
        .order_by("membership__user__email", "pk")
    )
    for link in ranked if counts else ():
        first[link.group_id].append(link.membership.user)
    return counts, first


def app_use(app_label: str) -> AppUse:
    """The profiles of an app with who is in each, the other roles that open it and the total."""
    from skeleton.common.db import count_together
    from skeleton.system.app_registry import get_app

    from .models import AccessGroup, Role
    from .overview import with_access

    declared = get_app(app_label).access_profiles
    groups = {
        group.profile_id: group
        for group in AccessGroup.objects.filter(
            managed_by_app=app_label, profile_id__in=[profile.id for profile in declared]
        )
    }
    counts, first = _in_groups(list(groups.values())) if groups else ({}, {})
    profiles = []
    for profile in declared:
        group = groups.get(profile.id)
        key = group.pk if group is not None else None
        profiles.append(
            ProfileUse(
                profile.id,
                profile.label,
                profile.description,
                group,
                counts.get(key, 0) if key else 0,
                tuple(first.get(key, ())) if key else (),
            )
        )
    opening = _opening_roles([app_label]).get(app_label)
    if opening is None:
        in_profiles = sum(profile.people for profile in profiles)
        return AppUse(tuple(profiles), (), in_profiles if declared else None)
    own = set(
        Role.objects.filter(managed_by_app=app_label, profile_id__in=[profile.id for profile in declared]).values_list(
            "pk", flat=True
        )
        if declared
        else ()
    )
    others = sorted(
        ((role_id, name) for role_id, name in opening.items() if role_id not in own),
        key=lambda item: item[1].casefold(),
    )

    def holding(role_ids: Iterable[UUID]) -> QuerySet[Any]:
        return _people().filter(with_access(role_ids)).select_related(None).values("pk")

    total, *each = count_together(holding(opening), *(holding([role_id]) for role_id, _ in others)) if opening else (0,)
    roles = tuple(RoleUse(role_id, name, count) for (role_id, name), count in zip(others, each, strict=True))
    return AppUse(tuple(profiles), roles, total)


def profile_groups(app_label: str) -> list[ProfileUse]:
    """The profiles whose group exists, in the order the app declares: where people may be put."""
    from skeleton.system.app_registry import get_app

    from .models import AccessGroup

    declared = get_app(app_label).access_profiles
    groups = {
        group.profile_id: group
        for group in AccessGroup.objects.filter(
            managed_by_app=app_label, profile_id__in=[profile.id for profile in declared]
        )
    }
    return [
        ProfileUse(profile.id, profile.label, profile.description, groups[profile.id], 0, ())
        for profile in declared
        if profile.id in groups
    ]


__all__ = ["AppUse", "ProfileUse", "RoleUse", "app_use", "may_see_people", "people_counts", "profile_groups"]
