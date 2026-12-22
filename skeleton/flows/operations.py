"""Operations panel of an organization's flows (#408): what needs action now.

Only who administers flows (the organization administrator or ``flows.manage``) reads it. The
panel counts failed instances and open tasks without an assignee, overdue or due within a day,
and lists the most recent of each, in a fixed number of queries whatever the number of
instances. It carries identifiers, states and dates only: never form values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.utils import timezone

LIST_LIMIT = 50
DUE_SOON = timedelta(hours=24)


@dataclass(frozen=True)
class OperationsCounts:
    failed: int
    unassigned: int
    overdue: int
    due_soon: int


@dataclass(frozen=True)
class OperationsInstance:
    sysid: UUID
    flow_key: str
    flow_version: int
    number: str
    status: str
    updated_at: datetime
    flow_label: str = ""
    revision: int = 0


@dataclass(frozen=True)
class OperationsTask:
    sysid: UUID
    instance_id: UUID
    flow_key: str
    step_key: str
    kind: str
    assignee_id: UUID | None
    due_at: datetime | None
    created_at: datetime
    flow_label: str = ""
    step_label: str = ""
    number: str = ""
    revision: int = 0
    queue: str = ""  # The group or role that may take a task without an assignee.


@dataclass(frozen=True)
class OperationsOverview:
    counts: OperationsCounts
    failed: tuple[OperationsInstance, ...]
    unassigned: tuple[OperationsTask, ...]
    overdue: tuple[OperationsTask, ...]
    due_soon: tuple[OperationsTask, ...]
    flow_keys: tuple[str, ...]


def _instance(row: Any, specs: dict[Any, Any]) -> OperationsInstance:
    label = specs[row.definition_id].label
    return OperationsInstance(
        row.pk, row.flow_key, row.flow_version, row.number, row.status, row.updated_at, label, row.revision
    )


def _task(row: Any, specs: dict[Any, Any]) -> OperationsTask:
    from .wording import step_name

    spec = specs[row.instance.definition_id]
    queue = row.candidate_group or row.candidate_role
    return OperationsTask(
        row.pk,
        row.instance_id,
        row.instance.flow_key,
        row.step_key,
        row.kind,
        row.assignee_id,
        row.due_at,
        row.created_at,
        spec.label,
        step_name(spec.step(row.step_key)),
        row.instance.number,
        row.revision,
        queue.name if queue is not None else "",
    )


def _specifications(definition_ids: Any) -> dict[Any, Any]:
    """The frozen flow of each row, read once per definition: the names the panel shows."""
    from .engine import specification_of
    from .models import FlowDefinition

    return {item.pk: specification_of(item) for item in FlowDefinition.objects.filter(pk__in=set(definition_ids))}


def overview(
    user: Any, *, flow_key: str = "", flow_version: int | None = None, now: datetime | None = None
) -> OperationsOverview:
    """The panel of the current organization; ``PermissionDenied`` for anyone who does not administer flows."""
    from . import policies

    if not policies.is_flow_admin(user):
        raise PermissionDenied("Flow administration required.")
    now = now or timezone.now()
    instances = policies.visible_instances(user)
    tasks = policies.visible_tasks(user).filter(status="open")
    flow_keys = tuple(sorted(set(instances.order_by().values_list("flow_key", flat=True).distinct())))
    if flow_key:
        instances = instances.filter(flow_key=flow_key)
        tasks = tasks.filter(instance__flow_key=flow_key)
    if flow_version is not None:
        instances = instances.filter(flow_version=flow_version)
        tasks = tasks.filter(instance__flow_version=flow_version)
    unassigned = Q(assignee__isnull=True)
    overdue = Q(due_at__lt=now)
    due_soon = Q(due_at__gte=now, due_at__lt=now + DUE_SOON)
    totals = tasks.aggregate(
        unassigned=Count("pk", filter=unassigned),
        overdue=Count("pk", filter=overdue),
        due_soon=Count("pk", filter=due_soon),
    )
    failed = instances.filter(status="failed")
    rows = tasks.select_related("instance", "candidate_group", "candidate_role")

    def listing(condition: Q, order: str) -> list[Any]:
        return list(rows.filter(condition).order_by(order, "sysid")[:LIST_LIMIT])

    stopped = list(failed.order_by("-updated_at", "sysid")[:LIST_LIMIT])
    lists = [listing(unassigned, "created_at"), listing(overdue, "due_at"), listing(due_soon, "due_at")]
    ids = [row.definition_id for row in stopped] + [row.instance.definition_id for found in lists for row in found]
    specs = _specifications(ids)
    first, late, soon = (tuple(_task(row, specs) for row in found) for found in lists)
    return OperationsOverview(
        counts=OperationsCounts(failed=failed.count(), **totals),
        failed=tuple(_instance(row, specs) for row in stopped),
        unassigned=first,
        overdue=late,
        due_soon=soon,
        flow_keys=flow_keys,
    )
