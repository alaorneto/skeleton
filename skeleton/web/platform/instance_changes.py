"""The saved change of an instance with several nodes (#1528): applying it node by node, or discarding it.

Everything comes from the agent of this node (``GET /instance/config``), never from the coordination
schema. The page shows the instance's latest revision; the nodes run with the applied one.
"""

from __future__ import annotations

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.logging import security_event
from skeleton.instance.resolve import is_replicated
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import render_fragment

from . import updates
from .guards import platform_page

PAGE_TIMEOUT = 2  # Seconds the page waits for the agent before it shows the values without editing.


def replicated_state():
    """The instance's configuration as the agent has it, or None when the agent does not answer."""
    try:
        state = updates.agent_client().instance_config(timeout=PAGE_TIMEOUT)
    except (ValueError, RuntimeError, OSError):
        return None
    return state if state["revision"] is not None else None


def agent_error(error):
    """The sentence of a refusal of the agent, or None for an error of the value itself."""
    code = getattr(error, "code", None)
    return str(updates.problem_sentence(code)) if isinstance(code, str) else None


def _card(state):
    """The highlight of the page: one situation, what it means and what the person can do."""
    if state is None:
        return None
    if state["rotation"]:
        return _rotation_card(state)
    restart = {"label": gettext("Aplicar nos nós"), "url": reverse("platform:instance-restart"), "icon": "refresh"}
    discard = {"label": gettext("Descartar mudança"), "url": reverse("platform:instance-discard"), "icon": "close"}
    if state["applying"]:
        rows = [
            {"node_id": node["node_id"], "done": node["revision"] == state["applying"]["revision"]}
            for node in state["nodes"]
            if node["alive"]
        ]
        return {
            "eyebrow": gettext("Agora"),
            "title": gettext("Aplicando nos nós: %(done)s de %(total)s")
            % {"done": sum(row["done"] for row in rows), "total": len(rows)},
            "detail": gettext("Cada nó sai do balanceador, reinicia e volta. O site continua no ar."),
            "nodes": rows,
            "current": state["applying"]["node"],
        }
    if not state["pending"]:
        return None
    if state["failure"]:
        failure = state["failure"]
        return {
            "eyebrow": gettext("A mudança não foi aplicada"),
            "title": gettext("%(node)s não ficou com a configuração nova") % {"node": failure["node"]},
            "detail": gettext(
                "%(reason)s Os nós continuam com a configuração anterior e o site está no ar. Corrija o valor e "
                "aplique de novo."
            )
            % {"reason": updates.problem_sentence(failure["code"])},
            "primary": restart,
            "secondary": discard,
        }
    count = len(state["pending"])
    return {
        "eyebrow": gettext("Mudança gravada"),
        "title": ngettext("%(count)s chave mudou e ainda não vale", "%(count)s chaves mudaram e ainda não valem", count)
        % {"count": count},
        "detail": gettext("Os nós serão reiniciados um por vez, sem tirar o site do ar."),
        "primary": restart,
        "secondary": discard,
    }


ROTATION = {
    "distribute": gettext_lazy("Os nós recebem a chave nova. A antiga ainda vale."),
    "reencrypt": gettext_lazy("Os segredos foram cifrados com a chave nova, e os nós a passam a usar."),
    "retire": gettext_lazy("Os nós retiram a chave antiga."),
}


def _rotation_card(state):
    """The new master key on its way to every node (#1531), with the node it waits for."""
    waiting = state["rotation_waiting"]
    alive = {node["node_id"] for node in state["nodes"] if node["alive"]}
    silent = [node for node in waiting if node not in alive]
    detail = str(ROTATION[state["rotation"]])
    if silent:
        detail += " " + gettext(
            "Falta %(nodes)s, sem sinal: a chave antiga espera por ele. Se o nó não vai voltar, esqueça-o na página Nós."
        ) % {"nodes": ", ".join(silent)}
    elif waiting:
        detail += " " + gettext("Falta: %(nodes)s.") % {"nodes": ", ".join(waiting)}
    return {
        "eyebrow": gettext("Agora"),
        "title": gettext("Girando a chave mestra"),
        "detail": detail + " " + gettext("O site continua no ar."),
        "secondary": {"label": gettext("Ver os nós"), "url": reverse("platform:nodes"), "icon": "arrow-right"}
        if silent
        else None,
    }


@platform_page
@require_safe
def instance_changes(request):
    """The region at the top of the page: it refreshes itself while the nodes change."""
    state = replicated_state() if is_replicated() else None
    return render_fragment(
        request,
        "skeleton/web/platform/instance-changes.html",
        {"platform_section": "instance", "card": _card(state), "reachable": state is not None},
        title=gettext("Mudança da configuração"),
        base_template="skeleton/web/platform/base.html",
        back_url=reverse("platform:instance"),
    )


def applied_everywhere(state):
    """The confirmation of the rolling restart that applies the latest revision."""
    pending = tuple(state["pending"]) if state else ()
    return Confirmation(
        title=gettext("Aplicar nos nós") if pending else gettext("Reiniciar os nós"),
        message=gettext(
            "Os nós reiniciam um de cada vez, com a configuração gravada. O site continua no ar, mas cada nó deixa de "
            "atender por alguns segundos e as requisições dele em andamento se perdem. Se um nó não voltar com a "
            "configuração nova, todos ficam com a anterior."
        ),
        consequences=tuple(gettext("Muda: %(key)s") % {"key": key} for key in pending),
        reversible=True,
        hidden={"expected_revision": state["revision"]} if state else {},
        submit_label=gettext("Aplicar nos nós") if pending else gettext("Reiniciar os nós"),
        cancel_url=reverse("platform:instance"),
        eyebrow=gettext("Configuração da instância"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "instance"},
    )


def apply_changes(request):
    revision = request.POST.get("expected_revision", "")
    try:
        # Only the revision the confirmation showed: one saved since then asks for another look.
        updates.agent_client().cluster_restart(revision=int(revision) if revision.isdecimal() else 0)
        security_event("instance.apply_requested", source=f"platform:{request.user.pk}")
        messages.success(request, gettext("Aplicação iniciada: os nós reiniciam um de cada vez."))
    except (ValueError, RuntimeError, OSError) as exc:
        updates._error(request, exc)
    return redirect("platform:instance")


def _describe_discard(request):
    state = replicated_state() if is_replicated() else None
    if state is None or not state["pending"]:
        return None
    return Confirmation(
        title=gettext("Descartar a mudança gravada"),
        message=gettext("Os valores gravados e ainda não aplicados saem da página. Os nós não mudam."),
        consequences=tuple(gettext("Volta ao valor em uso: %(key)s") % {"key": key} for key in state["pending"]),
        submit_label=gettext("Descartar mudança"),
        cancel_url=reverse("platform:instance"),
        eyebrow=gettext("Configuração da instância"),
        hidden={"expected_revision": state["revision"]},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "instance"},
    )


def _describe_rotation(request):
    state = replicated_state() if is_replicated() else None
    if state is None or state["rotation"]:
        return None
    count = sum(1 for node in state["nodes"] if node["alive"])
    return Confirmation(
        title=gettext("Girar a chave mestra?"),
        subject=ngettext("Em uso em %(count)s nó", "Em uso em %(count)s nós", count) % {"count": count},
        message=gettext("Depois, guarde uma cópia da chave nova separada do backup do banco."),
        consequences=(
            gettext("Cada nó recebe a chave nova, e os segredos são cifrados com ela"),
            gettext("A chave antiga só sai quando todos os nós confirmarem"),
            gettext("O site continua no ar"),
            gettext("A configuração não pode ser alterada até terminar"),
        ),
        reversible=True,
        submit_label=gettext("Girar chave"),
        cancel_url=reverse("platform:instance"),
        eyebrow=gettext("Configuração da instância"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "instance"},
    )


@platform_page
@confirmation_step(_describe_rotation)
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def instance_rotate_key(request):
    if request.method != "POST":
        messages.info(request, gettext("A chave mestra não pode ser girada agora."))
        return redirect("platform:instance")
    try:
        updates.agent_client().rotate_instance_key(actor_id=f"platform:{request.user.pk}")
        security_event("instance.key_rotation_requested", source=f"platform:{request.user.pk}")
        messages.success(request, gettext("A chave nova está sendo entregue aos nós."))
    except (ValueError, RuntimeError, OSError) as exc:
        updates._error(request, exc)
    return redirect("platform:instance")


@platform_page
@confirmation_step(_describe_discard)
@require_http_methods(["POST"])
@recent_authentication_required
def instance_discard(request):
    try:
        revision = int(request.POST.get("expected_revision", ""))
    except ValueError:
        messages.error(request, gettext("Atualize a página e tente de novo."))
        return redirect("platform:instance")
    try:
        updates.agent_client().discard_instance_config(
            expected_revision=revision, actor_id=f"platform:{request.user.pk}"
        )
        security_event("instance.change_discarded", source=f"platform:{request.user.pk}")
        messages.success(request, gettext("Mudança descartada: vale a configuração em uso."))
    except (ValueError, RuntimeError, OSError) as exc:
        updates._error(request, exc)
    return redirect("platform:instance")
