"""Who has access and through what (#1485): the reads behind the people, group and role screens.

Everything here answers for the current organization and explains the decision the policies
take: the table permissions of a person come from ``policies.table_permissions`` (the same roles,
catalog and rules of every request), and this module only adds where each one comes from. It
never decides access, never opens ``system_context`` and gives labels, never keys.

The screens call it after requiring ``access.manage`` (or ``members.view`` for names of roles and
groups). Every function reads a fixed number of times whatever the number of people or roles.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db.models import Q
from django.utils.translation import gettext, gettext_lazy

from .capabilities import BUILTIN_ROLES, privileged_role

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from skeleton.tenancy.models import Membership

    from .models import AccessGroup, Role

# The order and the words of the actions on the screens.
ACTION_LABELS = {
    "read": gettext_lazy("Ver"),
    "create": gettext_lazy("Criar"),
    "update": gettext_lazy("Editar"),
    "delete": gettext_lazy("Excluir"),
    "restore": gettext_lazy("Restaurar excluídos"),
    "manage_access": gettext_lazy("Mudar quem tem acesso"),
    "audit": gettext_lazy("Ver o histórico"),
}
NO_ROLE = "no_role"
APP_OFF = "app_off"


def join_words(words: Iterable[Any]) -> str:
    """ "Ver, criar e editar": a list as a sentence says it."""
    items = [str(word) for word in words]
    if len(items) < 2:
        return "".join(items)
    return gettext("%(first)s e %(last)s") % {"first": ", ".join(items[:-1]), "last": items[-1]}


def actions_text(actions: Iterable[str]) -> str:
    held = set(actions)
    if held >= set(ACTION_LABELS):
        return gettext("Tudo")
    words = [str(label) for action, label in ACTION_LABELS.items() if action in held]
    text = join_words(word if index == 0 else word[:1].lower() + word[1:] for index, word in enumerate(words))
    return text


@dataclass(frozen=True, slots=True)
class AccessRow:
    """What a person, group or role may do in some tables of one app, and through what."""

    app_label: str
    app: str
    tables: tuple[str, ...]
    actions: tuple[str, ...]
    sources: tuple[str, ...]
    blocked: str = ""  # Why nothing is seen: NO_ROLE, APP_OFF or "".
    keys: tuple[str, ...] = ()

    @property
    def access(self) -> str:
        return gettext("Não vê") if self.blocked else actions_text(self.actions)

    @property
    def tables_text(self) -> str:
        return join_words(self.tables)

    @property
    def sources_text(self) -> str:
        if self.blocked == APP_OFF:
            return gettext("Aplicativo desligado")
        if self.blocked == NO_ROLE:
            return gettext("Nenhum papel ou grupo permite ver")
        return join_words(self.sources)


@dataclass(frozen=True, slots=True)
class Holdings:
    """The live roles and groups of one membership, as the screens show them."""

    roles: tuple[Role, ...]
    groups: tuple[AccessGroup, ...]
    group_roles: Mapping[UUID, tuple[Role, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChangeRow:
    """One table of the preview of a change: what is gained, lost or kept."""

    table: str
    app: str
    text: str
    detail: str
    kind: str  # gain, lose, same


def exposed_tables() -> dict[str, tuple[str, str, str]]:
    """``{model_label: (app_label, app name, table name)}`` of every table that takes permissions."""
    from django.apps import apps

    from skeleton.common.models import SecuredRecord
    from skeleton.system.app_registry import get_app
    from skeleton.system.registry import all_specs

    names: dict[str, str] = {}
    tables = {}
    for spec in all_specs():
        if not spec.expose_api or not issubclass(spec.model, SecuredRecord):
            continue
        app_label = spec.model._meta.app_label
        if app_label not in names:
            try:
                names[app_label] = str(get_app(app_label).label)
            except KeyError:
                names[app_label] = str(apps.get_app_config(app_label).verbose_name)
        label = str(spec.label or spec.model._meta.verbose_name_plural)
        tables[spec.model._meta.label_lower] = (app_label, names[app_label], label)
    return tables


def closed_apps() -> frozenset[str]:
    """Apps that do not answer in this organization now; a table outside the registry always does."""
    from skeleton.system.applications import application_states

    return frozenset(label for label, state in application_states().items() if not state["effective"])


def holdings(memberships: Iterable[Membership]) -> dict[UUID, Holdings]:
    """The live roles and groups of each membership: four queries for any number of people."""
    from .models import GroupMember, GroupRole, MemberRole

    ids = [membership.pk for membership in memberships]
    roles: dict[UUID, list[Role]] = defaultdict(list)
    for link in (
        MemberRole.objects.filter(membership_id__in=ids, role__deleted_at__isnull=True)
        .select_related("role")
        .order_by("role__name", "pk")
    ):
        roles[link.membership_id].append(link.role)
    groups: dict[UUID, list[AccessGroup]] = defaultdict(list)
    for member in (
        GroupMember.objects.filter(membership_id__in=ids, group__deleted_at__isnull=True)
        .select_related("group")
        .order_by("group__name", "pk")
    ):
        groups[member.membership_id].append(member.group)
    group_ids = {group.pk for items in groups.values() for group in items}
    group_roles: dict[UUID, list[Role]] = defaultdict(list)
    if group_ids:
        for grant in (
            GroupRole.objects.filter(group_id__in=group_ids, role__deleted_at__isnull=True)
            .select_related("role")
            .order_by("role__name", "pk")
        ):
            group_roles[grant.group_id].append(grant.role)
    return {
        pk: Holdings(
            tuple(roles[pk]),
            tuple(groups[pk]),
            {group.pk: tuple(group_roles[group.pk]) for group in groups[pk]},
        )
        for pk in ids
    }


def _role_pairs(role_ids: Iterable[UUID]) -> dict[UUID, set[tuple[str, str]]]:
    from .models import TablePermission

    pairs: dict[UUID, set[tuple[str, str]]] = defaultdict(set)
    rows = TablePermission.objects.filter(
        role_id__in=list(role_ids), table__available=True, table__deleted_at__isnull=True
    ).values_list("role_id", "table__model_label", "action")
    for role_id, label, action in rows:
        if label is not None:
            pairs[role_id].add((label, action))
    return pairs


def _rows(sources: Iterable[tuple[Role, str]], *, truth: frozenset[tuple[str, str]] | None) -> list[AccessRow]:
    """Rows of one app each, from ``(role, "Papel X")``; ``truth`` is what the policies answer.

    Tables of an app with the same actions and the same sources share a row.
    """
    listed = list(sources)
    pairs = _role_pairs({role.pk for role, _ in listed})
    by_table: dict[str, tuple[set[str], list[str]]] = {}
    for role, text in listed:
        for label, action in pairs.get(role.pk, ()):
            if truth is not None and (label, action) not in truth:
                continue
            actions, texts = by_table.setdefault(label, (set(), []))
            actions.add(action)
            if text not in texts:
                texts.append(text)
    grouped: dict[tuple[Any, ...], list[tuple[str, str]]] = defaultdict(list)
    names: dict[str, str] = {}
    closed = closed_apps()
    for label, (app_label, app, table) in exposed_tables().items():
        names[app_label] = app
        actions, texts = by_table.get(label, (set(), []))
        if app_label in closed:
            key: tuple[Any, ...] = (app_label, APP_OFF, (), ())
            if not actions:
                continue  # Nothing would be seen with the app on either: not worth a line.
        elif not actions:
            key = (app_label, NO_ROLE, (), ())
        else:
            ordered = tuple(action for action in ACTION_LABELS if action in actions)
            key = (app_label, "", ordered, tuple(texts))
        grouped[key].append((table, label))
    rows = [
        AccessRow(
            app_label,
            names[app_label],
            tuple(sorted(table for table, _ in tables)),
            actions,
            texts,
            blocked,
            tuple(label for _, label in tables),
        )
        for (app_label, blocked, actions, texts), tables in grouped.items()
    ]
    return sorted(rows, key=lambda row: (bool(row.blocked), row.app.casefold(), row.tables))


def _role_text(role: Role) -> str:
    return gettext("Papel %(role)s") % {"role": role.name}


def member_access(membership: Membership, held: Holdings | None = None) -> list[AccessRow]:
    """What the person may do in each app and through what; the policies decide, this explains."""
    from .policies import table_permissions

    held = held or holdings([membership])[membership.pk]
    sources = [(role, _role_text(role)) for role in held.roles]
    for group in held.groups:
        text = gettext("Grupo %(group)s") % {"group": group.name}
        sources.extend((role, text) for role in held.group_roles.get(group.pk, ()))
    return _rows(sources, truth=table_permissions(membership.user))


def group_access(roles: Iterable[Role]) -> list[AccessRow]:
    """What a group permits by its roles; only what is permitted."""
    return [row for row in _rows([(role, _role_text(role)) for role in roles], truth=None) if not row.blocked]


def administration_rows(held: Holdings) -> list[tuple[str, str]]:
    """``(what, through what)`` of each builtin role that administers the organization."""
    rows = []
    for role in held.roles:
        if privileged_role(role):
            rows.append((str(BUILTIN_ROLES[role.code].description), _role_text(role)))
    for group in held.groups:
        for role in held.group_roles.get(group.pk, ()):
            if privileged_role(role):
                rows.append(
                    (str(BUILTIN_ROLES[role.code].description), gettext("Grupo %(group)s") % {"group": group.name})
                )
    return rows


def compare_access(before: Iterable[AccessRow], after: Iterable[AccessRow]) -> list[ChangeRow]:
    """What a change of roles and groups gives and takes, table by table: gains, losses, the rest."""

    def flat(rows: Iterable[AccessRow]) -> dict[str, tuple[str, set[str], str]]:
        return {
            key: (row.app, set(row.actions), row.sources_text) for row in rows if not row.blocked for key in row.keys
        }

    old, new = flat(before), flat(after)
    names = {key: table for key, (_, _, table) in exposed_tables().items()}
    changes = []
    for key in sorted({*old, *new}, key=lambda item: names.get(item, item)):
        app, had, came = old.get(key, ("", set(), ""))
        app_after, has, comes = new.get(key, ("", set(), ""))
        gained, lost = has - had, had - has
        app = app_after or app
        table = names.get(key, key)
        if gained:
            changes.append(ChangeRow(table, app, _change_text("gain", gained), comes, "gain"))
        if lost:
            changes.append(ChangeRow(table, app, _change_text("lose", lost), came, "lose"))
        if not gained and not lost:
            changes.append(ChangeRow(table, app, gettext("Não muda"), comes, "same"))
    order = {"gain": 0, "lose": 1, "same": 2}
    return sorted(changes, key=lambda change: order[change.kind])


def _change_text(kind: str, actions: set[str]) -> str:
    if actions >= set(ACTION_LABELS):
        return gettext("Passa a poder tudo") if kind == "gain" else gettext("Perde todo o acesso")
    text = actions_text(actions)
    text = text[:1].lower() + text[1:]
    if kind == "gain":
        return gettext("Passa a %(actions)s") % {"actions": text}
    return gettext("Deixa de %(actions)s") % {"actions": text}


def useful_roles() -> frozenset[UUID]:
    """Roles that open something today: a table of an app that is on, or the administration."""
    from .models import Role, TablePermission

    closed = closed_apps()
    found = {
        role_id
        for role_id, label in TablePermission.objects.filter(
            table__available=True, table__deleted_at__isnull=True, role__deleted_at__isnull=True
        )
        .values_list("role_id", "table__model_label")
        .distinct()
        if label is not None and label.split(".", 1)[0] not in closed
    }
    privileged = [code for code, role in BUILTIN_ROLES.items() if role.capabilities]
    found.update(Role.objects.filter(is_builtin=True, code__in=privileged).values_list("pk", flat=True))
    return frozenset(found)


def with_access(role_ids: Iterable[UUID]) -> Q:
    """The condition on ``Membership`` of who holds one of ``role_ids``, directly or by a group."""
    from .models import GroupMember, GroupRole, MemberRole

    ids = list(role_ids)
    groups = GroupRole.objects.filter(role_id__in=ids, group__deleted_at__isnull=True).values("group_id")
    return Q(pk__in=MemberRole.objects.filter(role_id__in=ids).values("membership_id")) | Q(
        pk__in=GroupMember.objects.filter(group_id__in=groups).values("membership_id")
    )


def role_line(role: Role, pairs: Iterable[tuple[str, str]] = ()) -> str:
    """One line of what a role allows: its description, the builtin's, or the apps it opens."""
    if role.description.strip():
        return " ".join(role.description.split())
    if role.is_builtin and role.code in BUILTIN_ROLES:
        return str(BUILTIN_ROLES[role.code].description)
    tables = exposed_tables()
    apps = sorted({tables[label][1] for label, _ in pairs if label in tables}, key=str.casefold)
    if not apps:
        return gettext("Ainda não permite nada")
    return gettext("Acesso a %(apps)s") % {"apps": join_words(apps)}


def role_lines(roles: Iterable[Role]) -> dict[UUID, str]:
    """``role_line`` of each role, with the permissions of those without a description read once."""
    items = list(roles)
    silent = [role.pk for role in items if not role.description.strip() and not role.is_builtin]
    pairs = _role_pairs(silent) if silent else {}
    return {role.pk: role_line(role, pairs.get(role.pk, ())) for role in items}


def role_holders(role: Role) -> list[tuple[Membership, str]]:
    """Who has the role and how, by name of the account: ``(membership, "Direto e pelo grupo X")``."""
    from skeleton.tenancy.models import Membership

    from .models import GroupMember, GroupRole, MemberRole

    direct = set(MemberRole.objects.filter(role=role).values_list("membership_id", flat=True))
    names = dict(
        GroupRole.objects.filter(role=role, group__deleted_at__isnull=True).values_list("group_id", "group__name")
    )
    groups: dict[UUID, list[str]] = defaultdict(list)
    for group_id, membership_id in GroupMember.objects.filter(group_id__in=list(names)).values_list(
        "group_id", "membership_id"
    ):
        groups[membership_id].append(names[group_id])
    members = (
        Membership.objects.filter(pk__in={*direct, *groups}, is_active=True)
        .select_related("user__profile")
        .order_by("user__email")
    )
    found = []
    for membership in members:
        by_group = sorted(groups.get(membership.pk, ()), key=str.casefold)
        if by_group and membership.pk in direct:
            text = gettext("Direto e pelo grupo %(group)s") % {"group": join_words(by_group)}
        elif by_group:
            text = gettext("Pelo grupo %(group)s") % {"group": join_words(by_group)}
        else:
            text = gettext("Direto")
        found.append((membership, text))
    return found


def active_members() -> QuerySet[Membership]:
    """People who are in the organization now, with the account and the profile for their names."""
    from skeleton.tenancy.models import Membership

    return Membership.objects.filter(
        is_active=True, user__is_active=True, user__deleted_at__isnull=True
    ).select_related("user__profile")
