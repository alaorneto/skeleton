"""The nodes of the instance (#939) at /platform/nodes/: read only, from the local agent's socket.

The web never reads the coordination schema: every field comes from ``GET /cluster`` (or, on one
node, ``GET /inventory``) of the agent of this node, through the closed shapes of
``skeleton.system.deployment_client``.
"""

from __future__ import annotations

from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_safe

from skeleton.system.deployment_client import SERVICE_NAMES, sanitize_services
from skeleton.web.fragments import render_fragment

from . import updates
from .guards import platform_page


@platform_page(capability="inventory.read")
@require_safe
def nodes(request):
    """The page only (#1165): the nodes arrive in a deferred region, so it never waits for the agent."""
    return render(request, "skeleton/web/platform/nodes.html", {"platform_section": "nodes"})


@platform_page(capability="inventory.read")
@require_safe
def nodes_panel(request):
    """The nodes as the local agent last saw them (#1165), for the region of the page."""
    return render_fragment(
        request,
        "skeleton/web/platform/nodes-panel.html",
        {"platform_section": "nodes", **node_overview()},
        title=gettext("Nós da instância"),
        base_template="skeleton/web/platform/base.html",
        back_url=reverse("platform:nodes"),
    )


def node_overview():
    """What the page shows: the cluster and one row per node, or the single node, or why not."""
    try:
        cluster = updates.agent_client().cluster()
    except (ValueError, RuntimeError, OSError):
        return {"reachable": False, "mode": None, "rows": [], "alive": 0, "total": 0}
    if cluster.get("mode") != "cluster":
        return _single_node()
    primary = (cluster.get("primary") or {}).get("node_id")
    rows = [_row(node, primary=primary) for node in cluster.get("nodes") or ()]
    return {
        "reachable": True,
        "mode": "cluster",
        "cluster": updates.cluster_problem_text(cluster),
        "checked_at": cluster.get("checked_at"),
        "rows": rows,
        "alive": sum(1 for row in rows if row["alive"]),
        "total": len(rows),
    }


def _single_node():
    try:
        inventory = updates.agent_client().inventory()
    except (ValueError, RuntimeError, OSError):
        return {"reachable": False, "mode": None, "rows": [], "alive": 0, "total": 0}
    inventory = inventory if isinstance(inventory, dict) else {}
    core = inventory.get("core") if isinstance(inventory.get("core"), dict) else {}
    agent = inventory.get("agent") if isinstance(inventory.get("agent"), dict) else {}
    generation = inventory.get("generation")
    row = {
        "node_id": "",
        "primary": False,
        "role": "",
        "agent_version": _short(agent.get("version")),
        "core_version": _short(core.get("version")),
        "release": "",
        "generation": generation if isinstance(generation, int) and not isinstance(generation, bool) else None,
        "phase": "",
        "services": _services(sanitize_services(inventory.get("services"))),
        "alive": True,
        "signal": "",
        "problem": "",
    }
    return {"reachable": True, "mode": "single", "rows": [row], "alive": 1, "total": 1}


def _row(node, *, primary):
    code = node.get("problem")
    return {
        "node_id": node.get("node_id", ""),
        "primary": bool(primary) and node.get("node_id") == primary,
        "role": node.get("role", ""),
        "agent_version": node.get("agent_version", ""),
        "core_version": "",
        "release": node.get("release", ""),
        "generation": node.get("generation"),
        "phase": node.get("phase", ""),
        "services": _services(node.get("services") or {}),
        "alive": node.get("alive") is True,
        "signal": signal_age(node.get("heartbeat_age_s")),
        "problem": updates.problem_sentence(code) if code else "",
    }


def _services(services):
    return [{"name": name, **services[name]} for name in SERVICE_NAMES if name in services]


def _short(value):
    return value if isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable() else ""


def signal_age(seconds):
    """How long ago the last signal came: "há 12 s", "há 1 min 30 s", "há 2 h 5 min"; "" if unknown."""
    if isinstance(seconds, bool) or not isinstance(seconds, int | float) or seconds < 0:
        return ""
    total = int(round(seconds))
    if total < 60:
        return gettext("há %(s)d s") % {"s": total}
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        if rest:
            return gettext("há %(m)d min %(s)d s") % {"m": minutes, "s": rest}
        return gettext("há %(m)d min") % {"m": minutes}
    hours, minutes = divmod(minutes, 60)
    if minutes:
        return gettext("há %(h)d h %(m)d min") % {"h": hours, "m": minutes}
    return gettext("há %(h)d h") % {"h": hours}
