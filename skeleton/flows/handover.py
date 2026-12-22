"""A person's open tasks handed to someone else (#1485), when they leave or change duties.

Only who administers flows sees another person's tasks and passes them on, through the same
``tasks.reassign_task`` of each task: one revision and one savepoint per task, so a task that
changed in between stays where it is and the others go.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction

from skeleton.common.exceptions import ConcurrentUpdate

from .errors import FlowConflict, FlowFailure, FlowUnavailable
from .operations import OperationsTask, _specifications, _task

HANDOVER_LIMIT = 50


@dataclass(slots=True)
class HandOverResult:
    done: list[UUID] = field(default_factory=list)
    refused: list[UUID] = field(default_factory=list)


def open_tasks_of(person_id: Any, *, actor: Any, limit: int = HANDOVER_LIMIT) -> tuple[OperationsTask, ...]:
    """The person's open tasks in this organization, most urgent first; nothing without the administration."""
    from . import policies

    if not policies.is_flow_admin(actor):
        return ()
    rows = list(
        policies.visible_tasks(actor)
        .filter(status="open", assignee_id=person_id)
        .select_related("instance", "candidate_group", "candidate_role")
        .order_by("due_at", "created_at", "sysid")[:limit]
    )
    specs = _specifications(row.instance.definition_id for row in rows)
    return tuple(_task(row, specs) for row in rows)


def hand_over(items: Iterable[tuple[UUID, int]], *, actor: Any, to_user_id: Any, comment: str = "") -> HandOverResult:
    """Pass each ``(task, revision)`` to another person; what changed or cannot go is reported."""
    from .tasks import reassign_task

    result = HandOverResult()
    for task_id, revision in list(items)[:HANDOVER_LIMIT]:
        try:
            with transaction.atomic():
                reassign_task(task_id, actor=actor, expected_revision=revision, to_user_id=to_user_id, comment=comment)
        except (
            ConcurrentUpdate,
            FlowConflict,
            FlowFailure,
            FlowUnavailable,
            ObjectDoesNotExist,
            PermissionDenied,
            ValidationError,
        ):
            result.refused.append(task_id)
        else:
            result.done.append(task_id)
    return result
