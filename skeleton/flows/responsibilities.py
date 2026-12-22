"""Responsáveis da organização, aplicados somente na entrada da etapa."""

from dataclasses import dataclass
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from skeleton.access.models import AccessGroup, GroupMember, GroupRole, MemberRole
from skeleton.accounts.models import AccountType
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.context import current_context
from skeleton.tenancy.models import Membership
from skeleton.tenancy.setting_locks import require_keys_unlocked

from .assignment import Slot, active_people
from .models import FlowDraft, FlowStepAssignment
from .policies import is_flow_admin
from .services import published_spec


def humans():
    return Membership.objects.filter(
        is_active=True, user__is_active=True, user__deleted_at__isnull=True, user__account_type=AccountType.HUMAN
    )


def occupied_queues(tasks):
    """Verifica só as filas das tarefas abertas, sem carregar o diretório da organização."""
    groups = {t.candidate_group_id for t in tasks if t.candidate_group_id and not t.assignee_id}
    roles = {t.candidate_role_id for t in tasks if t.candidate_role_id and not t.assignee_id}
    inherited = list(
        GroupRole.objects.filter(role_id__in=roles, group__deleted_at__isnull=True).values_list("role_id", "group_id")
    )
    groups.update(g for _, g in inherited)
    occupied = set(
        GroupMember.objects.filter(
            group_id__in=groups, group__deleted_at__isnull=True, membership__in=humans()
        ).values_list("group_id", flat=True)
    )
    occupied.update(r for r, g in inherited if g in occupied)
    occupied.update(
        MemberRole.objects.filter(role_id__in=roles, membership__in=humans()).values_list("role_id", flat=True)
    )
    return occupied


def queued_tasks():
    """Open tasks of running processes that nobody took yet, in the current organization."""
    from .models import FlowTask
    from .policies import enabled_flow_apps

    return FlowTask.objects.filter(
        status="open",
        assignee__isnull=True,
        instance__status="running",
        instance__definition__app_label__in=enabled_flow_apps(),
    )


def unanswered_tasks(limit=50):
    """Open tasks of running processes nobody can take now (#1484): ``(task, step title, flow label)``.

    Of the current organization, the oldest first: no assignee and a queue without any active person.
    The queues are read once, by group and role, so the cost does not follow the number of tasks. Only
    for who administers the flows: the caller checks ``is_flow_admin``.
    """
    from .engine import specification_of

    waiting = queued_tasks()
    queues = list(waiting.order_by().values_list("candidate_group_id", "candidate_role_id").distinct())
    if not queues:
        return []
    occupied = occupied_queues([_Queue(group, role) for group, role in queues])
    rows = (
        waiting.exclude(candidate_group_id__in=occupied)
        .exclude(candidate_role_id__in=occupied)
        .select_related("instance__definition")
        .defer("instance__data", "instance__sensitive_data")
        .order_by("created_at", "sysid")[:limit]
    )
    found = []
    for row in rows:
        spec = specification_of(row.instance.definition)
        found.append((row, spec.step(row.step_key).title if spec.has_step(row.step_key) else "", spec.label))
    return found


@dataclass(frozen=True)
class _Queue:
    """What ``occupied_queues`` reads of a task, for a queue without any task at hand."""

    candidate_group_id: UUID | None
    candidate_role_id: UUID | None
    assignee_id: None = None


def configurable(spec, step):
    return step.kind in ("task", "approval") and (
        step.assignees_configurable or FlowDraft.objects.filter(key=spec.key, published_version__isnull=False).exists()
    )


def recipients(groups, people, mode):
    existing = AccessGroup.objects.filter(pk__in=groups)
    members = GroupMember.objects.filter(group__in=existing, membership__in=humans()).order_by("membership__user_id")
    by_group = {}
    for group, user in members.values_list("group_id", "membership__user_id"):
        by_group.setdefault(str(group), []).append(user)
    users = active_people(people)
    unique = set(users).union(*by_group.values())
    slots = [Slot(user=person) for person in users]
    for group in groups:
        ids = by_group.get(str(group), [])
        if mode == "people":
            slots.extend(Slot(user=user) for user in ids)
        elif ids:
            slots.append(Slot(group=UUID(str(group))))
    return list(dict.fromkeys(slots)), len(unique)


def reach(groups, people):
    """Who a choice of groups and people reaches today: ``{user_id: group name or ""}``, in order.

    A person chosen directly comes first and keeps the empty origin, even when also in a group.
    """
    found = dict.fromkeys(active_people(people), "")
    members = (
        GroupMember.objects.filter(group_id__in=groups, group__deleted_at__isnull=True, membership__in=humans())
        .order_by("group__name", "membership__user__first_name", "membership__user_id")
        .values_list("membership__user_id", "group__name")
    )
    for user, group in members:
        found.setdefault(user, group)
    return found


def configured_slots(spec, step):
    if not configurable(spec, step):
        return None
    row = FlowStepAssignment.objects.filter(flow_key=spec.key, step_key=step.key).first()
    if not row or not (row.groups or row.people):
        return None
    return recipients(row.groups, row.people, row.mode)[0]


def identifiers(values):
    try:
        return list(dict.fromkeys(UUID(str(value)) for value in values))
    except ValueError:
        raise ValidationError("Identificador inválido.") from None


def configure(*, actor, flow_key, step_key, groups, people, mode, expected_revision, reset=False, preview=False):
    ctx = current_context()
    if not ctx.actor or ctx.actor != getattr(actor, "pk", None) or not is_flow_admin(actor):
        raise PermissionDenied
    from .policies import require_flow_app

    spec = published_spec(flow_key)
    require_flow_app(spec.owner_app)
    try:
        step = spec.step(step_key)
    except KeyError:
        raise PermissionDenied from None
    if not configurable(spec, step):
        raise PermissionDenied
    groups, people = ([], []) if reset else (identifiers(groups), identifiers(people))
    if not reset and not (groups or people):
        raise ValidationError("Escolha um grupo ou uma pessoa.")
    if mode not in ("queue", "people") or (step.kind != "approval" and mode != "queue"):
        raise ValidationError("Modo inválido.")
    if AccessGroup.objects.filter(pk__in=groups).count() != len(groups) or active_people(people) != people:
        raise ValidationError("Grupo ou pessoa indisponível.")
    if preview:
        return recipients(groups, people, mode)[1]
    try:
        with transaction.atomic(using=ctx.using):
            require_keys_unlocked("flows.assignments", field="groups")
            keys = dict(flow_key=flow_key, step_key=step_key)
            row = FlowStepAssignment.objects.select_for_update().filter(**keys).first()
            if type(expected_revision) is not int or expected_revision != (row.revision if row else 0):
                raise ConcurrentUpdate("Configuração alterada.")
            if not row:
                row = FlowStepAssignment(organization_id=ctx.organization_id, **keys)
            row.groups, row.people, row.mode = list(map(str, groups)), list(map(str, people)), mode
            row.save()
    except IntegrityError as exc:
        raise ConcurrentUpdate("Configuração alterada.") from exc
