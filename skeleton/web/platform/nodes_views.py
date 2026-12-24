"""The nodes of the instance (#939) at /platform/nodes/: read only, from the local agent's socket.

The web never reads the coordination schema: every field comes from ``GET /cluster`` (or, on one
node, ``GET /inventory``) of the agent of this node, through the closed shapes of
``skeleton.system.deployment_client``.
"""

from __future__ import annotations

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.instance.resolve import is_replicated
from skeleton.system.deployment_client import SERVICE_NAMES, sanitize_services
from skeleton.system.releases import FORGET_AFTER_S, NODE_ID, forget_cluster_node, hand_over_primary
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import render_fragment

from . import updates
from .guards import platform_page
from .node_joins import join_cards, preparation_card


@platform_page(capability="inventory.read")
@require_safe
def nodes(request):
    """The page only (#1165): the nodes arrive in a deferred region, so it never waits for the agent."""
    return render(request, "skeleton/web/platform/nodes.html", {"platform_section": "nodes"})


@platform_page(capability="inventory.read")
@require_safe
def nodes_panel(request):
    """The nodes as the local agent last saw them (#1165), for the region of the page.

    With ``updates.operate``, a node without a heartbeat for minutes can be forgotten and an alive
    candidate on the primary's release can take its role (#1239); the agent checks both again.
    """
    from skeleton.accounts.platform import has_platform_capability

    overview = node_overview()
    operate = overview["mode"] == "cluster" and has_platform_capability(request.user, "updates.operate")
    # What another node needs and who is joining (#1529, #1530): only for whoever may include one.
    including = overview["reachable"] and has_platform_capability(request.user, "updates.operate")
    preparation = preparation_card() if including else None
    requests, joins = join_cards() if including and is_replicated() else ([], [])
    for row in overview["rows"]:
        row["can_forget"] = operate and row["forgettable"]
        row["can_handover"] = operate and row["handover_ready"]
    return render_fragment(
        request,
        "skeleton/web/platform/nodes-panel.html",
        {
            "platform_section": "nodes",
            "can_operate": operate,
            "preparation": preparation,
            "requests": requests,
            "joins": joins,
            **overview,
        },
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
    nodes = cluster.get("nodes") or ()
    primary_node = next((node for node in nodes if node.get("node_id") == primary), None)
    rows = [_row(node, primary=primary, primary_node=primary_node) for node in nodes]
    # What needs a look comes first (#1492): no signal, then a problem or a failed service, then the primary.
    rows.sort(key=lambda row: (row["alive"], not _troubled(row), not row["primary"], row["node_id"]))
    silent = [row for row in rows if not row["alive"]]
    return {
        "reachable": True,
        "mode": "cluster",
        "cluster": updates.cluster_problem_text(cluster),
        "checked_at": cluster.get("checked_at"),
        "rows": rows,
        "alive": sum(1 for row in rows if row["alive"]),
        "total": len(rows),
        "silent": silent,
        # Only said when another node really answers the site.
        "site_up": any(row["alive"] and _serves(row) for row in rows),
    }


def _serves(row):
    return any(service["name"] == "web" and service.get("state") == "running" for service in row["services"])


def _troubled(row):
    return bool(row["problem"]) or any(service.get("state") == "failed" for service in row["services"])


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
        "forgettable": False,
        "handover_ready": False,
    }
    return {"reachable": True, "mode": "single", "rows": [row], "alive": 1, "total": 1}


def _row(node, *, primary, primary_node=None):
    code = node.get("problem")
    is_primary = bool(primary) and node.get("node_id") == primary
    age = node.get("heartbeat_age_s")
    silent = isinstance(age, int | float) and not isinstance(age, bool) and age >= FORGET_AFTER_S
    same_release = primary_node is not None and (node.get("release"), node.get("generation")) == (
        primary_node.get("release"),
        primary_node.get("generation"),
    )
    return {
        "forgettable": not is_primary and silent and bool(NODE_ID.fullmatch(node.get("node_id") or "")),
        "handover_ready": not is_primary
        and node.get("alive") is True
        and node.get("role") == "candidate"
        and same_release
        and not code
        and bool(NODE_ID.fullmatch(node.get("node_id") or "")),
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


# ------------------------------------------------------------------ forget and handover (#1239)


def _node(node_id):
    if not NODE_ID.fullmatch(node_id or ""):
        raise Http404
    return node_id


def _describe_forget(request, node_id):
    if is_replicated():
        return _describe_removal(node_id)
    return Confirmation(
        title=gettext("Esquecer o nó"),
        subject=_node(node_id),
        message=gettext(
            "O nó sai da lista do cluster e deixa de bloquear as atualizações. Só um nó sem sinal há mais de 5 minutos "
            "pode ser esquecido. Se ele voltar a subir, entra de novo sozinho."
        ),
        submit_label=gettext("Esquecer o nó"),
        cancel_url=reverse("platform:nodes"),
        eyebrow=gettext("Nós da instância"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "nodes"},
    )


def _describe_removal(node_id):
    """With one configuration for every node (#1531), forgetting blocks the return, and says what it does not undo."""
    return Confirmation(
        title=gettext("Esquecer o nó %(node)s?") % {"node": _node(node_id)},
        message=gettext("Só um nó sem sinal há mais de 5 minutos pode ser esquecido."),
        consequences=(
            gettext("O nó sai da lista e para de servir, mesmo se o servidor voltar a ligar"),
            gettext("Para voltar, ele precisa de um código novo e de outra aprovação"),
            gettext("As senhas e a chave mestra continuam conhecidas pelo servidor"),
        ),
        reversible=True,
        submit_label=gettext("Esquecer nó"),
        cancel_url=reverse("platform:nodes"),
        eyebrow=gettext("Nós da instância"),
        aside_title=gettext("Se o servidor foi invadido ou perdido"),
        aside_lines=(
            gettext(
                "Esquecer não basta. Troque as senhas das roles do banco e do Redis, gire a chave mestra e troque os "
                "segredos da configuração."
            ),
        ),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "nodes"},
    )


def _describe_handover(request, node_id):
    return Confirmation(
        title=gettext("Transferir o primário"),
        subject=_node(node_id),
        message=gettext(
            "O agente primário entrega a trava e o papel a este nó na próxima renovação. Nada é atualizado: o nó "
            "precisa estar vivo, ser candidato e estar na mesma versão. Durante a troca, atualizações e instalação "
            "de apps ficam suspensas por alguns segundos; o site continua no ar."
        ),
        submit_label=gettext("Transferir o primário"),
        cancel_url=reverse("platform:nodes"),
        eyebrow=gettext("Nós da instância"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "nodes"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_forget)
@require_http_methods(["POST"])
@recent_authentication_required
def node_forget(request, node_id):
    try:
        forget_cluster_node(user=request.user, node_id=_node(node_id))
        messages.success(request, gettext("Nó %(node)s esquecido.") % {"node": node_id})
    except (ValueError, RuntimeError, OSError) as exc:
        updates._error(request, exc)
    return redirect("platform:nodes")


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_handover)
@require_http_methods(["POST"])
@recent_authentication_required
def node_handover(request, node_id):
    try:
        hand_over_primary(user=request.user, node_id=_node(node_id))
        messages.success(
            request, gettext("Transferência pedida: %(node)s assume como primário em instantes.") % {"node": node_id}
        )
    except (ValueError, RuntimeError, OSError) as exc:
        updates._error(request, exc)
    return redirect("platform:nodes")
