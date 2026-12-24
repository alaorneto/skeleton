"""Including another node (#1529, #1530): what the instance still needs, the code, the approval.

The regions of ``/platform/nodes/`` and its three pages. Everything comes from the agent of this node.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import (
    has_recent_authentication,
    recent_authentication_required,
    require_recent_authentication,
)
from skeleton.system import joining
from skeleton.system.node_joins import (
    approve_node_join,
    cancel_node_join,
    current_joins,
    issue_node_join,
    set_node_credential,
)
from skeleton.system.releases import NODE_ID
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.form_widgets import SecretInput

from . import updates
from .guards import platform_page

FAILURES = (ValueError, RuntimeError, OSError)
ITEMS = {
    "mode": gettext_lazy("Modo da instalação"),
    "database": gettext_lazy("Banco de dados"),
    "cache": gettext_lazy("Redis"),
    "files": gettext_lazy("Anexos"),
    "agents": gettext_lazy("Versão dos agentes"),
    "key": gettext_lazy("Chave mestra"),
    "credential": gettext_lazy("Senha dos nós seguidores"),
}
IN_ORDER = {
    "mode": gettext_lazy("A configuração é uma só para todos os nós."),
    "database": gettext_lazy("O endereço serve para os outros nós e usa TLS."),
    "cache": gettext_lazy("O endereço serve para os outros nós e usa TLS."),
    "files": gettext_lazy("Ficam ao alcance de todos os nós."),
    "agents": gettext_lazy("Todos sabem receber um nó."),
    "key": gettext_lazy("Nenhuma troca em andamento."),
    "credential": gettext_lazy("Testada e guardada pelo agente."),
}
STAGES = {
    "": gettext_lazy("Aprovado. O servidor novo busca a configuração."),
    "received": gettext_lazy("O servidor novo recebeu a configuração."),
    "database": gettext_lazy("O servidor novo testa o banco de dados."),
    "cache": gettext_lazy("O servidor novo testa o Redis."),
    "files": gettext_lazy("O servidor novo testa os anexos."),
    "configuration": gettext_lazy("O servidor novo gravou a configuração e instala a versão da instância."),
    "release": gettext_lazy("O servidor novo instala a versão da instância."),
}


# --------------------------------------------------------------------------- the regions of the panel


def preparation_card():
    """What the instance needs to take another node: ``{ready, rows}``; None where it does not apply."""
    try:
        answer = updates.agent_client().node_preparation()
    except FAILURES:
        return None  # An agent from before #1529, or the cluster configured by files.
    rows = []
    for item in answer["checks"]:
        code = item["code"]
        row = {
            "title": ITEMS[item["name"]],
            "detail": updates.problem_sentence(code) if code else IN_ORDER[item["name"]],
            "badge": "missing" if code else "ready",
            "badge_domain": "nodes" if code else None,
        }
        if item["name"] == "credential":
            row["action"] = {
                "label": gettext("Trocar senha") if code is None else gettext("Informar senha"),
                "url": reverse("platform:nodes-credential"),
                "icon": "lock",
            }
        rows.append(row)
    return {"ready": answer["ready"], "rows": rows} if rows else None


def _time(value):
    try:
        return f"{timezone.localtime(datetime.fromisoformat(value)):%H:%M}"
    except (TypeError, ValueError):
        return "—"


def join_cards():
    """``(requests waiting for the approval, the other inclusions)`` of the panel."""
    try:
        joins = current_joins()
    except FAILURES:
        return [], []
    requests, rows = [], []
    for join in joins:
        cancel = {
            "url": reverse("platform:nodes-join-cancel", kwargs={"selector": join["selector"]}),
            "method": "post",
            "icon": "close",
            "subject": join["node_id"],
        }
        if join["state"] == "requested" and join["fingerprint"]:
            requests.append(
                {
                    "eyebrow": gettext("%(node)s pede para entrar") % {"node": join["node_id"]},
                    "title": gettext("Compare a impressão: %(fingerprint)s") % {"fingerprint": join["fingerprint"]},
                    "detail": gettext(
                        "A tela do servidor novo mostra a mesma impressão. Se for diferente, recuse. O código vence "
                        "às %(time)s."
                    )
                    % {"time": _time(join["expires_at"])},
                    "primary": {
                        "label": gettext("Aprovar entrada"),
                        "url": reverse("platform:nodes-join-approve", kwargs={"selector": join["selector"]}),
                        "icon": "check",
                        "subject": join["node_id"],
                    },
                    "secondary": {"label": gettext("Recusar"), **cancel},
                }
            )
            continue
        row = _join_row(join)
        if join["cancellable"]:
            label = gettext("Cancelar código") if join["state"] == "open" else gettext("Cancelar")
            row["action"] = {"label": label, **cancel}
        elif join["state"] in ("failed", "expired", "cancelled"):
            row["action"] = {
                "label": gettext("Gerar outro código"),
                "url": f"{reverse('platform:nodes-join')}?node={join['node_id']}",
                "icon": "plus",
                "subject": join["node_id"],
            }
        rows.append(row)
    # One line per name: a new code for a node replaces what the last one said.
    seen, latest = set(), []
    for row in rows:
        if row["title"] not in seen:
            latest.append(row)
        seen.add(row["title"])
    return requests, latest


def _join_row(join):
    state, badge, domain = join["state"], "running", None
    if state == "open":
        badge, domain = "waiting", "nodes"
        detail = gettext("Código gerado às %(created)s, ainda sem uso. Vence às %(expires)s.") % {
            "created": _time(join["created_at"]),
            "expires": _time(join["expires_at"]),
        }
    elif state == "joined":
        badge, detail = "done", gettext("Entrou às %(time)s.") % {"time": _time(join["changed_at"])}
    elif state == "expired":
        badge = "expired"
        detail = (
            updates.problem_sentence(join["error"])
            if join["error"]
            else gettext("O código venceu sem que o servidor entrasse.")
        )
    elif state in ("failed", "cancelled"):
        badge = state
        detail = updates.problem_sentence(join["error"]) if join["error"] else gettext("Cancelado por quem administra.")
    else:
        detail = STAGES[join["stage"]]
    return {"title": join["node_id"], "detail": detail, "badge": badge, "badge_domain": domain}


def _trail(label):
    return [{"label": gettext("Nós"), "url": reverse("platform:nodes")}, {"label": label}]


# --------------------------------------------------------------------------- the password of the nodes


class CredentialForm(forms.Form):
    password = forms.CharField(
        label=gettext_lazy("Senha da role skeleton_agent"),
        max_length=1024,
        strip=False,
        widget=SecretInput(purpose="service"),
        help_text=gettext_lazy(
            "É a senha criada com as roles do banco. O agente testa e guarda; ela não volta a aparecer."
        ),
    )


@sensitive_post_parameters("password")
@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "HEAD", "POST"])
def node_credential(request):
    """The confirmation of identity comes before the form: a suspended POST would keep the password."""
    if not has_recent_authentication(request):
        if request.method == "POST":
            messages.info(request, gettext("Confirme sua identidade e informe a senha de novo."))
            return redirect("platform:nodes-credential")
        require_recent_authentication(request)
    form, status = CredentialForm(request.POST or None), 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                set_node_credential(user=request.user, password=form.cleaned_data["password"])
            except FAILURES as error:
                form.add_error("password", str(updates.error_text(error)[0]))
                status = 409
            else:
                messages.success(request, gettext("Senha testada e guardada."))
                return redirect("platform:nodes")
    return render(
        request,
        "skeleton/web/platform/nodes-credential.html",
        {
            "platform_section": "nodes",
            "form": form,
            "breadcrumbs": _trail(gettext("Senha dos nós seguidores")),
            "cancel_url": reverse("platform:nodes"),
        },
        status=status,
    )


# --------------------------------------------------------------------------- the code


class JoinForm(forms.Form):
    node_id = forms.RegexField(
        label=gettext_lazy("Nome do nó"),
        regex=rf"^{NODE_ID.pattern}",
        max_length=40,
        widget=forms.TextInput(attrs={"placeholder": "no-2", "autocomplete": "off", "spellcheck": "false"}),
        help_text=gettext_lazy("Letras minúsculas, números e hífen, até 40 caracteres. Não muda depois."),
        error_messages={"invalid": gettext_lazy("Use só letras minúsculas, números e hífen.")},
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required
def node_join(request):
    """The name of the new node; the answer of the POST is the only page that ever shows the code."""
    suggested = request.GET.get("node", "")
    form = JoinForm(request.POST or None, initial={"node_id": suggested if NODE_ID.fullmatch(suggested) else ""})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            node_id = form.cleaned_data["node_id"]
            try:
                code = issue_node_join(user=request.user, node_id=node_id)
            except FAILURES as error:
                form.add_error("node_id", str(updates.error_text(error)[0]))
                status = 409
            else:
                return _code_page(request, node_id, code)
    return render(
        request,
        "skeleton/web/platform/nodes-join.html",
        {
            "platform_section": "nodes",
            "form": form,
            "breadcrumbs": _trail(gettext("Incluir nó")),
            "cancel_url": reverse("platform:nodes"),
        },
        status=status,
    )


def _code_page(request, node_id, code):
    from skeleton.accounts.idp.clients import canonical_origin

    title = gettext("Código para incluir %(node)s") % {"node": node_id}
    return render(
        request,
        "skeleton/web/platform/nodes-join-code.html",
        {
            "platform_section": "nodes",
            "title": title,
            "code": code,
            "address": canonical_origin(request),
            "expires": f"{timezone.localtime(timezone.now() + timedelta(seconds=joining.CODE_TTL_S)):%H:%M}",
            "breadcrumbs": _trail(title),
        },
    )


# --------------------------------------------------------------------------- the decision


def _join(selector):
    """The inclusion the person acts on, as the agent has it now."""
    if not joining.SELECTOR.fullmatch(selector or ""):
        raise Http404
    try:
        joins = updates.agent_client().node_joins()
    except FAILURES:
        return None
    return next((join for join in joins if join["selector"] == selector), None)


def _describe_approve(request, selector):
    join = _join(selector)
    if join is None or join["state"] != "requested" or not join["fingerprint"]:
        return None
    return Confirmation(
        title=gettext("Aprovar a entrada de %(node)s?") % {"node": join["node_id"]},
        subject=gettext("Impressão %(fingerprint)s") % {"fingerprint": join["fingerprint"]},
        message=gettext("Aprove só se a tela do servidor novo mostra exatamente esta impressão."),
        consequences=(
            gettext("A chave mestra e a configuração da instância, com as senhas"),
            gettext("O acesso ao banco como nó seguidor, sem a credencial que migra o banco"),
            gettext("A versão instalada e os aplicativos em uso"),
        ),
        consequences_title=gettext("O que o servidor recebe"),
        submit_label=gettext("Aprovar entrada"),
        cancel_url=reverse("platform:nodes"),
        eyebrow=gettext("Nós da instância"),
        hidden={"fingerprint": join["fingerprint"], "node_id": join["node_id"]},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "nodes"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_approve)
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def node_join_approve(request, selector):
    if request.method != "POST":  # Nothing to confirm any more: it was decided, or its time ended.
        messages.info(request, gettext("Este pedido não espera mais uma decisão."))
        return redirect("platform:nodes")
    node_id = request.POST.get("node_id", "")
    if not joining.SELECTOR.fullmatch(selector) or not NODE_ID.fullmatch(node_id):
        raise Http404
    try:
        approve_node_join(
            user=request.user, selector=selector, fingerprint=request.POST.get("fingerprint", "")[:32], node_id=node_id
        )
        messages.success(
            request, gettext("Entrada aprovada: %(node)s recebe a configuração e instala a versão.") % {"node": node_id}
        )
    except FAILURES as exc:
        updates._error(request, exc)
    return redirect("platform:nodes")


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def node_join_cancel(request, selector):
    """The code, the request or the approval, before the server receives anything. Another code undoes it."""
    join = _join(selector)
    try:
        cancel_node_join(user=request.user, selector=selector, node_id=join["node_id"] if join else "")
        messages.success(request, gettext("Inclusão cancelada. O código não vale mais."))
    except FAILURES as exc:
        updates._error(request, exc)
    return redirect("platform:nodes")
