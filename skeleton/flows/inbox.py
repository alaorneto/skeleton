"""Contagem por autodescoberta e caixa global por organização, com autorização atual."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from skeleton.tenancy.context import memberships_for_user, own_rows

LIMIT = 200


def _open(user: Any, organization_ids: list[Any]) -> Any:
    from .models import FlowTask

    return own_rows(FlowTask, user).filter(status="open", organization_id__in=organization_ids)


def open_task_queryset(user: Any, *, organization_ids: list[Any]) -> Any:
    """The person's open tasks in ``organization_ids``, to count with others (#1168); ``None``: nothing."""
    if not getattr(user, "is_authenticated", False) or not organization_ids:
        return None
    return _open(user, list(organization_ids))


def open_task_count(user: Any, *, organization_ids: list[Any] | None = None) -> int:
    if not getattr(user, "is_authenticated", False):
        return 0
    if organization_ids is None:
        organization_ids = [row["organization_id"] for row in memberships_for_user(user)]
    return _open(user, list(organization_ids)).count() if organization_ids else 0


def open_task_counts(user: Any, *, organization_ids: list[Any]) -> dict[Any, int]:
    """How many open tasks the person has in each of ``organization_ids``, in one statement (#1484)."""
    from django.db.models import Count

    rows = open_task_queryset(user, organization_ids=organization_ids)
    if rows is None:
        return {}
    return dict(rows.order_by().values_list("organization_id").annotate(total=Count("pk")))


def open_tasks(user: Any) -> list[dict[str, Any]]:
    """The person's open tasks, most urgent first, with the organization's name."""
    memberships = memberships_for_user(user)
    names = {row["organization_id"]: row["organization_name"] for row in memberships}
    if not names:
        return []
    rows = _open(user, list(names)).order_by("due_at", "created_at", "sysid")[:LIMIT]
    return [
        {
            "sysid": row.pk,
            "organization_id": row.organization_id,
            "organization_name": names[row.organization_id],
            "step_key": row.step_key,
            "kind": row.kind,
            "due_at": row.due_at,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def _requires_form(step: Any) -> bool:
    return bool(step.form and any(item.required for item in step.form.fields))


def task_rows(
    user: Any, *, items: Any = None, approvals: bool = False, mine: bool = False, limit: int = LIMIT
) -> list[dict[str, Any]]:
    """The rows of the task lists, read in a fixed number of queries and without sensitive values.

    With ``items`` (a page of ``FlowService.tasks``) the same tasks, in the same order. Without them,
    the open tasks the person may act on now, the oldest deadline first; ``mine`` leaves the queues out. ``claim`` and ``decide`` say
    what the row itself can do: a decision that asks for a required field is taken on the task.
    """
    from django.db.models import Count, Q

    from skeleton.service_api.flows import _names, _task

    from . import presentation
    from .engine import specification_of
    from .labels import LABELS
    from .models import FlowTask
    from .policies import actionable_tasks

    allowed = actionable_tasks(user).filter(instance__status="running")
    if items is None:
        if approvals:
            allowed = allowed.filter(kind="approval")
        if mine:
            allowed = allowed.filter(assignee=user)
        rows = allowed.order_by("due_at", "created_at", "sysid")[:limit]
    else:
        ids = [item.sysid for item in items]
        if not ids:
            return []
        rows = FlowTask.objects.filter(pk__in=ids)
        allowed_ids = set(allowed.filter(pk__in=ids).values_list("pk", flat=True))
    rows = list(
        rows.select_related("instance__definition", "step_run", "candidate_group", "candidate_role").defer(
            "instance__sensitive_data"
        )
    )
    counted = [row.step_run_id for row in rows if row.kind == "approval"]
    counts = (
        {
            row["step_run_id"]: row
            for row in FlowTask.objects.filter(step_run_id__in=counted)
            .exclude(status="cancelled")
            .values("step_run_id")
            .annotate(total=Count("pk"), approved=Count("pk", filter=Q(decision="approved")))
        }
        if counted
        else {}
    )
    specs = {row.pk: specification_of(row.instance.definition) for row in rows}
    wanted = [row.instance.starter_id for row in rows if row.instance.starter_id != user.pk]
    for row in rows:
        wanted += presentation.summary_people(specs[row.pk], row.instance.data)
    people = {str(key): name for key, name in _names(user, wanted).items()}
    result = {}
    for row in rows:
        spec = specs[row.pk]
        step = spec.step(row.step_key)
        can = items is None or row.pk in allowed_ids
        count = counts.get(row.step_run_id, {})
        total = {"any": 1, "quorum": step.quorum, "sequential": len(row.step_run.state.get("slots", []))}.get(
            step.policy, count.get("total", 0)
        )
        queue = row.candidate_group or row.candidate_role
        approval = row.kind == "approval"
        result[row.pk] = {
            "task": _task(row),
            "claim": can and not row.assignee_id,
            "decide": can and approval and not _requires_form(step),
            "review": can and approval and _requires_form(step),
            "state": presentation.task_state(row, user_id=user.pk),
            "due": presentation.due_words(row.due_at),
            "summary": presentation.summary(spec, row.instance.data, people),
            "requested_by": gettext("você")
            if row.instance.starter_id == user.pk
            else people.get(str(row.instance.starter_id), ""),
            "requested_at": row.instance.created_at,
            "queue": queue.name if queue is not None else "",
            "policy": LABELS.get(step.policy, step.policy),
            "approved": count.get("approved", 0),
            "total": total,
        }
    return list(result.values()) if items is None else [result[t.sysid] for t in items if t.sysid in result]


def task_querysets(user: Any) -> tuple[Any, Any, Any]:
    """``(mine, late, available)`` of the current organization, to count with others (the home, #1484)."""
    from django.utils import timezone

    from .policies import actionable_tasks

    allowed = actionable_tasks(user).filter(instance__status="running")
    mine = allowed.filter(assignee=user)
    return mine, mine.filter(due_at__lt=timezone.now()), allowed.filter(assignee__isnull=True)


def across_organizations(request: Any, approvals: bool) -> list[dict[str, Any]]:
    """The tasks of every active organization in one list, the oldest deadline first."""
    from skeleton.accounts.models import AccountType
    from skeleton.tenancy.aggregate import for_each_organization

    if request.user.account_type != AccountType.HUMAN:
        return []
    groups = for_each_organization(
        request.user,
        lambda org: task_rows(request.user, approvals=approvals),
        source="flows:inbox",
        request_id=request.request_id,
    )
    rows = [
        dict(row, organization_id=group.organization_id, organization_name=group.organization_name)
        for group in groups
        for row in group.value
    ]
    return sorted(
        rows,
        key=lambda row: (
            row["task"].due_at is None,
            row["task"].due_at.timestamp() if row["task"].due_at else 0.0,
            row["task"].created_at,
        ),
    )
