"""The deployment agent on the update screens (#1243): its update, the wait after it, restart, rollback
and operational settings.
"""

from datetime import datetime

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods, require_safe
from packaging.version import InvalidVersion, Version

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.system.deployment_client import AgentError
from skeleton.system.releases import (
    agent_settings,
    restart_agent,
    rollback_agent,
    set_agent_setting,
)
from skeleton.system.releases import update_agent as request_agent_update
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import operation_status_response

from .guards import platform_page
from .updates_common import (
    AGENT_COMPONENT,
    AGENT_CONTINUATION_KEY,
    AGENT_WAIT_LIMIT,
    APPS,
    AREAS,
    CORE_COMPONENT,
    DIGEST,
    MAX_SET_CHANGES,
    PLATFORM,
    SET_SCOPES,
    _context,
    _error,
    _identifiers,
    _panel,
    _version_at_least,
    agent_client,
    error_text,
)
from .updates_forms import (
    AgentSettingForm,
    PlanForm,
)
from .updates_paths import agent_rows
from .updates_sources import _actor_label, _emails
from .updates_text import (
    AGENT_SETTING_TEXT,
    ERROR_TEXT,
    SETTING_ORIGIN_TEXT,
    _text,
    problem_sentence,
    setting_display,
)


def _start_agent_update(
    request, *, digest, required, action, identifiers=None, artifacts=None, scope=None, selection=None, optional=False
):
    """Ask the agent to replace itself and remember where to go after it restarts (#773).

    Raises what the agent raises, before anything is kept in the session. Without a version to wait
    for, only the old notice: the operator comes back to the step by hand. ``optional`` (#1241):
    the plan does not need this agent, so a failed update goes on to the plan with the current one.
    """
    result = request_agent_update(user=request.user, digest=digest)
    version = _text(result.get("version") if isinstance(result, dict) else None, 64) or _text(required, 64)
    try:
        Version(version or "")
    except InvalidVersion:
        messages.success(request, gettext("O agente está reiniciando. Atualize a página em alguns segundos."))
        return redirect("platform:updates")
    request.session[AGENT_CONTINUATION_KEY] = {
        "digest": digest,
        "required": version,
        "action": action,
        "identifiers": identifiers,
        "artifacts": artifacts if isinstance(artifacts, str) and DIGEST.fullmatch(artifacts) else None,
        # A core step chosen with its apps (#1092): after the restart, the same set is asked for.
        "scope": scope if scope in SET_SCOPES and identifiers is not None else None,
        # A set of apps chosen in the catalogue (#1241): asked for again after the restart.
        "selection": selection if identifiers is None and _valid_selection(selection) else None,
        "optional": optional is True,
        "started_at": timezone.now().isoformat(),
    }
    return redirect("platform:updates-agent-wait")


def _continuation(request):
    """The continuation kept in the session, checked again; a malformed one is dropped."""
    raw = request.session.get(AGENT_CONTINUATION_KEY)
    try:
        started = datetime.fromisoformat(raw["started_at"])
        Version(raw["required"])
        valid = bool(
            DIGEST.fullmatch(raw["digest"])
            and raw["action"] in ("core_update", "agent_only")
            and (raw["identifiers"] is None or _identifiers(raw["identifiers"]) == raw["identifiers"])
            and (raw["artifacts"] is None or DIGEST.fullmatch(raw["artifacts"]))
            and raw.get("scope") in (None, *SET_SCOPES)
            and (raw.get("selection") is None or _valid_selection(raw["selection"]))
            and raw.get("optional", False) in (True, False)
            and started.tzinfo is not None
        )
    except (KeyError, TypeError, ValueError, AttributeError, InvalidVersion):
        valid = False
    if not valid:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        return None
    return {**raw, "started_at": started}


def _valid_selection(value):
    """A set selection kept in the session: the kind and short identifiers only, as the form gave them."""
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str) or len(value) > 8:
        return False
    for key, item in value.items():
        items = item if isinstance(item, list) else [item]
        if not isinstance(key, str) or len(items) > MAX_SET_CHANGES:
            return False
        if not all(isinstance(entry, str) and 0 < len(entry) <= 128 for entry in items):
            return False
    return True


BOOT_REASON_TEXT = {
    "start_failed": gettext_lazy("parou ao iniciar"),
    "start_unconfirmed": gettext_lazy("não chegou a atender depois de três partidas"),
    "exec_failed": gettext_lazy("não pôde ser executado"),
}


def boot_error_text(value):
    """Why the volume's agent did not stay up (#1236): ``{"version", "reason", "cause", "code"}`` or None.

    Only the closed shape the agent sends; an unknown code is shown as a code, never as free text.
    """
    if not isinstance(value, dict) or value.get("reason") not in BOOT_REASON_TEXT:
        return None
    code = _text(value.get("code"), 100)
    return {
        "version": _text(value.get("version"), 64) or _text(value.get("candidate"), 80) or "—",
        "reason": str(BOOT_REASON_TEXT[value["reason"]]),
        "cause": (str(ERROR_TEXT[code]) if code in ERROR_TEXT else None) if code else None,
        "code": code if code and code not in ERROR_TEXT else None,
        "error_class": _text(value.get("error_class"), 64),
        "fallback": value.get("fallback") is True,
    }


def reconcile_text(value):
    """What the agent's last start did with the container's variables (#1237): names only."""
    if not isinstance(value, dict):
        return None

    def names(key):
        return [name for name in (value.get(key) or ())[:32] if _text(name, 64)]

    code = _text(value.get("error"), 100)
    result = {
        "changed": names("changed"),
        "kept": names("kept"),
        "variable": _text(value.get("variable"), 64),
        "error": (str(ERROR_TEXT[code]) if code in ERROR_TEXT else code) if code else None,
    }
    return result if result["changed"] or result["kept"] or result["error"] else None


def _catalog_agent_upgrade(request, version, source_id):
    """Update the agent directly from a verified catalogue core release (#1127); never trusts POST."""
    try:
        parsed = Version(version)
    except InvalidVersion:
        return HttpResponse(gettext("Identificação de release inválida."), status=400)
    try:
        inventory = agent_client().inventory()
        agent = inventory.get("agent") if isinstance(inventory, dict) else None
        if not isinstance(agent, dict) or not agent.get("self_update"):
            raise AgentError("agent_self_update_unavailable", 409)
        current = _text(agent.get("version"), 64)
        if current is not None:
            current_v = Version(current)
            if parsed == current_v:
                raise AgentError("agent_already_current", 409)
            if parsed < current_v:
                raise AgentError("agent_downgrade_forbidden", 409)
        status = agent_client().update_status()
        if any(row["version"] == version and row["source_id"] == source_id for row in agent_rows(status)):
            artifact = agent_client().fetch_release(component_id=AGENT_COMPONENT, version=version, source_id=source_id)
            digest = artifact.get("digest") if isinstance(artifact, dict) else None
            if artifact.get("kind") != "agent" or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                raise AgentError("package_verification_failed", 409)
            return _start_agent_update(request, digest=digest, required=version, action="agent_only")
        allowed = any(
            isinstance(row, dict)
            and row.get("component_id") == CORE_COMPONENT
            and row.get("state") == "available"
            and row.get("version") == version
            and row.get("source_id") == source_id
            for row in (status.get("releases") if isinstance(status, dict) else None) or ()
        )
        if not allowed:
            messages.error(
                request,
                gettext("A versão %(version)s não está disponível nas fontes verificadas.") % {"version": version},
            )
            return redirect("platform:updates")
        artifact = agent_client().fetch_release(component_id=CORE_COMPONENT, version=version, source_id=source_id)
        digest = artifact.get("digest") if isinstance(artifact, dict) else None
        offer = artifact.get("agent") if isinstance(artifact, dict) and isinstance(artifact.get("agent"), dict) else {}
        if artifact.get("kind") != "release" or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise AgentError("release_without_agent", 409)
        return _start_agent_update(
            request,
            digest=digest,
            required=offer.get("version") or version,
            action="agent_only",
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def update_agent(request):
    """Replace the agent from an uploaded release digest (#497) or a verified catalogue release (#1127).

    The wait page then goes on to the core plan (#773) or returns to /platform/updates/ for a
    standalone agent upgrade (#1127).
    """
    if "release" not in request.POST and request.POST.get("version") and request.POST.get("source_id"):
        version = _text(request.POST.get("version"), 64)
        source_id = _text(request.POST.get("source_id"), 128)
        if not (version and source_id):
            return HttpResponse(gettext("Identificação de release inválida."), status=400)
        return _catalog_agent_upgrade(request, version, source_id)
    digest = request.POST.get("release", "")
    if not DIGEST.fullmatch(digest):
        return HttpResponse(gettext("Digest de pacote inválido."), status=400)
    only = request.POST.get("only") == "agent"  # An uploaded agent package (#1153): no core plan after it.
    try:
        return _start_agent_update(
            request,
            digest=digest,
            required=_text(request.POST.get("version"), 64) if only else None,
            action="agent_only" if only else "core_update",
            identifiers=_identifiers(request.POST),
            artifacts=request.POST.get("artifacts", ""),
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


def _agent_progress(required):
    """Where the agent update stands: ``ready`` with this agent, and every alive node, on ``required``."""
    try:
        inventory = agent_client().inventory()
    except (ValueError, RuntimeError, OSError):
        return {"ready": False, "failed": False, "reachable": False, "current": None, "cluster": None, "problem": None}
    agent = inventory.get("agent") if isinstance(inventory.get("agent"), dict) else {}
    current = _text(agent.get("version"), 64)
    ready = _version_at_least(current, required)
    boot = agent.get("boot_error") if isinstance(agent.get("boot_error"), dict) else {}
    # The new agent did not stay up and this one serves again (#1236): the wait ends now.
    boot_failed = not ready and boot.get("version") == required
    try:
        cluster = agent_client().cluster()
    except (ValueError, RuntimeError, OSError):
        cluster = {"mode": "single"}
    nodes, problem, failed = None, None, boot_failed
    if cluster.get("mode") == "cluster":
        alive = [node for node in cluster.get("nodes") or () if node.get("alive")]
        behind = [node for node in alive if not _version_at_least(node.get("agent_version"), required)]
        ready = ready and not behind
        target = (cluster.get("agent_target") or {}).get("release")
        rows = []
        for node in behind:
            # A node that said it will not reach the current target ends the wait now (#937).
            code = node.get("problem") if target and node.get("problem_target") == target else None
            failed = failed or bool(code)
            rows.append(
                {
                    "node_id": node.get("node_id"),
                    "agent_version": node.get("agent_version"),
                    "problem": problem_sentence(code) if code else None,
                }
            )
        nodes = {"total": len(alive), "done": len(alive) - len(behind), "behind": rows}
        if cluster.get("problem"):
            problem = ERROR_TEXT.get(cluster["problem"]) or gettext(
                "O agente deste nó informou um problema (%(code)s); veja o log dele no servidor."
            ) % {"code": cluster["problem"]}
    return {
        "ready": ready and not failed,
        "failed": failed,
        "reachable": True,
        "current": current,
        "cluster": nodes,
        "problem": problem,
    }


def agent_wait_message(progress, required):
    """What the wait box says while the agent updates itself (#1163): versions and nodes."""
    parts = [gettext("O agente de deployment monta a versão nova, testa e reinicia. O site continua no ar.")]
    if progress["reachable"]:
        parts.append(
            gettext("Agente agora: %(current)s; versão esperada: %(required)s.")
            % {"current": progress["current"] or gettext("versão desconhecida"), "required": required}
        )
    else:
        parts.append(gettext("O agente está reiniciando; versão esperada: %(required)s.") % {"required": required})
    if progress["cluster"]:
        nodes = progress["cluster"]
        parts.append(
            ngettext(
                "%(done)s de %(total)s nó vivo na versão nova.",
                "%(done)s de %(total)s nós vivos na versão nova.",
                nodes["total"],
            )
            % {"done": nodes["done"], "total": nodes["total"]}
        )
    if progress["problem"]:
        parts.append(str(progress["problem"]))
    return " ".join(parts)


@platform_page(capability="updates.operate", writes=True)
@require_safe
@recent_authentication_required(allow_get=True)
def agent_wait_state(request):
    """Where the agent update stands (#1163), for the box of the wait page; only reads.

    The page itself takes the next step (the plan, or the failure) when the box opens it.
    """
    page = reverse("platform:updates-agent-wait")
    continuation = _continuation(request)
    if continuation is None:
        return operation_status_response("done", "", reverse("platform:updates"))
    required = continuation["required"]
    expired = timezone.now() - continuation["started_at"] > AGENT_WAIT_LIMIT
    progress = _agent_progress(required)
    if (expired or progress["failed"]) and continuation.get("optional") and progress["reachable"]:
        # #1241: the plan does not need this agent; the page goes on to it with a warning.
        return operation_status_response("done", gettext("O plano segue com o agente atual."), page)
    if expired or progress["failed"]:
        return operation_status_response("failed", gettext("A atualização do agente não terminou."), page)
    if progress["ready"]:
        return operation_status_response("done", gettext("Agente atualizado."), page)
    return operation_status_response("running", agent_wait_message(progress, required))


@platform_page(capability="updates.operate", writes=True)
@require_safe
@recent_authentication_required(allow_get=True)
def agent_wait(request):
    """Wait for the agent a core step updated (#773), then show that step's plan; only reads the agent."""
    continuation = _continuation(request)
    if continuation is None:
        return redirect("platform:updates")
    required = continuation["required"]
    expired = timezone.now() - continuation["started_at"] > AGENT_WAIT_LIMIT
    progress = _agent_progress(required)
    if (expired or progress["failed"]) and continuation.get("optional") and progress["reachable"]:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        messages.warning(
            request,
            gettext(
                "O agente de deployment não chegou à versão %(version)s; o plano segue com o agente atual "
                "(%(current)s). Veja o diagnóstico em Atualizações da plataforma."
            )
            % {"version": required, "current": progress["current"] or gettext("versão desconhecida")},
        )
        return _continue_after_agent(request, continuation, None)
    if expired:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        return render(
            request,
            "skeleton/web/platform/updates/agent-wait.html",
            _context(PLATFORM, flow="choose", wait_state="failed", required=required),
        )
    if progress["failed"]:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        return render(
            request,
            "skeleton/web/platform/updates/agent-wait.html",
            _context(PLATFORM, flow="choose", wait_state="failed", required=required, progress=progress),
        )
    if not progress["ready"]:
        return render(
            request,
            "skeleton/web/platform/updates/agent-wait.html",
            _context(
                PLATFORM,
                flow="choose",
                wait_state="waiting",
                required=required,
                progress=progress,
                wait_message=agent_wait_message(progress, required),
            ),
        )
    request.session.pop(AGENT_CONTINUATION_KEY, None)
    if continuation["action"] == "agent_only":
        messages.success(request, gettext("Agente atualizado para %(version)s.") % {"version": required})
        return redirect("platform:updates")
    message = gettext("Agente atualizado para %(version)s. Confira o impacto antes de aprovar.") % {"version": required}
    return _continue_after_agent(request, continuation, message)


def _continue_after_agent(request, continuation, message):
    """The plan the agent update came before (#773, #1241); ``message`` is the success notice, if any."""
    from .updates import _fetched_plan, _plan_page, _set_plan  # The planning screens import this module.

    identifiers = continuation["identifiers"]
    if continuation.get("selection"):
        if message:
            messages.success(request, message)
        selection = continuation["selection"]
        return _set_plan(request, selection, back=AREAS[APPS]["url_name"])
    if identifiers is not None and continuation.get("scope"):
        if message:
            messages.success(request, message)
        return _set_plan(
            request,
            {
                "kind": "core_step",
                "version": identifiers["version"],
                "source_id": identifiers["source_id"],
                "scope": continuation["scope"],
            },
            back="platform:updates",
        )
    if identifiers is None:
        if message:
            messages.success(request, message)
        initial = {"artifacts": continuation["artifacts"] or "", "action": continuation["action"]}
        return _plan_page(request, PlanForm(initial=initial))
    try:
        # The package is already in uploads/: no download, and the new agent checks it again.
        artifact = agent_client().fetch_release(**identifiers)
        return _fetched_plan(request, identifiers, artifact, message, automatic=False)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates")


def _describe_agent_restart(request):
    return Confirmation(
        title=gettext("Reiniciar o agente"),
        message=gettext(
            "O agente de deployment deste nó reinicia e volta em alguns segundos; o site continua no ar. "
            "Ao subir, ele confere o release ativo de novo e retoma a volta automática de uma operação interrompida."
        ),
        submit_label=gettext("Reiniciar o agente"),
        cancel_url=reverse("platform:updates"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_agent_restart)
@require_http_methods(["POST"])
@recent_authentication_required
def agent_restart(request):
    """Restart this node's agent (#1231); refused only while an operation or a preparation runs."""
    try:
        restart_agent(user=request.user)
        messages.success(
            request, gettext("O agente está reiniciando. Em alguns segundos esta página volta a mostrá-lo.")
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


def _describe_agent_rollback(request):
    return Confirmation(
        title=gettext("Voltar o agente à versão anterior"),
        message=gettext(
            "O agente de deployment deste nó volta à versão que tinha antes da última atualização dele e reinicia. "
            "Use quando o agente novo apresentar defeito. O núcleo e os aplicativos não mudam e o site continua no ar."
        ),
        submit_label=gettext("Voltar o agente"),
        cancel_url=reverse("platform:updates"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_agent_rollback)
@require_http_methods(["POST"])
@recent_authentication_required
def agent_rollback(request):
    """Put this node's agent back on its previous version (#1231): the route of the CLI's agent-rollback."""
    try:
        rollback_agent(user=request.user)
        messages.success(
            request,
            gettext("O agente está voltando à versão anterior. Em alguns segundos esta página volta a mostrá-lo."),
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


def _setting_initial(key, value, revision):
    initial = {"revision": revision}
    if key == "auto_rollback":
        initial["auto_rollback"] = "true" if value else "false"
    elif key == "update_check_interval":
        initial["update_check_interval"] = str(value)
    elif key == "rehearsal_max_bytes":
        initial["rehearsal_max_mb"] = value // (1024 * 1024)
    elif key == "recovery_paths":
        initial["recovery_paths"] = "\n".join(value)
    elif key == "backup":
        initial.update(
            backup_mode=value["mode"],
            restore_point=value["restore_point"],
            acknowledge_continuous_backup=value["acknowledge_continuous_backup"],
        )
    return initial


@platform_page(capability="updates.operate", writes=True)
@require_safe
def agent_settings_page(request):
    """Ajustes do agente (#1238): the page explains; the values and their forms load after (#1165)."""
    return render(request, "skeleton/web/platform/updates/agent-settings.html", _context(PLATFORM, "settings"))


@platform_page(capability="updates.operate", writes=True)
@require_safe
def agent_settings_panel(request):
    listing, agent_error, unsupported = None, None, False
    try:
        listing = agent_settings(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            unsupported = True  # An agent from before #1238.
        else:
            agent_error = error_text(exc)[0]
    rows, history = [], []
    if listing is not None and listing["revision"] is not None:
        for row in listing["settings"]:
            label, help_text = AGENT_SETTING_TEXT[row["key"]]
            rows.append(
                {
                    "key": row["key"],
                    "label": label,
                    "help": help_text,
                    "value": setting_display(row["key"], row["value"]),
                    "origin": row["origin"],
                    "origin_label": SETTING_ORIGIN_TEXT[row["origin"]],
                    "form": AgentSettingForm(
                        key=row["key"], initial=_setting_initial(row["key"], row["value"], listing["revision"])
                    ),
                }
            )
        names = _emails(entry["actor_id"] for entry in listing["history"])
        history = [
            {
                "at": entry["at"],
                "label": AGENT_SETTING_TEXT[entry["key"]][0],
                "change": f"{setting_display(entry['key'], entry['from'])} → {setting_display(entry['key'], entry['to'])}",
                "actor": _actor_label(names, entry["actor_id"]) or "—",
            }
            for entry in listing["history"]
        ]
    return _panel(
        request,
        "skeleton/web/platform/updates/agent-settings-panel.html",
        _context(
            PLATFORM,
            "settings",
            settings_rows=rows,
            history=history,
            revision=(listing or {}).get("revision"),
            agent_error=agent_error,
            unsupported=unsupported,
        ),
        title=gettext("Ajustes do agente"),
        back="platform:updates-agent-settings",
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def agent_setting(request, key):
    """Change one setting with the revision the page read (CAS, #1238); the agent checks the value again."""
    if key not in AGENT_SETTING_TEXT:
        raise Http404
    form = AgentSettingForm(request.POST, key=key)
    if not form.is_valid():
        for error in form.non_field_errors() or [gettext("Revise o valor informado.")]:
            messages.error(request, error)
        return redirect("platform:updates-agent-settings")
    try:
        set_agent_setting(
            user=request.user, key=key, value=form.cleaned_data["value"], revision=form.cleaned_data["revision"]
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-agent-settings")
    messages.success(
        request,
        gettext("%(setting)s: ajuste salvo. Vale a partir da próxima operação.")
        % {"setting": AGENT_SETTING_TEXT[key][0]},
    )
    return redirect("platform:updates-agent-settings")
