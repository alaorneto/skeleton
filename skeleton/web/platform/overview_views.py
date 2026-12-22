"""The platform's first page (#1491): what needs the administrator, by severity, and the instance's state.

The page reads only the database and the caches (the 300 ms budget): the support queue, exhausted
jobs, erasure requests, who owes, update plans and notices. What only the agent knows (nodes,
disk, services) loads after, in the deferred region of ``overview_state``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_safe

from skeleton.web.fragments import render_fragment
from skeleton.web.templatetags.skeleton_format import elapsed

from .billing_text import day
from .guards import platform_page
from .helpers import _model

FAILED_STATES = ("failed", "interrupted", "submission_failed")
# A failed update nobody retried stops asking for attention after this long; the history keeps it.
FAILED_DAYS = 30
SEVERITIES = ("danger", "warning", "brand")


def _item(concept: str, tone: str, title: str, detail: str, url: str, action: str, badge: str = "") -> dict[str, Any]:
    """One row of ``components/action-list.html``."""
    return {
        "icon": concept,
        "tone": tone,
        "title": title,
        "detail": detail,
        "badge": badge,
        "action": {"label": action, "url": url},
    }


def _failed_operations(rows: list[Any]) -> list[Any]:
    """The updates whose last attempt failed: one that succeeded later on the same components clears it."""
    from skeleton.system.releases import plan_scope

    since = timezone.now() - timedelta(days=FAILED_DAYS)
    seen: set[str] = set()
    failed = []
    for row in rows:  # Newest first.
        scope = set(plan_scope(row.plan)) if isinstance(row.plan, dict) else set()
        if row.state in FAILED_STATES and not scope & seen and row.created_at >= since:
            failed.append(row)
        seen |= scope
    return failed


def _operation_items(rows: list[Any], plans: list[Any]) -> list[dict[str, Any]]:
    items = [
        _item(
            "updates",
            "danger",
            gettext("Atualização de %(target)s falhou") % {"target": row.target}
            if row.target
            else gettext("Uma atualização falhou"),
            day(row.created_at),
            reverse("platform:updates-operation", args=(row.sysid,)),
            gettext("Ver a falha"),
            badge="failed",
        )
        for row in _failed_operations(rows)
    ]
    return items + [
        _item(
            "updates",
            "brand",
            gettext("Atualização de %(target)s pronta") % {"target": row.target}
            if row.target
            else gettext("Um plano de atualização está pronto"),
            gettext("Plano preparado em %(day)s") % {"day": day(row.created_at)},
            reverse("platform:updates-operation", args=(row.sysid,)),
            gettext("Revisar e aprovar"),
        )
        for row in plans
    ]


def _job_items() -> tuple[int, list[dict[str, Any]]]:
    from django.db.models import Count

    from skeleton.jobs.models import Job

    types = list(
        Job.objects.filter(state=Job.State.DEAD).values_list("job_type").annotate(n=Count("pk")).order_by("-n")[:20]
    )
    count = Job.objects.filter(state=Job.State.DEAD).count() if types else 0
    if not count:
        return 0, []
    names = ", ".join(name for name, _ in types[:2])
    if len(types) > 2:
        names = gettext("%(names)s e outros") % {"names": names}
    return count, [
        _item(
            "jobs",
            "danger",
            ngettext("%(n)s job esgotado", "%(n)s jobs esgotados", count) % {"n": count},
            names,
            reverse("platform:jobs") + "?state=dead",
            gettext("Ver jobs"),
            badge="dead",
        )
    ]


def _ticket_items(user: Any) -> tuple[int | None, list[dict[str, Any]]]:
    """The support queue, when an app of the instance is the channel (``None`` without one)."""
    from skeleton.support.channel import support_channel
    from skeleton.support.services import queue_totals

    channel = support_channel()
    if channel is None:
        return None, []
    totals = queue_totals(user=user, app_label=channel.owner_app)
    count, urgent = totals["waiting_platform"], totals["urgent"]
    if not count:
        return 0, []
    since = elapsed(totals["oldest_urgent_since"] if urgent else totals["oldest_since"])
    detail = (
        ngettext("%(n)s urgente, há %(since)s", "%(n)s urgentes, o mais antigo há %(since)s", urgent)
        % {"n": urgent, "since": since}
        if urgent
        else gettext("O mais antigo espera há %(since)s") % {"since": since}
    )
    return count, [
        _item(
            "support",
            "danger" if urgent else "warning",
            ngettext("%(n)s chamado espera você", "%(n)s chamados esperam você", count) % {"n": count},
            detail,
            reverse("platform:app-screen", kwargs={"app_label": channel.owner_app, "screen_id": channel.screen_id}),
            gettext("Responder"),
        )
    ]


def _erasure_items() -> list[dict[str, Any]]:
    from django.db.models import Count, Min

    ErasureRequest = _model("sk_accounts.ErasureRequest")
    totals = ErasureRequest.objects.filter(status=ErasureRequest.Status.PENDING).aggregate(
        n=Count("pk"), oldest=Min("created_at")
    )
    if not totals["n"]:
        return []
    return [
        _item(
            "privacy",
            "warning",
            ngettext("%(n)s pedido de eliminação de dados", "%(n)s pedidos de eliminação de dados", totals["n"])
            % {"n": totals["n"]},
            gettext("O mais antigo espera há %(since)s") % {"since": elapsed(totals["oldest"])},
            reverse("platform:privacy"),
            gettext("Decidir"),
        )
    ]


def _billing_items() -> list[dict[str, Any]]:
    from skeleton.billing import engine, standing

    from .billing_text import amounts

    totals = standing.overdue_totals() if engine.billing_enabled() else None
    if not totals or not totals["organizations"]:
        return []
    detail, count, suspended = amounts(totals["amounts"]), totals["organizations"], totals["suspended"]
    if suspended:
        detail += " · " + ngettext("%(n)s já suspensa", "%(n)s já suspensas", suspended) % {"n": suspended}
    return [
        _item(
            "billing",
            "warning",
            ngettext("%(n)s organização com pagamento vencido", "%(n)s organizações com pagamento vencido", count)
            % {"n": count},
            detail,
            reverse("platform:billing") + "?tab=overdue",
            gettext("Ver contas"),
        )
    ]


def _notice_items(request: Any, *, core_plan: bool) -> list[dict[str, Any]]:
    """New versions (the cached notice) and unread notices: the least urgent."""
    from skeleton.notifications.platform import unread_count
    from skeleton.system.releases import update_notice

    items = []
    notice = update_notice() or {}
    if notice.get("core") and notice.get("mode") != "informative" and not core_plan:
        items.append(
            _item(
                "updates",
                "brand",
                gettext("Versão nova do núcleo: %(version)s") % {"version": notice["core"]},
                gettext("Confira o impacto antes de aprovar."),
                reverse("platform:updates"),
                gettext("Ver versões"),
            )
        )
    if notice.get("apps"):
        items.append(
            _item(
                "apps",
                "brand",
                ngettext("%(n)s aplicativo com versão nova", "%(n)s aplicativos com versão nova", int(notice["apps"]))
                % {"n": int(notice["apps"])},
                gettext("Confira o impacto antes de aprovar."),
                reverse("platform:updates-apps"),
                gettext("Ver versões"),
            )
        )
    unread = unread_count(request.user)
    if unread:
        items.append(
            _item(
                "notifications",
                "brand",
                ngettext("%(n)s aviso não lido", "%(n)s avisos não lidos", unread) % {"n": unread},
                gettext("Na caixa de avisos da plataforma."),
                reverse("platform:notifications"),
                gettext("Abrir a caixa"),
            )
        )
    return items


def _now(items: list[dict[str, Any]]) -> dict[str, str]:
    """The headline of ``components/now-panel.html``: how much waits and where to start."""
    urgent = sum(1 for item in items if item["tone"] == "danger")
    title = ngettext(
        "O site está no ar. %(n)s assunto precisa de você",
        "O site está no ar. %(n)s assuntos precisam de você",
        len(items),
    ) % {"n": len(items)}
    if urgent:
        title += ", " + ngettext("%(n)s com urgência", "%(n)s com urgência", urgent) % {"n": urgent}
    first = f"{items[0]['title']} ({items[0]['detail']})" if items[0]["detail"] else items[0]["title"]
    start = gettext("O mais grave: %(first)s.") if urgent else gettext("Para começar: %(first)s.")
    return {"title": f"{title}.", "detail": start % {"first": first}}


@platform_page
@require_safe
def overview(request):
    from skeleton.appearance.services import active_theme_name
    from skeleton.system.app_registry import all_apps
    from skeleton.system.releases import CLOSED_PREVIEW_STATES

    from .updates import running_core
    from .updates_common import _described

    now = timezone.localtime()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # Plans closed without running (#821) are history, not recent operations.
    recent = _described(
        _model("sk_system.DeploymentOperation")
        .objects.exclude(state__in=CLOSED_PREVIEW_STATES)
        .order_by("-created_at")[:20]
    )
    plans = [row for row in recent if row.state == "preview"]
    operations = [row for row in recent if row.state != "preview"]
    dead_jobs, jobs = _job_items()
    tickets_waiting, tickets = _ticket_items(request.user)
    items = [
        *_operation_items(operations, plans),
        *jobs,
        *tickets,
        *_erasure_items(),
        *_billing_items(),
        *_notice_items(request, core_plan=any(row.operation == "core_update" for row in plans)),
    ]
    items.sort(key=lambda item: SEVERITIES.index(item["tone"]))  # Stable: the order above within a severity.
    organizations = _model("sk_tenancy.Organization").objects.filter(is_active=True)
    return render(
        request,
        "skeleton/web/platform/overview.html",
        {
            "platform_section": "overview",
            "now": now,
            "items": items,
            "headline": _now(items) if items else None,
            "core": running_core(),
            "theme_name": active_theme_name(),
            "has_agent": bool(getattr(settings, "SKELETON_AGENT_SOCKET", None)),
            "organizations_active": organizations.count(),
            "organizations_this_month": organizations.filter(created_at__gte=month_start).count(),
            "tickets_waiting": tickets_waiting,
            "apps_installed": len(list(all_apps())),
            "dead_jobs": dead_jobs,
            "operations": operations[:3],
        },
    )


STATE_LABELS = {"ok": "active", "warning": "past_due", "error": "failed"}


def _state(label: str, text: str, severity: str) -> dict[str, str]:
    badge = {"ok": gettext("Certo"), "warning": gettext("Atenção"), "error": gettext("Problema")}[severity]
    return {"label": label, "text": text, "code": STATE_LABELS[severity], "badge": badge}


def _checks_state(label: str, checks: list[Any], fine: str) -> dict[str, str] | None:
    """The worst of the agent's checks in one line, or ``None`` when the agent did not run them."""
    from .updates_text import diagnostic_sentence

    if not checks:
        return None
    worst = min(checks, key=lambda row: ("error", "warning", "ok").index(row["severity"]))
    if worst["severity"] == "ok":
        return _state(label, fine, "ok")
    return _state(label, diagnostic_sentence(worst["code"], worst["data"]), worst["severity"])


@platform_page
@require_safe
def overview_state(request):
    """What the agent says of the instance: nodes, disk, services and database (a deferred region)."""
    from skeleton.system.releases import installation_diagnostics

    from .nodes_views import node_overview

    rows = []
    nodes = node_overview()
    if nodes["reachable"]:
        alive, total = nodes["alive"], nodes["total"]
        silent = [row["node_id"] for row in nodes["rows"] if not row["alive"] and row["node_id"]]
        text = gettext("%(alive)s de %(total)s com sinal") % {"alive": alive, "total": total}
        if silent:
            text += " · " + gettext("sem sinal: %(names)s") % {"names": ", ".join(silent[:3])}
        if total == 1:
            text = gettext("Um nó só, com sinal") if alive else gettext("O nó está sem sinal")
        rows.append(_state(gettext("Nós"), text, "ok" if alive == total else "warning"))
        try:
            checks = installation_diagnostics(user=request.user)["checks"]
        except (ValueError, RuntimeError, OSError):
            checks = []  # An agent from before the diagnosis: the nodes still show.
        disk = [row for row in checks if row["check"] == "disk_space"]
        free = next((row["data"].get("free_mb") for row in disk), None)
        fine = gettext("Restam %(mb)s MB livres") % {"mb": free} if free is not None else gettext("Com espaço livre")
        rows += [
            row
            for row in (
                _checks_state(gettext("Disco"), disk, fine),
                _checks_state(
                    gettext("Serviços e banco"),
                    [row for row in checks if row["check"] in ("services", "database")],
                    gettext("Tudo funcionando"),
                ),
            )
            if row is not None
        ]
    return render_fragment(
        request,
        "skeleton/web/platform/overview-state.html",
        {"platform_section": "overview", "rows": rows, "reachable": nodes["reachable"]},
        title=gettext("Estado da instância"),
        base_template="skeleton/web/platform/base.html",
        back_url=reverse("platform:overview"),
    )
