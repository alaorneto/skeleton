"""Contagem por autodescoberta e caixa global por organização, com autorização atual."""

from __future__ import annotations

from typing import Any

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


def organization_open_tasks(user: Any, organization_id: Any, *, limit: int = 5) -> list[dict[str, Any]]:
    """The person's open tasks in one organization, most urgent first (the internal home, #624).

    The same query as ``open_tasks``, limited to ``organization_id`` and to ``limit`` rows.
    """
    rows = _open(user, [organization_id]).order_by("due_at", "created_at", "sysid")[:limit]
    return [
        {
            "sysid": row.pk,
            "organization_id": row.organization_id,
            "step_key": row.step_key,
            "kind": row.kind,
            "due_at": row.due_at,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def task_rows(user, *, items=None, approvals=False):
    """Enriquece a página em lote, sem carregar os valores sensíveis."""
    from django.db.models import Count, Q

    from skeleton.service_api.flows import _task

    from .engine import specification_of
    from .labels import LABELS
    from .models import FlowTask
    from .policies import actionable_tasks

    allowed = actionable_tasks(user).filter(instance__status="running")
    if items is None:
        if approvals:
            allowed = allowed.filter(kind="approval")
        rows = allowed.order_by("due_at", "created_at", "sysid")[:LIMIT]
    else:
        ids = [item.sysid for item in items]
        rows = FlowTask.objects.filter(pk__in=ids)
        allowed_ids = set(allowed.filter(pk__in=ids).values_list("pk", flat=True))
    rows = list(rows.select_related("instance__definition", "step_run").defer("instance__sensitive_data"))
    counts = {
        r["step_run_id"]: r
        for r in FlowTask.objects.filter(step_run_id__in=[r.step_run_id for r in rows if r.kind == "approval"])
        .exclude(status="cancelled")
        .values("step_run_id")
        .annotate(total=Count("pk"), approved=Count("pk", filter=Q(decision="approved")))
    }
    result = {}
    for row in rows:
        spec = specification_of(row.instance.definition)
        step = spec.step(row.step_key)
        can = items is None or row.pk in allowed_ids
        data = row.instance.data
        visible = [f for f in spec.data_fields().values() if not f.sensitive and f.name in data]
        chosen = [f for f in visible if f.summary] or visible[:2]
        count = counts.get(row.step_run_id, {})
        total = {"any": 1, "quorum": step.quorum, "sequential": len(row.step_run.state.get("slots", []))}.get(
            step.policy, count.get("total", 0)
        )
        result[row.pk] = dict(
            task=_task(row),
            claim=can and not row.assignee_id,
            decide=can and row.kind == "approval" and not (step.form and any(f.required for f in step.form.fields)),
            summary=[(f.label or f.name, str(data[f.name])[:180]) for f in chosen]
            if can and row.kind == "approval"
            else [],
            policy=LABELS.get(step.policy, step.policy),
            approved=count.get("approved", 0),
            total=total,
            subject_table=row.instance.subject_table,
            subject_id=row.instance.subject_sysid,
        )
    return list(result.values()) if items is None else [result[t.sysid] for t in items if t.sysid in result]


def across_organizations(request, approvals):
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
    return [
        dict(row, organization_id=g.organization_id, organization_name=g.organization_name)
        for g in groups
        for row in g.value
    ]
