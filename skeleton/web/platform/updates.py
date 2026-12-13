"""Versions and updates of the platform (/platform/updates/), in steps.

The web process only asks the independent deployment agent for previews and
approvals; it never runs pip, migrations or DDL. Mutations require a platform
administrator, CSRF and a recent authentication. The upload handler is bounded
and installed before CSRF parses the multipart body, in place of the global
attachment bound (``SKELETON_PACKAGE_MAX_BYTES`` instead of ``SKELETON_UPLOAD_MAX_BYTES``).
"""

import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from django.contrib import messages
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe
from packaging.version import InvalidVersion, Version

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system.deployment_client import AgentError, sanitize_details
from skeleton.system.models import ComponentInstallation, DeploymentOperation
from skeleton.system.releases import (
    CLOSED_PREVIEW_STATES,
    PUBLISHER_ID,
    RESCUE_CODE_ID,
    RESCUE_COOKIE,
    RESCUE_PATH,
    UPSTREAM_REPOSITORY,
    DeploymentUnavailable,
    accept_catalogue_digest,
    add_rescue_code,
    add_update_publisher,
    agent_client,
    agent_settings,
    approver_rescue_ticket,
    confirm_operation,
    discard_preview,
    installation_diagnostics,
    invalidate_update_notice,
    operation_logs,
    plan_artifact,
    plan_scope,
    preview_is_stale,
    preview_status,
    probe_update_source,
    prune_listing,
    reconcile_operation,
    record_preview,
    remember_update_notice,
    remove_update_publisher,
    remove_update_source,
    repair_history,
    request_preview,
    request_recovery,
    request_set_preview,
    require_release_operator,
    rescue_codes,
    restart_agent,
    restore_update_publishers,
    restore_update_sources,
    retry_submission,
    revoke_rescue_code,
    revoke_rescue_sessions,
    rollback_agent,
    run_repair,
    save_update_source,
    set_agent_setting,
    submission_can_retry,
    update_publishers,
    update_sources,
)
from skeleton.system.releases import update_agent as request_agent_update
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import operation_status_response, render_fragment

from .guards import platform_page
from .updates_codes import remedy_of
from .updates_forms import (  # noqa: F401 - the facade of #929
    PACKAGE_ACTIONS,
    AgentSettingForm,
    BoundedPackageUpload,
    ConfirmationForm,
    DigestAcceptForm,
    PlanForm,
    PublisherConfirmForm,
    PublisherForm,
    RecoveryForm,
    SetPlanForm,
    SourceForm,
    SuggestionsRefused,
    UploadForm,
    _plan_values,
    digest_conflict,
    parse_suggestions,
    plan_heading,
    selectable_problems,
)
from .updates_text import (  # noqa: F401 - the facade of #929
    AGENT_SETTING_TEXT,
    BLOCKED_TEXT,
    BUILD_CAUSE_TEXT,
    DIAGNOSTIC_CHECK_TEXT,
    ERROR_TEXT,
    NOTICE_CODES,
    PROBLEM_TEXT,
    RECOVERY_TEXT,
    REPAIR_TEXT,
    SETTING_ORIGIN_TEXT,
    _Missing,
    _text,
    build_cause_text,
    describe_problems,
    diagnostic_sentence,
    problem_sentence,
    setting_display,
)

__all__ = [
    "accept_digest",
    "add_dependency",
    "agent_setting",
    "agent_settings_page",
    "agent_settings_panel",
    "agent_restart",
    "agent_rollback",
    "agent_wait",
    "apps_overview",
    "available",
    "diagnostics",
    "diagnostics_panel",
    "discard",
    "fetch_release",
    "installed",
    "operation",
    "operations",
    "plan",
    "preview",
    "prune",
    "prune_panel",
    "publishers",
    "remove_publisher",
    "remove_source",
    "repair",
    "rescue",
    "rescue_code",
    "rescue_panel",
    "rescue_revoke",
    "rescue_sessions",
    "logs",
    "logs_panel",
    "restore_publishers",
    "restore_sources",
    "set_preview",
    "sources",
    "status_link",
    "update_agent",
    "upload",
]

# Two areas (#822): where the update of the platform (core and agent) and that of the apps start.
# The engine is one: a core plan may carry apps, so plan, approval and follow-up are shared and
# take the area of the operation.
PLATFORM, APPS = "platform", "apps"
AREAS = {
    PLATFORM: {
        "section": "updates",
        "url_name": "platform:updates",
        "eyebrow": gettext_lazy("Plataforma"),
        "title": gettext_lazy("Atualizações da plataforma"),
        "description": gettext_lazy(
            "Veja a versão do núcleo e do agente de deployment e atualize a plataforma. "
            "Nada é aplicado sem que você confira o impacto e aprove."
        ),
        "tabs": (
            ("overview", gettext_lazy("Visão geral"), "platform:updates", ""),
            ("history", gettext_lazy("Histórico"), "platform:updates-operations", "?area=platform"),
            ("sources", gettext_lazy("Fontes"), "platform:updates-sources", ""),
            ("publishers", gettext_lazy("Publicadores"), "platform:updates-publishers", ""),
            ("rescue", gettext_lazy("Resgate"), "platform:updates-rescue", ""),
            ("diagnostics", gettext_lazy("Diagnóstico"), "platform:updates-diagnostics", ""),
            ("settings", gettext_lazy("Ajustes do agente"), "platform:updates-agent-settings", ""),
            ("upload", gettext_lazy("Enviar pacote"), "platform:updates-upload", "?area=platform"),
        ),
    },
    APPS: {
        "section": "updates-apps",
        "url_name": "platform:updates-apps",
        "eyebrow": gettext_lazy("Aplicativos"),
        "title": gettext_lazy("Atualizações de aplicativos"),
        "description": gettext_lazy(
            "Instale, atualize ou retire aplicativos desta instância. "
            "Cada mudança passa por uma prévia do impacto antes de ser aprovada."
        ),
        "tabs": (
            ("overview", gettext_lazy("Visão geral"), "platform:updates-apps", ""),
            ("history", gettext_lazy("Histórico"), "platform:updates-operations", "?area=apps"),
            ("upload", gettext_lazy("Enviar pacote"), "platform:updates-upload", "?area=apps"),
        ),
    },
}
# The steps of one plan (#823): the only numbered sequence of the area.
FLOW_STEPS = (
    ("choose", gettext_lazy("Escolher")),
    ("review", gettext_lazy("Conferir o impacto")),
    ("approve", gettext_lazy("Aprovar")),
    ("follow", gettext_lazy("Acompanhar")),
)
# Operation states that are still running or waiting for the agent.
ACTIVE_STATES = ("approved", "queued", "running", "submission_failed", "interrupted")


def area_of(action):
    """The area of a plan or operation: the core update is the platform's, the rest the apps'."""
    return PLATFORM if action == "core_update" else APPS


def _area(value):
    return value if value in AREAS else PLATFORM


def _context(area, tab=None, *, flow=None, **values):
    """The area (menu, header and tabs) and, on the pages of one plan, its step (#822, #823)."""
    meta = AREAS[_area(area)]
    tabs = [
        {"id": tab_id, "label": label, "url": reverse(url_name) + query, "current": tab_id == tab}
        for tab_id, label, url_name, query in meta["tabs"]
    ]
    steps = None
    if flow is not None:
        index = [step_id for step_id, _label in FLOW_STEPS].index(flow)
        steps = [
            {"number": number, "label": label, "current": number - 1 == index, "done": number - 1 < index}
            for number, (_step_id, label) in enumerate(FLOW_STEPS, start=1)
        ]
    return {
        "platform_section": meta["section"],
        "area": _area(area),
        "area_meta": {**meta, "url": reverse(meta["url_name"]), "tabs": tabs},
        "flow_steps": steps,
        "updates_help": guide_url(),
        **values,
    }


def error_text(exc):
    """The sentence for an agent failure, never the bare code; and whether it only informs."""
    if isinstance(exc, DeploymentUnavailable):
        return gettext("O agente de deployment não está disponível ou não foi configurado nesta instalação."), False
    code = getattr(exc, "code", type(exc).__name__)
    if code in ERROR_TEXT:
        # Not every code is a failure (#1047): "still working" and "already current" inform.
        cause = build_cause_text(getattr(exc, "details", ()))
        text = str(ERROR_TEXT[code])
        return (f"{text} {cause}" if cause else text), code in NOTICE_CODES
    return gettext("Não foi possível concluir a operação. Código para o suporte: %(value1)s.") % {"value1": code}, False


def log_id_of(exc):
    """The run whose logs explain a failure (#1232): set by the page, or the agent's ``log_id`` detail."""
    value = getattr(exc, "log_id", None)
    if value is None:
        value = next(
            (
                item["log_id"]
                for item in getattr(exc, "details", ()) or ()
                if isinstance(item, dict) and item.get("log_id")
            ),
            None,
        )
    try:
        return str(UUID(str(value))) if value is not None else None
    except ValueError:
        return None


# Where each remedy of an error code (#1240, ``updates_codes.REMEDIES``) is done on the screen.
ERROR_REMEDY_LINKS = {
    "diagnostics": ("platform:updates-diagnostics", gettext_lazy("Abrir Diagnóstico")),
    "repair_release": ("platform:updates-diagnostics", gettext_lazy("Abrir Diagnóstico")),
    "restart_services": ("platform:updates-diagnostics", gettext_lazy("Abrir Diagnóstico")),
    "prune": ("platform:updates-prune", gettext_lazy("Ver o que pode ser apagado")),
    "rescue_console": ("platform:updates-rescue", gettext_lazy("Abrir Resgate")),
    "recovery": ("platform:updates-operations", gettext_lazy("Abrir o Histórico")),
    "prepare_again": ("platform:updates", gettext_lazy("Voltar às atualizações")),
    "agent_update": ("platform:updates", gettext_lazy("Ver o agente")),
    "sources": ("platform:updates-sources", gettext_lazy("Ver as fontes")),
    "publishers": ("platform:updates-publishers", gettext_lazy("Ver os publicadores")),
    "settings": ("platform:updates-agent-settings", gettext_lazy("Ver os ajustes do agente")),
    "nodes": ("platform:nodes", gettext_lazy("Ver os nós")),
    "upload_package": ("platform:updates-upload", gettext_lazy("Enviar pacote")),
}


def error_remedy(exc):
    """The link that does the remedy of an agent failure (#1240), or None: retry, none, publisher, infrastructure."""
    code = getattr(exc, "code", None)
    entry = ERROR_REMEDY_LINKS.get(remedy_of(code)) if isinstance(code, str) else None
    return {"url": reverse(entry[0]), "label": str(entry[1])} if entry else None


def _error(request, exc):
    text, notice = error_text(exc)
    log_id = log_id_of(exc)
    if log_id is not None:
        url = reverse("platform:updates-logs", kwargs={"run_id": log_id})
        text = format_html('{} <a href="{}">{}</a>', text, url, gettext("Ver o log"))
    remedy = error_remedy(exc)
    if remedy is not None and not notice:
        text = format_html('{} <a href="{}">{}</a>', text, remedy["url"], remedy["label"])
    (messages.info if notice else messages.error)(request, text)


def _installed_components():
    inventory = agent_client().inventory()
    return {
        entry["manifest"]["app_id"] for entry in inventory.get("apps", []) if entry.get("state") != "schema_retained"
    }


def _plan_page(
    request,
    form,
    *,
    status=200,
    artifact=None,
    problems=(),
    plan_action="",
    plan_artifacts="",
    agent_offer=None,
    manual=None,
):
    """The plan before its preview (#823): a summary and one button when the plan came prefilled.

    The full form (operation, digests, app IDs) is the advanced, manual path, on a page of its
    own (one field form per page, #1104): it opens by itself when it comes back with an error or
    when nothing came prefilled.
    """
    values = _plan_values(form)
    if manual is None:
        manual = bool(form.errors) if form.is_bound else not (values["artifacts"] or values["app_ids"])
    template = "plan_manual.html" if manual else "plan.html"
    return render(
        request,
        f"skeleton/web/platform/updates/{template}",
        _context(
            area_of(plan_action or values["action"]),
            flow="choose",
            plan_manual=manual,
            plan_values=values,
            plan_heading=plan_heading(values, artifact),
            plan_form=form,
            artifact=artifact,
            problems=problems,
            problem_suggestions=any(problem.get("suggestions") for problem in problems),
            plan_action=plan_action,
            plan_artifacts=plan_artifacts,
            agent_offer=agent_offer,
        ),
        status=status,
    )


def _agent_behind(artifact):
    """The agent inventory when this release needs a newer agent before its core; else ``None``.

    An agent of #1145 says whether it runs the deployment protocol of the release (one agent per
    major); an older agent answers nothing about it and keeps the line rule of #500. A release
    package that brings a newer transition agent (#1209) needs it first, whatever the protocol.
    """
    from skeleton.versioning import release_line

    if artifact.get("kind") != "release":
        return None
    protocol = (artifact.get("agent") or {}).get("protocol")
    if isinstance(protocol, dict):
        if protocol.get("supported") is not False and not brings_transition_agent(artifact):
            return None
        try:
            return agent_client().inventory().get("agent") or {}
        except (ValueError, RuntimeError, OSError):
            return None  # The preview's own agent_update_required check still applies.
    try:
        agent = agent_client().inventory().get("agent") or {}
        if agent.get("version") and release_line(agent["version"]) < release_line(
            artifact["core"]["manifest"]["version"]
        ):
            return agent
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        return None  # The preview's own agent_update_required check still applies.
    return None


def _transition(version):
    """Whether ``version`` is a transition agent's (#1154): the agent shipped by a core of major 0."""
    try:
        return Version(version).major == 0
    except (InvalidVersion, TypeError):
        return False


def brings_transition_agent(artifact):
    """Whether a release package brings a transition agent newer than the installed one (#1209).

    While the core is in major 0, its release package carries the agent built from the same
    source, the only one sure to accept that release's packages: a rule changed inside the same
    protocol, such as the wheel rules of 0.22.0, already refuses it on an older agent.
    """
    offer = artifact.get("agent") if isinstance(artifact, dict) else None
    if not isinstance(offer, dict) or offer.get("update_required") is not True:
        return False
    return _transition(_text(offer.get("version"), 64))


def manual_update(agent, digest=None):
    """The closed shape of the agent's ``manual_update`` (#775), or ``None`` for the generic text.

    Only ``container`` (#932): the agent comes from a new image or the ``agent_code`` volume.
    """
    raw = agent.get("manual_update") if isinstance(agent, dict) else None
    if isinstance(raw, dict) and raw.get("layout") == "container":
        return {"layout": "container"}
    return None


def _agent_offer(artifact):
    """How the agent of a release package that offers a newer one gets installed here, or ``None``.

    ``{"self_update": bool, "manual": manual_update(...), "before_core": bool}``; the inventory is asked only then.
    """
    if not (artifact.get("agent") or {}).get("update_required"):
        return None
    try:
        agent = agent_client().inventory().get("agent") or {}
    except (ValueError, RuntimeError, OSError):
        return {"self_update": False, "manual": None, "before_core": brings_transition_agent(artifact)}
    return {
        "self_update": bool(agent.get("self_update")),
        "manual": manual_update(agent, artifact.get("digest")),
        "before_core": brings_transition_agent(artifact),  # Never optional (#1209).
    }


# The agent update that a core step starts (#773): after the restart, the wait page goes on to the
# plan by itself. Only identifiers kept in this session, never trust: the new agent fetches and
# checks the package again, and the operator still confirms the plan.
AGENT_CONTINUATION_KEY = "platform.updates.agent_continuation"
AGENT_WAIT_LIMIT = timedelta(minutes=30)
DIGEST = re.compile("[0-9a-f]{64}")


def _identifiers(values):
    """``component_id``, ``version`` and ``source_id`` of a catalogue step, or ``None``."""
    identifiers = {name: values.get(name, "") for name in ("component_id", "version", "source_id")}
    if all(isinstance(value, str) and 0 < len(value) <= 128 for value in identifiers.values()):
        return identifiers
    return None


def _start_agent_update(request, *, digest, required, action, identifiers=None, artifacts=None, scope=None):
    """Ask the agent to replace itself and remember where to go after it restarts (#773).

    Raises what the agent raises, before anything is kept in the session. Without a version to wait
    for, only the old notice: the operator comes back to the step by hand.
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
            and started.tzinfo is not None
        )
    except (KeyError, TypeError, ValueError, AttributeError, InvalidVersion):
        valid = False
    if not valid:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        return None
    return {**raw, "started_at": started}


def _agent_first(request, artifact, agent, *, identifiers=None, artifacts=None, automatic=True, scope=None):
    """A core step that needs a newer agent (#500, #773).

    With an agent that replaces itself, the step starts by updating it and goes on to the wait page;
    otherwise (or when the agent refuses), "Atualize o agente primeiro" says what to do here.
    """
    offer = artifact.get("agent") or {}
    protocol = offer.get("protocol") if isinstance(offer.get("protocol"), dict) else {}
    if protocol.get("supported") is not False:
        protocol = {}  # A transition agent (#1209): the release's agent, not a protocol, is what is missing.
    package = None
    if protocol.get("supported") is False and _text(protocol.get("required"), 16):
        package = agent_package_for(protocol["required"])  # One agent per major (#1153).
    if automatic and package is not None and agent.get("self_update"):
        try:
            fetched = agent_client().fetch_release(
                component_id=AGENT_COMPONENT, version=package["version"], source_id=package["source_id"]
            )
            if fetched.get("kind") != "agent" or not DIGEST.fullmatch(str(fetched.get("digest"))):
                raise AgentError("package_verification_failed", 409)
            return _start_agent_update(
                request,
                digest=fetched["digest"],
                required=package["version"],
                action="core_update",
                identifiers=identifiers,
                artifacts=artifacts,
                scope=scope,
            )
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
    elif automatic and offer.get("update_required") and agent.get("self_update"):
        try:
            return _start_agent_update(
                request,
                digest=artifact["digest"],
                required=offer.get("version"),
                action="core_update",
                identifiers=identifiers,
                artifacts=artifacts,
                scope=scope,
            )
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
    return render(
        request,
        "skeleton/web/platform/updates/agent-first.html",
        _context(
            PLATFORM,
            flow="choose",
            artifact=artifact,
            agent=agent,
            identifiers=identifiers,
            plan_artifacts=artifacts,
            manual=manual_update(agent, artifact.get("digest")),
            package=package,
            protocol=protocol,
        ),
    )


# --------------------------------------------------------------------------- steps


CORE_ORIGIN_LABELS = {
    "installed": gettext_lazy("pacote instalado"),
    "source": gettext_lazy("código-fonte"),
    "unknown": gettext_lazy("desconhecida"),
}


def running_core():
    """The running core release, with a translated label for its origin code (#364)."""
    from skeleton.versioning import core_version

    core = core_version()
    return {**core, "origin_label": CORE_ORIGIN_LABELS.get(core["origin"], core["origin"])}


# The guide section for an agent updated by hand, by layout (#775).
AGENT_GUIDE_ANCHORS = {"container": "atualizar-o-agente-nos-containers-772"}


def agent_guide(agent):
    """The documentation of this core release that says how this agent is updated by hand."""
    manual = manual_update(agent)
    anchor = AGENT_GUIDE_ANCHORS.get((manual or {}).get("layout"), "atualizar-o-agente")
    return f"{_documentation_base()}/deployment.md#{anchor}"


def _documentation_base():
    version = running_core().get("version")
    reference = f"v{version}" if isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version) else "main"
    return f"https://github.com/{UPSTREAM_REPOSITORY}/blob/{reference}/docs"


def guide_url():
    """The operator's update guide of the running core release (#823), the "Como funciona" link."""
    return f"{_documentation_base()}/updates.md"


def _cluster_panel():
    """The cluster panel of the platform page; an agent of one node (or older) has none."""
    try:
        cluster = agent_client().cluster()
    except (ValueError, RuntimeError, OSError):
        return {"mode": "single"}
    nodes = cluster.get("nodes") or ()
    # One line here; the nodes themselves are on /platform/nodes/ (#939).
    return {
        **cluster_problem_text(cluster),
        "alive": sum(1 for node in nodes if node.get("alive")),
        "total": len(nodes),
    }


def cluster_problem_text(cluster):
    """The cluster with its problem as a sentence; the code is closed and bounded by sanitize_cluster."""
    if not cluster.get("problem"):
        return cluster
    return {**cluster, "problem": problem_sentence(cluster["problem"])}


def _check_summary(status):
    """When the sources were last consulted, how each one answered and whether a consultation runs (#1163)."""
    check = status.get("check") if isinstance(status.get("check"), dict) else {}
    return {
        "loaded": bool(status),
        "checked_at": _text(status.get("checked_at")),
        "sources": _source_rows(status),
        "running": check.get("state") == "running",
    }


def describe_plan(plan):
    """What a plan installs or takes out, for a list (#821): "Núcleo 0.9.0", "org.example.notes 1.4.0"."""
    if not isinstance(plan, dict):
        return ""
    components = plan.get("components") if isinstance(plan.get("components"), list) else []
    versions = {
        component["component_id"]: component.get("version")
        for component in components
        if isinstance(component, dict) and isinstance(component.get("component_id"), str)
    }
    parts = []
    for component in sorted(plan_scope(plan), key=lambda item: (item != CORE_COMPONENT, item)):
        name = gettext("Núcleo") if component == CORE_COMPONENT else component
        version = None if plan.get("action") == "uninstall" else _text(versions.get(component), 64)
        parts.append(f"{name} {version}" if version else name)
    return ", ".join(parts)


def _described(rows):
    rows = list(rows)
    for row in rows:
        row.target = describe_plan(row.plan)
    return rows


def open_previews(area):
    """Plans of the area awaiting approval (#821, #822), the newest first."""
    rows = DeploymentOperation.objects.filter(state="preview").order_by("-created_at")
    rows = rows.filter(operation="core_update") if area == PLATFORM else rows.exclude(operation="core_update")
    return _described(rows[:10])


def active_operations():
    """Operations approved and not finished yet, of any area: only one runs at a time."""
    return list(DeploymentOperation.objects.filter(state__in=ACTIVE_STATES).order_by("-created_at")[:5])


def _chosen_target(request):
    """The core version the operator chose (#653): ``?target=`` or the one kept in the session."""
    target = _text(request.GET.get("target"), 64)
    if target is None:
        return request.session.get(TARGET_SESSION_KEY)
    if target == "latest":  # The default path again: forget the chosen version.
        request.session.pop(TARGET_SESSION_KEY, None)
        return None
    return target


TARGET = re.compile(r"[0-9A-Za-z.+-]{1,64}")
PANEL_BASE = "skeleton/web/platform/base.html"


def _panel(request, template, context, *, title, back):
    """An agent panel of the update screens (#1165): the region alone, or inside the shell without JavaScript."""
    return render_fragment(request, template, context, title=title, base_template=PANEL_BASE, back_url=reverse(back))


def _agent_reads():
    """``(inventory, update status, error sentence)`` for an update panel (#1165); never a flash message.

    The status read here also refreshes the menu notice, so the pages never ask the agent for it.
    """
    try:
        inventory = agent_client().inventory()
    except (ValueError, RuntimeError, OSError) as exc:
        return {}, {}, error_text(exc)[0]
    inventory = inventory if isinstance(inventory, dict) else {}
    try:
        status = agent_client().update_status()
    except (ValueError, RuntimeError, OSError) as exc:
        return inventory, {}, error_text(exc)[0]
    status = status if isinstance(status, dict) else {}
    if status:
        remember_update_notice(status)
    return inventory, status, None


@platform_page(capability="updates.operate", writes=True)
@require_safe
def installed(request):
    """Atualizações da plataforma (#822): only what the database knows (#1165); the agent's panels load after.

    ``?target=`` (the version chosen in the form of the core card) goes to the panel as is.
    """
    target = _text(request.GET.get("target"), 64)
    return render(
        request,
        "skeleton/web/platform/updates/platform.html",
        _context(
            PLATFORM,
            "overview",
            core=running_core(),
            target=target if target and TARGET.fullmatch(target) else None,
            pending=open_previews(PLATFORM),
            active=active_operations(),
            components=ComponentInstallation.objects.order_by("kind", "component_id"),
        ),
    )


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


@platform_page(capability="updates.operate", writes=True)
@require_safe
def platform_panel(request, target=None):
    """The core, the agent and the consultation of the sources (#1165): the agent's part of the page."""
    if target is not None and not TARGET.fullmatch(target):
        raise Http404
    inventory, status, agent_error = _agent_reads()
    paths = update_paths(status, _component_names(inventory))
    if target == "latest":  # The default path again: forget the chosen version.
        request.session.pop(TARGET_SESSION_KEY, None)
        chosen = None
    else:
        chosen = target if target is not None else request.session.get(TARGET_SESSION_KEY)
    paths, reached = toward_target(paths, chosen)
    if reached:
        request.session.pop(TARGET_SESSION_KEY, None)
    mark_agent_first(paths, inventory.get("agent"))
    core_card = next((card for card in paths if card["component_id"] == CORE_COMPONENT), None)
    return _panel(
        request,
        "skeleton/web/platform/updates/platform-panel.html",
        _context(
            PLATFORM,
            "overview",
            agent_error=agent_error,
            core=running_core(),
            inventory=inventory or None,
            agent_guide=agent_guide(inventory.get("agent")),
            agent_upgrade=agent_upgrade(status, inventory.get("agent")),
            boot_error=boot_error_text((inventory.get("agent") or {}).get("boot_error")),
            reconciled=reconcile_text(inventory.get("config_reconcile")),
            check=_check_summary(status),
            core_card=core_card,
            app_updates=sum(1 for card in paths if card["component_id"] != CORE_COMPONENT and card["latest"]),
            releases=[
                row
                for row in status.get("releases") or ()
                if isinstance(row, dict) and row.get("component_id") == CORE_COMPONENT
            ],
        ),
        title=gettext("Núcleo e agente"),
        back="platform:updates",
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def cluster_panel(request):
    """The cluster line of the platform page (#1165), refreshed by the region; empty on one node."""
    return _panel(
        request,
        "skeleton/web/platform/updates/cluster-panel.html",
        _context(PLATFORM, "overview", cluster=_cluster_panel()),
        title=gettext("Nós do cluster"),
        back="platform:updates",
    )


def app_rows(inventory, cards):
    """One row per app the agent manages (#822), with its update card when it has one."""
    rows = []
    suites = inventory.get("suites") if isinstance(inventory, dict) else None
    suites = suites if isinstance(suites, dict) else {}
    for entry in inventory.get("apps") or () if isinstance(inventory, dict) else ():
        manifest = entry.get("manifest") if isinstance(entry, dict) else None
        if not isinstance(manifest, dict) or not _text(manifest.get("app_id"), 100):
            continue
        app_id = manifest["app_id"]
        # A member moves only with its suite (#1140): no update or removal of its own here.
        owner = _text(entry.get("suite_id"), 128) or _text(manifest.get("suite"), 128)
        record = suites.get(owner) if owner else None
        card = None if owner else cards.get(app_id)
        digest = entry.get("digest")
        rows.append(
            {
                "app_id": app_id,
                "name": _text(manifest.get("name"), 200) or app_id,
                "version": _text(manifest.get("version"), 64) or "—",
                "state": _text(entry.get("state"), 32) or "—",
                "digest": digest if isinstance(digest, str) and DIGEST.fullmatch(digest) else None,
                # A project-local app is code of the project, not a package the agent can take out.
                "managed": entry.get("origin") != "project-local",
                "update": card if card and (card["latest"] or card["blocked"]) else None,
                "digest_override": digest_override(entry.get("digest_override")),
                "suite": (_text(record.get("name"), 200) if isinstance(record, dict) else None) or owner,
            }
        )
    return sorted(rows, key=lambda row: row["name"].lower())


def digest_override(value):
    """What the page shows of an accepted divergent digest (#1139): both digests, who and when."""
    if not isinstance(value, dict):
        return None
    expected, accepted = value.get("expected"), value.get("accepted")
    if not (isinstance(expected, str) and DIGEST.fullmatch(expected)):
        return None
    if not (isinstance(accepted, str) and DIGEST.fullmatch(accepted)):
        return None
    return {"expected": expected, "accepted": accepted, "at": _text(value.get("at"), 64)}


def install_candidates(status, inventory):
    """Apps the sources publish and this instance does not have (#822): the newest of each one."""
    known = {
        entry["manifest"]["app_id"]
        for entry in (inventory.get("apps") or () if isinstance(inventory, dict) else ())
        if isinstance(entry, dict) and isinstance(entry.get("manifest"), dict) and entry["manifest"].get("app_id")
    }
    best = {}
    for row in status.get("releases") or () if isinstance(status, dict) else ():
        if not isinstance(row, dict) or row.get("state") != "available":
            continue
        component, version, source = (_text(row.get(name), 128) for name in ("component_id", "version", "source_id"))
        if not (component and version and source) or component == CORE_COMPONENT or component in known:
            continue
        try:
            parsed = Version(version)
        except InvalidVersion:
            continue
        if component not in best or parsed > best[component][0]:
            entry = {"component_id": component, "version": version, "source_id": source}
            best[component] = (parsed, {**entry, "notes": _text(row.get("notes"), 500) or ""})
    return [best[component][1] for component in sorted(best)]


SUITE_STATES = ("installed", "update", "partial", "available", "incompatible")
MAX_SUITES_SHOWN = 64


def suite_cards(status, names=None):
    """The suites the agent evaluated (#1093), in a closed shape; anything else is dropped."""
    cards = []
    for raw in (status.get("suites") if isinstance(status, dict) else None) or ():
        if not isinstance(raw, dict) or raw.get("state") not in SUITE_STATES:
            continue
        suite_id, version = _text(raw.get("suite_id"), 128), _text(raw.get("version"), 64)
        source_id = _text(raw.get("source_id"), 128)
        if not (suite_id and version and source_id):
            continue
        members = set_changes(raw.get("members"), names)
        if raw["state"] != "incompatible" and not members:
            continue
        optional = [
            {
                "component_id": item["component_id"],
                "name": names.get(item["component_id"]) or item["component_id"],
                "version": _text(item.get("version"), 64),
                "installed": item.get("installed") is True,
            }
            for item in (raw.get("optional") if isinstance(raw.get("optional"), list) else [])[:MAX_SET_CHANGES]
            if isinstance(item, dict) and _text(item.get("component_id"), 128)
        ]
        dropped = [
            {"component_id": value, "name": names.get(value) or value}
            for value in (raw.get("dropped") if isinstance(raw.get("dropped"), list) else [])[:MAX_SET_CHANGES]
            if _text(value, 128)
        ]
        cards.append(
            {
                "suite_id": suite_id,
                "version": version,
                "source_id": source_id,
                "name": _text(raw.get("name"), 200) or suite_id,
                "description": _text(raw.get("description"), 2000) or "",
                "state": raw["state"],
                "members": members,
                "extra": set_changes(raw.get("extra"), names),
                "problems": [problem["text"] for problem in describe_problems(sanitize_details(raw.get("problems")))],
                # The suite installed as one unit (#1140): its version, optional members and those it drops.
                "signed": raw.get("signed") is not False,
                "installed": _text(raw.get("installed"), 64),
                "optional": optional,
                "dropped": dropped,
                "blocked_version": _text(raw.get("blocked_version"), 64),
            }
        )
        if len(cards) >= MAX_SUITES_SHOWN:
            break
    return cards


def update_all_card(status, names=None):
    """ "Atualizar todas as apps" (#1092): the agent's consistent set, or why there is none."""
    raw = status.get("apps_update_all") if isinstance(status, dict) else None
    if not isinstance(raw, dict):
        return None
    apps = set_changes(raw.get("apps"), names)
    problems = [problem["text"] for problem in describe_problems(sanitize_details(raw.get("problems")))]
    if not apps and not problems:
        return None
    return {"apps": apps, "problems": problems}


@platform_page(capability="updates.operate", writes=True)
@require_safe
def apps_overview(request):
    """Atualizações de aplicativos (#822): only what the database knows (#1165); the agent's panel loads after."""
    return render(
        request,
        "skeleton/web/platform/updates/apps-area.html",
        _context(APPS, "overview", pending=open_previews(APPS), active=active_operations()),
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def apps_panel(request):
    """Update, install, reinstall or take out the code of an app (#822): the agent's part of the page (#1165)."""
    inventory, status, agent_error = _agent_reads()
    cards = {
        card["component_id"]: card
        for card in update_paths(status, _component_names(inventory))
        if card["component_id"] != CORE_COMPONENT
    }
    rows = app_rows(inventory, cards)
    names = _component_names(inventory)
    suites = suite_cards(status, names)
    members = {
        member["component_id"] for suite in suites for member in (*suite["members"], *suite["optional"])
    }  # Installed with their suite, never alone (#1140).
    return _panel(
        request,
        "skeleton/web/platform/updates/apps-panel.html",
        _context(
            APPS,
            "overview",
            agent_error=agent_error,
            loaded=bool(inventory),
            check=_check_summary(status),
            updates=[row for row in rows if row["update"]],
            apps=rows,
            candidates=[
                candidate
                for candidate in install_candidates(status, inventory)
                if candidate["component_id"] not in members
            ],
            update_all=update_all_card(status, names),
            suites=suites,
        ),
        title=gettext("Aplicativos"),
        back="platform:updates-apps",
    )


def _describe_cluster_restart(request):
    return Confirmation(
        title=gettext("Reiniciar os nós em rolagem"),
        message=gettext(
            "Os nós reiniciam um de cada vez com o mesmo release. A instância continua no ar, mas cada nó deixa "
            "de atender por alguns segundos e as requisições dele em andamento se perdem."
        ),
        submit_label=gettext("Reiniciar os nós"),
        cancel_url=reverse("platform:updates"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_cluster_restart)
@require_http_methods(["POST"])
@recent_authentication_required
def cluster_restart(request):
    """Restart the nodes one at a time with the same release (#682), through this node's agent."""
    try:
        agent_client().cluster_restart()
        messages.success(request, gettext("Reinício em rolagem iniciado: os nós reiniciam um de cada vez."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


CORE_COMPONENT = "django-skeleton"
# The core version the operator chose (#653): only a preference of this session, never trust; the
# agent revalidates every step, and the target is checked against the fresh paths on every use.
TARGET_SESSION_KEY = "skeleton_updates_core_target"
TARGET_UNREACHABLE = gettext_lazy(
    "A versão {target} escolhida deixou de ser alcançável a partir da instalada (índice vencido, "
    "versão retirada ou linha intermediária faltando). Verifique as fontes e escolha outra."
)


SET_ACTIONS = ("keep", "update", "install")
MAX_SET_CHANGES = 64


def set_changes(value, names=None):
    """The app changes the agent proposes with a core step or a set (#1090); other shapes are dropped."""
    names = names or {}
    changes = []
    for item in (value if isinstance(value, list) else [])[:MAX_SET_CHANGES]:
        if not isinstance(item, dict) or item.get("action") not in SET_ACTIONS:
            continue
        component, version = _text(item.get("component_id"), 128), _text(item.get("version"), 64)
        if not component or not version:
            continue
        changes.append(
            {
                "component_id": component,
                "name": names.get(component) or component,
                "version": version,
                "installed": _text(item.get("installed"), 64),
                "action": item["action"],
                "kind": "suite" if item.get("kind") == "suite" else "app",  # A suite moves as one unit (#1140).
            }
        )
    return changes


def _skipped_versions(value):
    """Bounded list of valid version strings skipped by a core step or plan (#1127)."""
    if not isinstance(value, list):
        return []
    versions = []
    for item in value[:32]:
        text = _text(item, 64)
        if not text:
            continue
        try:
            Version(text)
        except InvalidVersion:
            continue
        versions.append(text)
    return versions


def _steps(value, names=None):
    steps = []
    for step in value if isinstance(value, list) else []:
        if not isinstance(step, dict) or not _text(step.get("version")) or not _text(step.get("source_id")):
            continue
        apps = set_changes(step.get("apps"), names)
        every = set_changes(step.get("apps_all"), names) if isinstance(step.get("apps_all"), list) else None
        required = {change["component_id"] for change in apps}
        steps.append(
            {
                "version": step["version"],
                "source_id": step["source_id"],
                "apps": apps,
                # None: the newest set does not resolve, only the required one may be prepared.
                "apps_all": every,
                "optional": [change for change in every or () if change["component_id"] not in required],
                "skipped_versions": _skipped_versions(step.get("skipped_versions")),
            }
        )
    return steps


def _blocking(path, names):
    """Version and problems of an ``apps_incompatible`` core path (#1090), for the operator."""
    blocking = path.get("blocking")
    if path.get("blocked") != "apps_incompatible" or not isinstance(blocking, dict):
        return None
    problems = []
    for problem in describe_problems(sanitize_details(blocking.get("problems"))):
        problems.append(problem["text"])
    return {"version": _text(blocking.get("version"), 64) or "—", "problems": problems}


def update_paths(status, names=None):
    """Cards of the agent's update paths (#500); unexpected shapes are dropped, never a 500."""
    names = names or {}
    cards = []
    for path in status.get("paths") or () if isinstance(status, dict) else ():
        if not isinstance(path, dict) or not _text(path.get("component_id")):
            continue
        steps = _steps(path.get("steps"), names)
        targets = []
        if path["component_id"] == CORE_COMPONENT:
            for target in path.get("targets") if isinstance(path.get("targets"), list) else ():
                target_steps = _steps(target.get("steps"), names) if isinstance(target, dict) else []
                if target_steps and _text(target.get("version")) == target_steps[-1]["version"]:
                    targets.append({"version": target["version"], "steps": target_steps})
        latest = _text(path.get("latest"))
        blocked = BLOCKED_TEXT.get(path.get("blocked"))
        blocking = _blocking(path, names)
        component = path["component_id"]
        default = gettext("Núcleo") if component == CORE_COMPONENT else component
        cards.append(
            {
                "component_id": component,
                "name": names.get(component) or default,
                "installed": _text(path.get("installed")) or "—",
                "latest": latest,
                "steps": steps,
                "blocked": (
                    str(blocked).format(latest=latest or "—", version=blocking["version"] if blocking else "—")
                    if blocked
                    else None
                ),
                "blocking": blocking,
                "targets": targets,
                "target": None,
            }
        )
    return cards


def _version_at_least(installed, target):
    try:
        return Version(installed) >= Version(target)
    except (InvalidVersion, TypeError):
        return False


def toward_target(cards, target):
    """The core card steered to the chosen ``target`` (#653); returns ``(cards, reached)``.

    Reachable: the steps to it. Reached (installed at or above it): no core step. Otherwise no
    step and the refusal, so a stale choice never falls back to another version silently.
    """
    if not target:
        return cards, False
    reached = False
    for card in cards:
        if card["component_id"] != CORE_COMPONENT:
            continue
        chosen = next((item for item in card["targets"] if item["version"] == target), None)
        card["target"] = target
        if _version_at_least(card["installed"], target):
            card["steps"], card["blocked"], card["blocking"], reached = [], None, None, True
        elif chosen is not None:
            card["steps"], card["blocked"], card["blocking"] = chosen["steps"], None, None
        else:
            card["steps"], card["blocked"], card["blocking"] = [], str(TARGET_UNREACHABLE).format(target=target), None
    return cards, reached


def _source_rows(status):
    rows = []
    for source in status.get("sources") or () if isinstance(status, dict) else ():
        if isinstance(source, dict) and _text(source.get("id")):
            code = source.get("error_code")
            rows.append(
                {
                    "id": source["id"],
                    "state": _text(source.get("state")) or "—",
                    "error_code": _text(code),
                    "error": ERROR_TEXT.get(code) if code else None,
                }
            )
    return rows


def _inventory():
    """The agent inventory, or ``{}``, for what is only a nicety on a page."""
    try:
        inventory = agent_client().inventory()
    except (ValueError, RuntimeError, OSError):
        return {}
    return inventory if isinstance(inventory, dict) else {}


def _component_names(inventory):
    """Readable names of installed apps, from the agent inventory; only a nicety."""
    return {
        entry["manifest"]["app_id"]: entry["manifest"].get("name") or entry["manifest"]["app_id"]
        for entry in inventory.get("apps") or ()
        if isinstance(entry, dict) and isinstance(entry.get("manifest"), dict) and entry["manifest"].get("app_id")
    }


# The first core whose wheel carries the deployment document (#1143); deployment_agent.planning.DOCUMENT_CORE.
DOCUMENT_CORE = "0.21.0"


def mark_agent_first(cards, agent):
    """Mark the core card whose next step needs a newer agent line (#773), as ``_agent_behind`` decides.

    An agent that reports its deployment protocol (#1145) is asked to update only by the protocol
    of a fetched release: a documented step is never marked by its line, unless the installed
    agent is a transition agent (#1209), which each core release of major 0 replaces.
    """
    from skeleton.versioning import release_line

    installed = _text(agent.get("version"), 64) if isinstance(agent, dict) else None
    by_protocol = isinstance(agent, dict) and _text(agent.get("protocol"), 16) is not None
    for card in cards:
        if card["component_id"] != CORE_COMPONENT or not card["steps"] or installed is None:
            continue
        step = card["steps"][0]["version"]
        try:
            if by_protocol and Version(step) >= Version(DOCUMENT_CORE) and not _transition(installed):
                continue
            behind = release_line(step) > release_line(installed)
        except (InvalidVersion, TypeError, ValueError):
            behind = False
        if behind:
            card["agent_first"] = {"from": installed, "to": step, "self_update": bool(agent.get("self_update"))}
    return cards


AGENT_COMPONENT = "skeleton-deployment-agent"


def agent_rows(status):
    """The agent packages of the verified agent indexes (#1153), newest first, in a closed shape."""
    rows = []
    for row in (status.get("agents") if isinstance(status, dict) else None) or ():
        if not isinstance(row, dict):
            continue
        version, source_id = _text(row.get("version"), 64), _text(row.get("source_id"), 128)
        protocol = _text(row.get("protocol"), 16)
        try:
            parsed = Version(version or "")
        except InvalidVersion:
            continue
        if source_id and protocol:
            rows.append(
                {
                    "version": version,
                    "source_id": source_id,
                    "protocol": protocol,
                    "patch": row.get("patch") is True,
                    "security": row.get("security") is True,
                    "parsed": parsed,
                }
            )
    return sorted(rows, key=lambda row: row["parsed"], reverse=True)


def agent_package_for(required):
    """The newest agent package of the verified indexes that runs protocol ``required``, or None.

    A new major of the agent is offered only so: when a core release needs its protocol (#1153).
    """
    from skeleton.system.packaging.deployment import DeploymentDocumentError, protocol_supported

    try:
        status = agent_client().update_status()
    except (ValueError, RuntimeError, OSError):
        return None
    for row in agent_rows(status):
        try:
            if protocol_supported(required, row["protocol"]):
                return row
        except DeploymentDocumentError:
            continue
    return None


def agent_upgrade(status, agent):
    """The agent update the catalogue offers above the running agent (#1127, #1153).

    An agent with its own packages (it reports its protocol) is offered the newest patch of its
    major from the agent index; a newer major waits for a core release that needs it. An older
    agent, or a transition agent the agent index has no patch for (#1209), is offered, as before,
    the newest core release (whose package carries an agent).
    """
    current = _text(agent.get("version"), 64) if isinstance(agent, dict) else None
    if current is None or not isinstance(status, dict):
        return None
    if isinstance(status.get("agents"), list) and _text(agent.get("protocol"), 16):
        for row in agent_rows(status):
            if row["patch"]:
                return {
                    "version": row["version"],
                    "source_id": row["source_id"],
                    "self_update": bool(agent.get("self_update")),
                    "patch": True,
                    "security": row["security"],
                    "package": True,
                }
        if not _transition(current):
            return None
    try:
        installed = Version(current)
    except InvalidVersion:
        return None
    best = None
    for row in status.get("releases") or ():
        if not isinstance(row, dict) or row.get("component_id") != CORE_COMPONENT or row.get("state") != "available":
            continue
        version, source_id = _text(row.get("version"), 64), _text(row.get("source_id"), 128)
        if not (version and source_id):
            continue
        try:
            parsed = Version(version)
        except InvalidVersion:
            continue
        if parsed > installed and (best is None or parsed > best[0]):
            best = (
                parsed,
                {
                    "version": version,
                    "source_id": source_id,
                    "self_update": bool(agent.get("self_update")),
                    # A newer agent of the same major is an optional patch (#1145), recommended when
                    # its release says it fixes a security problem.
                    "patch": parsed.major == installed.major,
                    "security": row.get("security") is True,
                },
            )
    return best[1] if best is not None else None


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
def available(request):
    """POST consults the sources again (#500) and goes back to the area that asked (#822).

    The old "Novas versões" page is now the overview of each area: GET goes there, with the
    chosen core version when the link carries one.
    """
    if request.method == "POST":
        area = _area(request.POST.get("area"))
        try:
            start_update_check()
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
            invalidate_update_notice()
        return redirect(AREAS[area]["url_name"])
    target = _text(request.GET.get("target"), 64)
    url = reverse("platform:updates")
    return redirect(f"{url}?{urlencode({'target': target})}" if target else url)


def start_update_check():
    """Start the consultation of the sources in the agent (#1163); the area page follows it.

    An agent from before #1163 refuses the background field: it consults while the request waits,
    as it always did.
    """
    try:
        agent_client().start_update_check()
    except AgentError as exc:
        if exc.code != "unknown_fields":
            raise
        agent_client().check_updates()
        invalidate_update_notice()


@platform_page(capability="updates.operate", writes=True)
@require_safe
def check_state(request, area):
    """Where the consultation of the sources stands (#1163), for the box of the area page; only reads."""
    if area not in AREAS:
        raise Http404
    page = reverse(AREAS[area]["url_name"])
    try:
        status = agent_client().update_status()
    except (ValueError, RuntimeError, OSError) as exc:
        return operation_status_response("failed", error_text(exc)[0], page)
    check = status.get("check") if isinstance(status.get("check"), dict) else {}
    if check.get("state") == "running":
        return operation_status_response("running", gettext("Consultando as fontes de releases…"))
    remember_update_notice(status)  # The menu notice follows the new consultation at once.
    code = check.get("error_code")
    if isinstance(code, str) and code:
        text = error_text(AgentError(code))[0]
        messages.error(request, text)
        return operation_status_response("failed", text, page)
    return operation_status_response("done", gettext("Consulta às fontes concluída."), page)


@csrf_exempt
@platform_page(capability="updates.operate", writes=True)
def upload(request):
    # Install the bounded streaming handler before CSRF parses multipart data. It replaces the
    # global BoundedUploadHandler here only: a package may be larger than an attachment (#242).
    from skeleton.common.uploads import BoundedUploadHandler

    request.upload_handlers = [
        BoundedPackageUpload(request),
        *(handler for handler in request.upload_handlers if not isinstance(handler, BoundedUploadHandler)),
    ]
    return _upload(request)


def upload_action(artifact):
    """The digest to plan and the action an uploaded package asks for (#823), as a fetched step does.

    A release or core package updates the core; an app package updates the installed app or
    installs a new one. The operator still sees the impact before approving.
    """
    digest, action = plan_artifact(artifact)
    if action is not None:
        return digest, action
    manifest = artifact.get("manifest") if isinstance(artifact.get("manifest"), dict) else {}
    if artifact.get("kind") == "core" or manifest.get("app_id") == CORE_COMPONENT:
        return digest, "core_update"
    if not manifest.get("app_id"):
        return digest, "install"
    try:
        installed = _installed_components()
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        installed = set()
    return digest, "update" if manifest.get("app_id") in installed else "install"


def _agent_package_page(request, artifact):
    """An uploaded agent package (#1153): what it is and the button that installs it."""
    manifest = artifact.get("manifest") if isinstance(artifact.get("manifest"), dict) else {}
    offer = artifact.get("agent") if isinstance(artifact.get("agent"), dict) else {}
    try:
        agent = agent_client().inventory().get("agent") or {}
    except (ValueError, RuntimeError, OSError):
        agent = {}
    package = {
        "digest": artifact.get("digest") if DIGEST.fullmatch(str(artifact.get("digest"))) else None,
        "version": _text(manifest.get("version"), 64),
        "protocol": _text(manifest.get("protocol"), 16),
        "security": manifest.get("security") is True,
        "newer": offer.get("update_required") is True,
    }
    return render(
        request,
        "skeleton/web/platform/updates/agent-package.html",
        _context(PLATFORM, "upload", package=package, agent=agent, manual=manual_update(agent, package["digest"])),
    )


def _upload_page(request, form, *, status=200):
    area = _area(request.POST.get("area") or request.GET.get("area"))
    return render(
        request,
        "skeleton/web/platform/updates/upload.html",
        _context(area, "upload", upload_form=form),
        status=status,
    )


@csrf_protect
@recent_authentication_required(allow_get=True)
def _upload(request):
    require_release_operator(request.user)
    if request.method != "POST":
        return _upload_page(request, UploadForm())
    handler = request.upload_handlers[0]
    form = UploadForm(request.POST, request.FILES)
    if handler.exceeded:
        return HttpResponse(gettext("Pacote excede o limite de upload."), status=413)
    if form.is_valid():
        try:
            uploaded = form.cleaned_data["package"]
            with tempfile.TemporaryDirectory(prefix="skeleton-upload-") as directory:
                source = Path(directory) / "upload.skapp"
                with source.open("xb") as stream:
                    for chunk in uploaded.chunks():
                        stream.write(chunk)
                source.chmod(0o600)
                artifact = agent_client().upload(source)
            if artifact.get("kind") == "agent":
                return _agent_package_page(request, artifact)
            digest, action = upload_action(artifact)
            return _plan_page(
                request,
                PlanForm(initial={"artifacts": digest, "action": action}),
                artifact=artifact,
                agent_offer=_agent_offer(artifact),
            )
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
    return _upload_page(request, form, status=400)


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def plan(request):
    """The manual plan on GET; POST asks the agent for the preview of a plan (#298).

    ``?manual=1`` opens the manual form prefilled with the plan the summary showed (#1155):
    only the operation and the identifiers, which the POST validates again.
    """
    if request.method != "POST":
        if request.GET.get("manual") == "1":
            initial = {name: request.GET.get(name, "")[:4096] for name in ("action", "artifacts", "app_ids")}
            return _plan_page(request, PlanForm(initial={k: v for k, v in initial.items() if v}), manual=True)
        return _plan_page(request, PlanForm())
    form = PlanForm(request.POST)
    if form.is_valid():
        try:
            plan_id = request_preview(user=request.user, **form.cleaned_data)
            return redirect("platform:updates-preview", plan_id=plan_id)
        except (ValueError, RuntimeError, OSError) as exc:
            return _preview_failure(request, form, exc)
    return _plan_page(request, form, status=400)


def _preview_failure(request, form, exc):
    _error(request, exc)
    cleaned = getattr(form, "cleaned_data", {}) or {}
    return _plan_page(
        request,
        form,
        status=409 if getattr(exc, "details", ()) else 400,
        problems=selectable_problems(describe_problems(getattr(exc, "details", ()))),
        plan_action=cleaned.get("action", ""),
        plan_artifacts=" ".join(cleaned.get("artifacts", ())),
    )


def plan_changes(plan, inventory):
    """What a plan changes against what is installed (#823): ``[{name, before, after, kind}]``.

    ``plan["components"]`` is the whole target inventory; only the differences are listed. An
    app whose code leaves (data preserved) counts as removed. ``None`` without an inventory.
    """
    if not isinstance(plan, dict) or not isinstance(inventory, dict):
        return None
    try:
        before = {CORE_COMPONENT: inventory["core"]["version"]}
        before.update(
            {
                entry["manifest"]["app_id"]: entry["manifest"]["version"]
                for entry in inventory.get("apps") or ()
                if entry.get("state") != "schema_retained"
            }
        )
    except (KeyError, TypeError, AttributeError):
        return None
    after = {}
    for component in plan.get("components") or ():
        if not isinstance(component, dict) or not _text(component.get("component_id"), 128):
            continue
        if component.get("state", "installed") != "schema_retained":
            after[component["component_id"]] = _text(component.get("version"), 64) or "—"
    names = _component_names(inventory)
    changes = []
    for component in sorted(set(before) | set(after), key=lambda item: (item != CORE_COMPONENT, item)):
        old, new = before.get(component), after.get(component)
        if old == new:
            continue
        changes.append(
            {
                "name": gettext("Núcleo") if component == CORE_COMPONENT else names.get(component, component),
                "before": old,
                "after": new,
                "kind": "install" if old is None else "remove" if new is None else "update",
            }
        )
    return changes


SUITE_OPERATIONS = ("install", "update", "uninstall")


def plan_suites(plan, names=None):
    """What the plan does with each suite (#1140), in a closed shape; anything else is dropped."""
    names = names or {}
    result = []
    for raw in (plan.get("suites") if isinstance(plan, dict) else None) or ():
        if not isinstance(raw, dict) or raw.get("operation") not in SUITE_OPERATIONS:
            continue
        suite_id = _text(raw.get("suite_id"), 128)
        if not suite_id:
            continue
        members = raw.get("members") if isinstance(raw.get("members"), dict) else {}

        def listed(value):
            items = value if isinstance(value, list) else []
            return [names.get(item, item) for item in items[:64] if _text(item, 128)]

        result.append(
            {
                "suite_id": suite_id,
                "name": _text(raw.get("name"), 200) or suite_id,
                "operation": raw["operation"],
                "installed": _text(raw.get("installed"), 64),
                "version": _text(raw.get("version"), 64),
                "members": listed(members.get("required")),
                "optional": listed(members.get("optional")),
                "kept": listed(raw.get("keep")),
            }
        )
        if len(result) >= MAX_SUITES_SHOWN:
            break
    return result


def plan_summary(plan, inventory):
    """The plain-language summary that opens the preview and the approval (#823)."""
    migrations = [item for item in (plan.get("migrations") or ()) if isinstance(item, dict)]
    irreversible = any(
        isinstance(step, dict) and (step.get("reversible") is False or step.get("data") == "lost")
        for item in migrations
        for step in item.get("operations") or ()
    )
    recovery = plan.get("recovery")
    return {
        "changes": plan_changes(plan, inventory),
        "rolling": plan.get("rollout_mode") == "rolling",
        "rollout_reason": plan.get("rollout_reason"),
        "backup": plan.get("backup_required", True) is not False,
        "migrations": len(migrations),
        "irreversible": irreversible,
        "migration_mode": plan.get("migration_mode"),
        "migration_mode_reason": plan.get("migration_mode_reason"),
        "recovery": RECOVERY_TEXT.get(recovery, recovery) if isinstance(recovery, str) else None,
        "dropped": [name for name in plan.get("dropped_dependencies") or () if isinstance(name, str)],
        "skipped_versions": _skipped_versions(plan.get("skipped_versions")),
        "suites": plan_suites(plan, _component_names(inventory) if isinstance(inventory, dict) else None),
        "counts": {
            "files": len(plan.get("files") or ()),
            "resources": len(plan.get("resources") or ()),
            "presentation": len(plan.get("presentation_changes") or ()),
        },
    }


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def preview(request, plan_id):
    """Follow a plan the agent prepares (#298). GET only reads; Continue (POST) records the operation."""
    if request.method == "POST":
        try:
            row = record_preview(user=request.user, plan_id=plan_id)
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
            return redirect("platform:updates-preview", plan_id=plan_id)
        if getattr(row, "replaced", 0):
            messages.info(request, gettext("O plano anterior para os mesmos componentes foi substituído por este."))
        return redirect("platform:updates-operation", operation_id=row.pk)
    try:
        status = preview_status(user=request.user, plan_id=plan_id)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates")
    source = status.get("request") or {}
    conflict = digest_conflict(status.get("details")) if status["state"] == "failed" else None
    selection = _set_selection(source.get("set"))
    if conflict is not None and selection is not None:
        return _digest_page(
            request, conflict, retry="set", selection=selection, accepted=source.get("accept_digests") or ()
        )
    if status["state"] == "failed":
        form = PlanForm(
            {
                "action": source.get("action", ""),
                "artifacts": " ".join(source.get("artifacts") or ()),
                "app_ids": " ".join(source.get("app_ids") or ()),
            }
        )
        form.is_valid()
        return _preview_failure(request, form, _PreparationFailed(status, log_id=str(plan_id)))
    plan_data = status.get("plan") or {}
    return render(
        request,
        "skeleton/web/platform/updates/preview.html",
        _context(
            area_of(plan_data.get("action") or source.get("action")),
            flow="review",
            plan_id=str(plan_id),
            plan_state=status["state"],
            preparing_message=preview_message(plan_progress(status)),
            plan=plan_data,
            summary=plan_summary(plan_data, _inventory()) if status["state"] == "ready" else None,
            theme_warnings=uninstall_theme_warnings(source),
        ),
    )


def preview_message(progress):
    """What the preview box says while the agent prepares a plan (#1163)."""
    if progress and progress["fetched"] < progress["total"]:
        return " ".join(
            (
                gettext("Baixando os pacotes (%(fetched)s de %(total)s)…") % progress,
                gettext("Depois, o agente copia o projeto, instala os pacotes e roda os checks."),
            )
        )
    return " ".join(
        (gettext("Preparando a prévia…"), gettext("O agente copia o projeto, instala os pacotes e roda os checks."))
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
@recent_authentication_required(allow_get=True)
def preview_state(request, plan_id):
    """Where the preparation of a plan stands (#1163), for the box of the preview page; only reads."""
    page = reverse("platform:updates-preview", kwargs={"plan_id": plan_id})
    try:
        status = preview_status(user=request.user, plan_id=plan_id)
    except (ValueError, RuntimeError, OSError) as exc:
        return operation_status_response("failed", error_text(exc)[0], page)
    if status["state"] == "failed":
        # The page shows why, with the details and the way out: the box only opens it.
        return operation_status_response("failed", gettext("Não foi possível preparar a prévia."), page)
    if status["state"] == "ready":
        return operation_status_response("done", gettext("Prévia pronta."), page)
    return operation_status_response("running", preview_message(plan_progress(status)))


def plan_progress(status):
    """``{fetched, total}`` of a plan whose packages the agent downloads (#1092), or ``None``."""
    progress = status.get("progress") if isinstance(status, dict) else None
    if not isinstance(progress, dict):
        return None
    fetched, total = progress.get("fetched"), progress.get("total")
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in (fetched, total)):
        return None
    if not 0 <= fetched <= total or total == 0:
        return None
    return {"fetched": fetched, "total": total}


def uninstall_theme_warnings(request_data):
    """The instance themes that leave with an uninstall plan (#644), from the code still loaded here.

    Only informative: nothing is added to what the operator approves, and the plan digest is the
    agent's. ``[{"app", "names", "active"}]``; ``active`` is the name of the active theme, if any.
    """
    if request_data.get("action") != "uninstall":
        return []
    from skeleton.appearance.app_themes import themes_of_app
    from skeleton.system.app_registry import all_apps

    leaving = set(request_data.get("app_ids") or ())
    warnings = []
    for manifest in all_apps():
        if (manifest.app_id or manifest.app_label) not in leaving or not manifest.instance_themes:
            continue
        themes = [theme for theme in themes_of_app(manifest) if theme["valid"]]
        if themes:
            active = next((theme["name"] for theme in themes if theme["active"]), "")
            warnings.append({"app": manifest.label, "names": ", ".join(t["name"] for t in themes), "active": active})
    return warnings


class _PreparationFailed(AgentError):
    """A failed preparation shown exactly like a synchronous preview failure; its log is the plan's (#1232)."""

    def __init__(self, status, log_id=None):
        code = status.get("error")
        if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
            code = "agent_request_failed"
        super().__init__(code, 409, sanitize_details(status.get("details")))
        self.log_id = log_id


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def add_dependency(request):
    """Fetch the catalogue suggestions the operator checked and preview the plan again with them.

    The plan page posts every checked suggestion at once (#1155); a single suggestion in the
    ``component_id``/``version``/``source_id`` fields (pages rendered before #1155) still works.
    The agent fetches and verifies each package; one preview follows the whole batch. When a
    fetch fails, the digests already fetched stay in the returned plan, and nothing is applied.
    """
    if "suggestion" in request.POST:
        values = request.POST.getlist("suggestion")
    else:
        identifiers = [request.POST.get(name, "") for name in ("component_id", "version", "source_id")]
        values = ["|".join([*identifiers, "1" if request.POST.get("upgrade") == "1" else "0"])]
    try:
        chosen = parse_suggestions(values)
    except SuggestionsRefused as exc:
        return HttpResponse(str(exc), status=400)
    form = PlanForm({"action": request.POST.get("action", ""), "artifacts": request.POST.get("artifacts", "")})
    if not form.is_valid() or form.cleaned_data["action"] in {"uninstall", "reinstall"}:
        return HttpResponse(gettext("Plano de origem inválido."), status=400)
    action = form.cleaned_data["action"]
    if action != "core_update" and any(item["upgrade"] for item in chosen):  # A core update stays one (#1091).
        action = "update"
    artifacts = list(form.cleaned_data["artifacts"])
    client = agent_client()
    for item in chosen:
        try:
            artifact = client.fetch_release(
                component_id=item["component_id"], version=item["version"], source_id=item["source_id"]
            )
        except (ValueError, RuntimeError, OSError) as exc:
            conflict = digest_conflict(getattr(exc, "details", ()))
            if conflict is not None:  # The administrator may accept it (#1139); the plan so far goes along.
                return _digest_page(request, conflict, retry="fetch", action=action, artifacts=artifacts)
            messages.error(
                request,
                gettext("Não foi possível buscar %(component)s %(version)s; os pacotes já buscados ficaram no plano.")
                % {"component": item["component_id"], "version": item["version"]},
            )
            form = PlanForm({"action": action, "artifacts": " ".join(artifacts)})
            form.is_valid()
            return _preview_failure(request, form, exc)
        artifacts = list(dict.fromkeys([*artifacts, plan_artifact(artifact)[0]]))
    form = PlanForm({"action": action, "artifacts": " ".join(artifacts)})
    form.is_valid()
    try:
        plan_id = request_preview(user=request.user, action=action, artifacts=artifacts)
        return redirect("platform:updates-preview", plan_id=plan_id)
    except (ValueError, RuntimeError, OSError) as exc:
        return _preview_failure(request, form, exc)


def _set_selection(value):
    """The kind and identifiers of a catalogue set as the agent echoes it (#1091), or ``None``."""
    if not isinstance(value, dict) or value.get("kind") not in SetPlanForm.FIELDS:
        return None
    names = SetPlanForm.FIELDS[value["kind"]]
    if not all(_text(value.get(name), 128) for name in names):
        return None
    selection = {"kind": value["kind"], **{name: value[name] for name in names}}
    for name in SetPlanForm.LISTS.get(value["kind"], ()):  # The suite choices (#1140).
        items = value.get(name)
        if isinstance(items, list) and len(items) <= 64 and all(_text(item, 128) for item in items):
            selection[name] = list(items)
    return selection


def _accepted_values(accepted):
    """``component|version|digest`` of the digests accepted before, for the next round (#1139)."""
    values = []
    for value in accepted or ():
        if (
            isinstance(value, dict)
            and _text(value.get("component_id"), 128)
            and _text(value.get("version"), 64)
            and DIGEST.fullmatch(value.get("digest") or "")
        ):
            values.append("|".join((value["component_id"], value["version"], value["digest"])))
    return " ".join(values)


def _digest_page(
    request, conflict, *, retry, action="", artifacts=(), selection=None, accepted=(), form=None, status=409
):
    """The confirmation of a divergent catalogue digest (#1139): both digests, and what accepting means."""
    if form is None:
        initial = {
            "retry": retry,
            "component_id": conflict["component"],
            "version": conflict["version"],
            "source_id": conflict["source_id"],
            "publisher": conflict.get("publisher", ""),
            "expected_digest": conflict["expected_digest"],
            "found_digest": conflict["found_digest"],
            "action": action,
            "artifacts": " ".join(artifacts),
            "accepted": _accepted_values(accepted),
        }
        for name, value in (selection or {}).items():
            initial[f"set_{name}"] = " ".join(value) if isinstance(value, list) else value
            if name == "optional":
                initial["set_optional_sent"] = True
        form = DigestAcceptForm(initial=initial)
    component = conflict["component"]
    return render(
        request,
        "skeleton/web/platform/updates/digest.html",
        _context(
            PLATFORM if component == CORE_COMPONENT else APPS,
            flow="choose",
            conflict=conflict,
            digest_form=form,
            prefix_length=12,
        ),
        status=status,
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def accept_digest(request):
    """Go on with a package whose digest differs from the signed index, at the administrator's risk (#1139).

    Needs a recent authentication and the first 12 characters of the found digest typed in. The
    agent downloads again, verifies signature, publisher and identity, and installs nothing unless
    the bytes have exactly the accepted digest. Without a valid confirmation nothing is sent.
    """
    form = DigestAcceptForm(request.POST)
    if not form.is_valid():
        hidden = set(form.errors) - {"confirm"}
        if hidden or "found_digest" not in form.cleaned_data:
            return HttpResponse(gettext("Confirmação de digest inválida."), status=400)
        data = form.cleaned_data
        conflict = {
            "component": data["component_id"],
            "version": data["version"],
            "source_id": data["source_id"],
            "publisher": data.get("publisher", ""),
            "expected_digest": data["expected_digest"],
            "found_digest": data["found_digest"],
        }
        return _digest_page(request, conflict, retry=data["retry"], form=form, status=400)
    data = form.cleaned_data
    back = AREAS[PLATFORM if data["component_id"] == CORE_COMPONENT else APPS]["url_name"]
    try:
        if data["retry"] == "set":
            plan_id = request_set_preview(user=request.user, **form.selection(), accept_digests=form.accepted_digests())
            return redirect("platform:updates-preview", plan_id=plan_id)
        artifact = accept_catalogue_digest(
            user=request.user,
            component_id=data["component_id"],
            version=data["version"],
            source_id=data["source_id"],
            found_digest=data["found_digest"],
        )
    except (ValueError, RuntimeError, OSError) as exc:
        conflict = digest_conflict(getattr(exc, "details", ()))
        if conflict is not None:  # The bytes changed again: nothing installed, show the new digest.
            messages.error(request, gettext("O pacote baixado agora tem outro digest; nada foi instalado."))
            return _digest_page(request, conflict, retry=data["retry"])
        _error(request, exc)
        return redirect(back)
    messages.warning(request, gettext("Digest divergente aceito. O pacote foi verificado e segue para o plano."))
    plan = PlanForm({"action": data["action"], "artifacts": data["artifacts"]})
    if data["action"] and plan.is_valid() and data["action"] not in {"uninstall", "reinstall"}:
        # A fetch while assembling a plan (#1155): the plan goes on with every digest so far.
        artifacts = list(dict.fromkeys([*plan.cleaned_data["artifacts"], plan_artifact(artifact)[0]]))
        return _plan_page(request, PlanForm(initial={"action": data["action"], "artifacts": " ".join(artifacts)}))
    identifiers = {name: data[name] for name in ("component_id", "version", "source_id")}
    return _fetched_plan(request, identifiers, artifact)


def _target_refusal(identifiers, target):
    """Why the posted core ``target`` cannot be followed now (#653), or ``None``.

    The form is untrusted: the target must be one the fresh paths offer, and the step must be
    the first one toward it. The agent still revalidates the step (lines, downgrade, signature).
    """
    if len(target) > 64:
        return str(TARGET_UNREACHABLE).format(target="—")
    cards, _reached = toward_target(update_paths(agent_client().update_status()), target)
    core = next((card for card in cards if card["component_id"] == CORE_COMPONENT), None)
    if core is None or not core["steps"]:
        return core["blocked"] if core and core["blocked"] else str(TARGET_UNREACHABLE).format(target=target)
    first = core["steps"][0]
    if (first["version"], first["source_id"]) != (identifiers["version"], identifiers["source_id"]):
        return str(TARGET_UNREACHABLE).format(target=target)
    return None


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def fetch_release(request):
    identifiers = {name: request.POST.get(name, "") for name in ("component_id", "version", "source_id")}
    back = AREAS[PLATFORM if identifiers["component_id"] == CORE_COMPONENT else APPS]["url_name"]
    try:
        if any(not value or len(value) > 128 for value in identifiers.values()):
            return HttpResponse(gettext("Identificação de release inválida."), status=400)
        target = request.POST.get("target", "")
        if identifiers["component_id"] == CORE_COMPONENT and target:
            refusal = _target_refusal(identifiers, target)
            if refusal is not None:
                messages.error(request, refusal)
                return redirect(back)
            request.session[TARGET_SESSION_KEY] = target
        elif identifiers["component_id"] == CORE_COMPONENT:
            request.session.pop(TARGET_SESSION_KEY, None)
        artifact = agent_client().fetch_release(**identifiers)
        return _fetched_plan(request, identifiers, artifact)
    except (ValueError, RuntimeError, OSError) as exc:
        conflict = digest_conflict(getattr(exc, "details", ()))
        if conflict is not None:
            return _digest_page(request, conflict, retry="fetch")
        _error(request, exc)
        return redirect(back)


SET_SCOPES = ("required", "all")


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def set_preview(request):
    """A plan chosen from the catalogue with one click (#1092): the agent computes the set.

    Only the kind and identifiers go to the agent, which downloads every package while it
    prepares the plan. A core step first fetches the core alone, as "Preparar atualização" does,
    so a step that needs a newer agent updates it first and comes back to the same set.
    """
    form = SetPlanForm(request.POST)
    if not form.is_valid():
        return HttpResponse(gettext("Escolha de atualização inválida."), status=400)
    selection = form.selection()
    back = AREAS[PLATFORM if selection["kind"] == "core_step" else APPS]["url_name"]
    if selection["kind"] != "core_step":
        return _set_plan(request, selection, back=back)
    identifiers = {"component_id": CORE_COMPONENT, "version": selection["version"], "source_id": selection["source_id"]}
    target = form.cleaned_data["target"]
    try:
        if target:
            refusal = _target_refusal(identifiers, target)
            if refusal is not None:
                messages.error(request, refusal)
                return redirect(back)
            request.session[TARGET_SESSION_KEY] = target
        else:
            request.session.pop(TARGET_SESSION_KEY, None)
        artifact = agent_client().fetch_release(**identifiers)
    except (ValueError, RuntimeError, OSError) as exc:
        conflict = digest_conflict(getattr(exc, "details", ()))
        if conflict is not None:
            return _digest_page(request, conflict, retry="set", selection=selection)
        _error(request, exc)
        return redirect(back)
    blocking = _agent_behind(artifact)
    if blocking is not None:
        digest, _action = plan_artifact(artifact)
        return _agent_first(
            request, artifact, blocking, identifiers=identifiers, artifacts=digest, scope=selection["scope"]
        )
    return _set_plan(request, selection, back=back)


def _set_plan(request, selection, *, back):
    """Ask the agent for the plan of ``selection``; its preview, or the problems on the area page."""
    try:
        plan_id = request_set_preview(user=request.user, **selection)
    except (ValueError, RuntimeError, OSError) as exc:
        problems = describe_problems(getattr(exc, "details", ()) or ())
        # Each problem says what to do; the general text of the code would only repeat it (#1119).
        if not problems:
            _error(request, exc)
        for problem in problems:
            messages.error(request, problem["text"])
        return redirect(back)
    return redirect("platform:updates-preview", plan_id=plan_id)


def _fetched_plan(request, identifiers, artifact, message=None, *, automatic=True):
    """The plan of a fetched step, or the agent update it needs first (#773)."""
    digest, action = plan_artifact(artifact)
    blocking = _agent_behind(artifact)
    if blocking is not None:
        return _agent_first(request, artifact, blocking, identifiers=identifiers, artifacts=digest, automatic=automatic)
    if action is None and identifiers["component_id"] == CORE_COMPONENT:
        action = "core_update"
    elif action is None:
        action = "update" if identifiers["component_id"] in _installed_components() else "install"
    if message:
        messages.success(request, message)
    return _plan_page(
        request,
        PlanForm(initial={"action": action, "artifacts": digest}),
        artifact=artifact,
        agent_offer=_agent_offer(artifact),
    )


def _managed_source(listing, source_id):
    """The row of a source registered on the page, or None (the agent file's are read-only)."""
    for row in listing.get("sources") or ():
        if isinstance(row, dict) and row.get("origin") == "managed" and row.get("id") == source_id:
            return row
    return None


def _own_token(row):
    token = row.get("token") if isinstance(row, dict) else None
    return isinstance(token, dict) and token.get("own") is True


def _code_text(code):
    return ERROR_TEXT.get(code) if isinstance(code, str) else None


def _source_row(row, names):
    """What the page shows of a source: never a token, only whether it has one and when it changed (#1043)."""
    token = row.get("token") if isinstance(row.get("token"), dict) else None
    check = row.get("last_check") if isinstance(row.get("last_check"), dict) else None
    return {
        **row,
        "problem_text": _code_text(row.get("problem")),
        "token_state": None
        if token is None
        else {
            "uses": token.get("uses") if token.get("uses") in ("source", "default") else None,
            "changed_at": _text(token.get("changed_at"), 64),
            "changed_by": _actor_label(names, token.get("changed_by")),
        },
        "check": None
        if check is None
        else {
            "available": check.get("state") == "available",
            "error": _code_text(check.get("error_code")) or _text(check.get("error_code"), 64),
            "checked_at": _text(check.get("checked_at"), 64),
        },
    }


def _sources_page(request, form=None, *, listing=None, status=200):
    listing = listing or {}
    rows = [row for row in listing.get("sources") or () if isinstance(row, dict)]
    publishers = [value for value in listing.get("publishers", []) if isinstance(value, str)]
    private_available = bool(listing.get("private_available"))
    editing = _managed_source(listing, request.GET.get("edit")) if request.method == "GET" else None
    if form is None and publishers:
        initial = {"channel": "stable"}
        if editing is not None:
            initial.update(
                source_id=editing["id"],
                repository=editing.get("github"),
                publisher=editing.get("publisher"),
                private=bool(editing.get("private")),
            )
        elif not any(row.get("type") == "github" for row in rows):
            initial.update(source_id="skeleton", repository=UPSTREAM_REPOSITORY)
        form = SourceForm(
            initial=initial,
            publishers=publishers,
            private_available=private_available,
            has_token=_own_token(editing),
        )
    names = _emails(row.get("token", {}).get("changed_by") for row in rows if isinstance(row.get("token"), dict))
    return render(
        request,
        "skeleton/web/platform/updates/sources.html",
        _context(
            PLATFORM,
            "sources",
            sources=[_source_row(row, names) for row in rows],
            source_form=form if publishers else None,
            editing=editing,
            publishers=publishers,
            default_token=listing.get("default_token") is True,
            listing_loaded=bool(listing),
            listing_error=ERROR_TEXT.get(listing.get("error")) if isinstance(listing.get("error"), str) else None,
            restorable=listing.get("error") == "invalid_managed_sources",
        ),
        status=status,
    )


def _probe_message(request, source_id):
    """Read the source just saved, with its token, and say how it answered (#1043); never the token."""
    try:
        result = probe_update_source(user=request.user, source_id=source_id)
    except (ValueError, RuntimeError, OSError):
        messages.success(request, gettext("Fonte salva. Ela passa a ser consultada em Verificar agora."))
        return
    if isinstance(result, dict) and result.get("state") == "available":
        messages.success(request, gettext("Fonte salva. O agente leu o repositório com o token desta fonte."))
        return
    code = result.get("error_code") if isinstance(result, dict) else None
    messages.warning(
        request,
        gettext("Fonte salva, mas a leitura do repositório falhou: %(reason)s")
        % {"reason": _code_text(code) or _text(code, 64) or gettext("motivo desconhecido.")},
    )


@platform_page(capability="updates.operate", writes=True)
@sensitive_post_parameters("token")
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def sources(request):
    """The release sources the agent consults; registering one changes only where it looks (#499).

    A private source may get its own read token (#1043): a write-only field, handed to the agent
    once and never shown again; saving it reads the repository at once to say whether it works.
    """
    try:
        listing = update_sources(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _sources_page(request)
    if request.method != "POST":
        return _sources_page(request, listing=listing)
    form = SourceForm(
        request.POST,
        publishers=[value for value in listing.get("publishers", []) if isinstance(value, str)],
        private_available=bool(listing.get("private_available")),
        has_token=_own_token(_managed_source(listing, request.POST.get("source_id"))),
    )
    if not form.is_valid():
        return _sources_page(request, form, listing=listing, status=400)
    private = form.cleaned_data.get("private", False)
    try:
        save_update_source(
            user=request.user,
            source_id=form.cleaned_data["source_id"],
            repository=form.cleaned_data["repository"],
            publisher=form.cleaned_data["publisher"],
            channel=form.cleaned_data["channel"],
            private=private,
            token=form.cleaned_data.get("token") or None,
            remove_token=form.cleaned_data.get("remove_token", False),
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _sources_page(request, form, listing=listing, status=400)
    if private:
        _probe_message(request, form.cleaned_data["source_id"])
    else:
        messages.success(request, gettext("Fonte salva. Ela passa a ser consultada em Verificar agora."))
    return redirect("platform:updates-sources")


def _describe_remove_source(request):
    """Removing a release source is confirmed: the agent stops reading it, and so do the checks (#955)."""
    source_id = request.GET.get("source_id", "")
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", source_id):
        raise Http404
    return Confirmation(
        title=gettext("Remover fonte de releases"),
        subject=source_id,
        message=gettext(
            "O agente deixa de consultar esta fonte, e as versões dela somem de Verificar agora. Para voltar, "
            "cadastre a fonte de novo com o repositório e o publicador."
        ),
        submit_label=gettext("Remover fonte"),
        cancel_url=reverse("platform:updates-sources"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"source_id": source_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_remove_source)
@require_http_methods(["POST"])
@recent_authentication_required
def remove_source(request):
    source_id = request.POST.get("source_id", "")
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", source_id):
        return HttpResponse(gettext("Identificador de fonte inválido."), status=400)
    try:
        remove_update_source(user=request.user, source_id=source_id)
        messages.success(request, gettext("Fonte removida."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-sources")


def _describe_restore(kind):
    """Bringing back the last valid list (#1235) is confirmed: it replaces what the agent can no longer read."""
    sources = kind == "sources"
    page = "platform:updates-sources" if sources else "platform:updates-publishers"

    def describe(request):
        return Confirmation(
            title=gettext("Restaurar a última versão válida"),
            subject=gettext("Fontes de releases") if sources else gettext("Publicadores confiáveis"),
            message=(
                gettext(
                    "O agente volta à última lista de fontes que ele mesmo gravou e conferiu. O arquivo ilegível "
                    "fica guardado em quarentena, sem ser apagado. Se não houver cópia válida, a lista recomeça "
                    "vazia e as fontes cadastradas aqui precisam ser cadastradas de novo."
                )
                if sources
                else gettext(
                    "O agente volta à última lista de publicadores de aplicativos que ele mesmo gravou e conferiu. "
                    "O arquivo ilegível fica guardado em quarentena, sem ser apagado. Se não houver cópia válida, "
                    "a lista recomeça vazia e os publicadores precisam ser cadastrados de novo."
                )
            ),
            submit_label=gettext("Restaurar"),
            cancel_url=reverse(page),
            eyebrow=gettext("Atualizações da plataforma"),
            template=PLATFORM_TEMPLATE,
            context={"platform_section": "updates"},
        )

    return describe


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_restore("sources"))
@require_http_methods(["POST"])
@recent_authentication_required
def restore_sources(request):
    try:
        restore_update_sources(user=request.user)
        messages.success(request, gettext("Lista de fontes restaurada."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-sources")


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_restore("publishers"))
@require_http_methods(["POST"])
@recent_authentication_required
def restore_publishers(request):
    try:
        restore_update_publishers(user=request.user)
        messages.success(request, gettext("Lista de publicadores restaurada."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-publishers")


def _uuid_key(value):
    from uuid import UUID

    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _emails(values):
    """The e-mail of each identifier that is still an account; the others stay out."""
    from .helpers import _model

    ids = {key for key in map(_uuid_key, values) if key is not None}
    if not ids:
        return {}
    return dict(_model("sk_accounts.User").objects.filter(pk__in=ids).values_list("pk", "email"))


def _actor_names(listing):
    """The e-mail of each actor of the list and the history that is still an account (#1042)."""
    values = [entry.get("actor_id") for entry in listing.get("history") or () if isinstance(entry, dict)]
    values += [row.get("added_by") for row in listing.get("publishers") or () if isinstance(row, dict)]
    return _emails(values)


def _actor_label(names, value):
    key = _uuid_key(value)
    return names.get(key) or (str(key) if key else None)


def _fingerprint(value):
    return value if isinstance(value, str) and DIGEST.fullmatch(value) else None


def _publisher_rows(listing, names):
    rows = []
    for row in listing.get("publishers") or ():
        if not isinstance(row, dict) or not _text(row.get("id"), 64):
            continue
        rows.append(
            {
                "id": row["id"],
                "origin": "managed" if row.get("origin") == "managed" else "config",
                "fingerprint": _fingerprint(row.get("fingerprint")),
                "added_by": _actor_label(names, row.get("added_by")),
                "added_at": _text(row.get("added_at"), 64),
                "sources": [value for value in row.get("sources") or () if _text(value, 32)],
            }
        )
    return rows


def _history_rows(listing, names):
    rows = []
    for entry in (listing.get("history") or ())[:50]:
        if not isinstance(entry, dict) or entry.get("action") not in ("add", "remove"):
            continue
        rows.append(
            {
                "at": _text(entry.get("at"), 64),
                "action": entry["action"],
                "id": _text(entry.get("id"), 64) or "—",
                "fingerprint": _fingerprint(entry.get("fingerprint")),
                "actor": _actor_label(names, entry.get("actor_id")) or "—",
            }
        )
    return rows


def _reserved_publishers(listing):
    """The publishers of the agent file: never registered, replaced or withdrawn here."""
    return [
        row.get("id")
        for row in listing.get("publishers") or ()
        if isinstance(row, dict) and row.get("origin") == "config"
    ]


def _publishers_page(request, form=None, *, listing=None, review=None, status=200):
    listing = listing if isinstance(listing, dict) else {}
    names = _actor_names(listing)
    enabled = listing.get("enabled") is True
    if form is None and enabled and review is None:
        form = PublisherForm(reserved=_reserved_publishers(listing))
    error = listing.get("error")
    return render(
        request,
        "skeleton/web/platform/updates/publishers.html",
        _context(
            PLATFORM,
            "publishers",
            publishers=_publisher_rows(listing, names),
            history=_history_rows(listing, names),
            publisher_form=form if enabled and review is None else None,
            review=review,
            enabled=enabled,
            listing_loaded=bool(listing),
            listing_error=ERROR_TEXT.get(error) if isinstance(error, str) else None,
            restorable=enabled and error == "invalid_managed_publishers",
        ),
        status=status,
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def publishers(request):
    """Trusted publishers (#1042): the agent file's, read-only, and the app publishers registered here.

    Registering takes two POSTs: the key, then the explicit check of its SHA-256 fingerprint. The key
    goes to the agent and nothing of it stays in the web; a private key is refused before that.
    """
    try:
        listing = update_publishers(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _publishers_page(request)
    if request.method != "POST":
        return _publishers_page(request, listing=listing)
    if listing.get("enabled") is not True:
        # The page already says the operator turned it off (#1119): no second message.
        return _publishers_page(request, listing=listing, status=400)
    if request.POST.get("step") != "confirm":
        form = PublisherForm(request.POST, reserved=_reserved_publishers(listing))
        if not form.is_valid():
            return _publishers_page(request, form, listing=listing, status=400)
        confirm = PublisherConfirmForm(
            initial={
                "publisher_id": form.cleaned_data["publisher_id"],
                "public_key": form.cleaned_data["public_key"],
                "fingerprint": form.fingerprint,
            }
        )
        review = {"id": form.cleaned_data["publisher_id"], "fingerprint": form.fingerprint, "form": confirm}
        return _publishers_page(request, listing=listing, review=review)
    confirm = PublisherConfirmForm(request.POST)
    if not confirm.is_valid():
        if confirm.non_field_errors() or not {"publisher_id", "fingerprint"} <= set(confirm.cleaned_data):
            messages.error(request, " ".join(confirm.non_field_errors()) or gettext("Pedido inválido."))
            return _publishers_page(request, listing=listing, status=400)
        review = {
            "id": confirm.cleaned_data["publisher_id"],
            "fingerprint": confirm.cleaned_data["fingerprint"],
            "form": confirm,
        }
        return _publishers_page(request, listing=listing, review=review, status=400)
    try:
        add_update_publisher(
            user=request.user,
            publisher_id=confirm.cleaned_data["publisher_id"],
            public_key=confirm.cleaned_data["public_key"],
            fingerprint=confirm.cleaned_data["fingerprint"],
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _publishers_page(request, listing=listing, status=400)
    messages.success(
        request, gettext("Publicador cadastrado. Ele já pode ser escolhido numa fonte e assinar aplicativos.")
    )
    return redirect("platform:updates-publishers")


def _describe_remove_publisher(request):
    """Withdrawing a publisher is confirmed: its sources stop, installed apps stop receiving updates (#1042)."""
    publisher_id = request.GET.get("publisher_id", "")
    if not PUBLISHER_ID.fullmatch(publisher_id):
        raise Http404
    return Confirmation(
        title=gettext("Retirar publicador"),
        subject=publisher_id,
        message=gettext(
            "O agente deixa de aceitar pacotes e índices assinados por este publicador. As fontes que usam o "
            "publicador ficam indisponíveis, com o motivo. Os aplicativos já instalados continuam rodando, mas não "
            "recebem atualização dele até que seja cadastrado de novo."
        ),
        submit_label=gettext("Retirar publicador"),
        cancel_url=reverse("platform:updates-publishers"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"publisher_id": publisher_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_remove_publisher)
@require_http_methods(["POST"])
@recent_authentication_required
def remove_publisher(request):
    publisher_id = request.POST.get("publisher_id", "")
    if not PUBLISHER_ID.fullmatch(publisher_id):
        return HttpResponse(gettext("Identificador de publicador inválido."), status=400)
    try:
        remove_update_publisher(user=request.user, publisher_id=publisher_id)
        messages.success(request, gettext("Publicador retirado."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-publishers")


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
    current = _text((inventory.get("agent") or {}).get("version"), 64)
    ready = _version_at_least(current, required)
    try:
        cluster = agent_client().cluster()
    except (ValueError, RuntimeError, OSError):
        cluster = {"mode": "single"}
    nodes, problem, failed = None, None, False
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
    if timezone.now() - continuation["started_at"] > AGENT_WAIT_LIMIT:
        return operation_status_response("failed", gettext("A atualização do agente não terminou."), page)
    progress = _agent_progress(required)
    if progress["failed"]:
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
    if timezone.now() - continuation["started_at"] > AGENT_WAIT_LIMIT:
        request.session.pop(AGENT_CONTINUATION_KEY, None)
        return render(
            request,
            "skeleton/web/platform/updates/agent-wait.html",
            _context(PLATFORM, flow="choose", wait_state="failed", required=required),
        )
    progress = _agent_progress(required)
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
    identifiers = continuation["identifiers"]
    if identifiers is not None and continuation.get("scope"):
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


@platform_page(capability="updates.operate", writes=True)
@require_safe
def operations(request):
    """The history of one area (#822): open and executed operations, or the closed previews (#821)."""
    area = _area(request.GET.get("area"))
    closed = request.GET.get("estado") == "encerradas"
    rows = DeploymentOperation.objects.order_by("-created_at")
    rows = rows.filter(operation="core_update") if area == PLATFORM else rows.exclude(operation="core_update")
    rows = rows.filter(state__in=CLOSED_PREVIEW_STATES) if closed else rows.exclude(state__in=CLOSED_PREVIEW_STATES)
    base = reverse("platform:updates-operations")
    filters = [
        {"label": gettext("Em aberto e executadas"), "url": f"{base}?area={area}", "current": not closed},
        {
            "label": gettext("Descartadas, substituídas e vencidas"),
            "url": f"{base}?area={area}&estado=encerradas",
            "current": closed,
        },
    ]
    return render(
        request,
        "skeleton/web/platform/updates/operations.html",
        _context(area, "history", operations=_described(rows[:50]), filters=filters, closed=closed),
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def operation(request, operation_id):
    # No row lock while the agent answers (#250): confirm and retry lock on their own.
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    if request.method == "POST":
        form = ConfirmationForm(request.POST)
        if not form.is_valid() or form.cleaned_data["plan_digest"] != row.plan_digest:
            messages.error(request, gettext("A confirmação não corresponde a este plano. Confira o plano de novo."))
            return redirect("platform:updates-operation", operation_id=row.pk)
        approved = False
        try:
            if request.POST.get("intent") == "retry":
                retry_submission(user=request.user, operation_id=row.pk, revision=form.cleaned_data["revision"])
            else:
                confirm_operation(
                    user=request.user,
                    operation_id=row.pk,
                    revision=form.cleaned_data["revision"],
                    force_window=request.POST.get("force_window") == "on",
                )
            approved = True
        except ConcurrentUpdate:
            # Inside the shell, never a bare 409 (#821): the page says what changed.
            messages.error(
                request,
                gettext(
                    "O plano mudou ou a instalação mudou desde a prévia. Confira o estado abaixo e, "
                    "se ele venceu, prepare a atualização de novo."
                ),
            )
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
        response = redirect("platform:updates-operation", operation_id=row.pk)
        if approved:
            _give_rescue_session(request, response, row.pk)
        return response
    status_url, stale, summary = None, False, None
    if row.state == "preview":
        # Only reads (#821): a plan of an older generation is shown as expired, never approvable.
        inventory = _inventory()
        generation = inventory.get("generation")
        stale = preview_is_stale(row, generation if type(generation) is int else None)
        summary = plan_summary(row.plan or {}, inventory or None)
    elif row.state not in CLOSED_PREVIEW_STATES:
        try:
            status = agent_client().operation(str(row.pk))  # No row lock while waiting for the agent.
            row = DeploymentOperation.objects.select_for_update().get(pk=row.pk)
            reconcile_operation(row, status)
            status_url = status.get("status_url")
        except (ConcurrentUpdate, ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
    next_steps = None
    if row.state == "succeeded":
        try:
            cards, reached = toward_target(
                update_paths(agent_client().update_status()), request.session.get(TARGET_SESSION_KEY)
            )
            if reached:
                request.session.pop(TARGET_SESSION_KEY, None)
            next_steps = [card for card in cards if card["steps"] or (card["target"] and card["blocked"])]
        except (ValueError, RuntimeError, OSError, TypeError):
            next_steps = None  # Only hides the section; the operation page never breaks for it.
    closed = row.state in CLOSED_PREVIEW_STATES
    error = ERROR_TEXT.get(row.error_code) if row.error_code else None
    row.target = describe_plan(row.plan)
    return render(
        request,
        "skeleton/web/platform/updates/operation.html",
        _context(
            area_of(row.operation),
            "history" if closed else None,
            flow=None if closed else "approve" if row.state == "preview" else "follow",
            next_steps=next_steps,
            operation=row,
            closed=closed,
            stale=stale,
            summary=summary,
            error_text=error,
            confirmation_form=ConfirmationForm(
                initial={"revision": row.revision, "plan_digest": row.plan_digest},
                rolling=(row.plan or {}).get("rollout_mode") == "rolling",
            ),
            status_url=status_url,
            # Where this goes on if the update leaves the site in maintenance (#1230).
            rescue_path=RESCUE_PATH if row.state in (*ACTIVE_STATES, "failed") else None,
            can_retry=submission_can_retry(row),
            recovery_form=RecoveryForm(initial={"revision": row.revision})
            if row.state in ("failed", "interrupted")
            else None,
        ),
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def discard(request, operation_id):
    """Discard a plan awaiting approval (#821); it can be prepared again at any time."""
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        return HttpResponse(gettext("Revisão inválida."), status=400)
    try:
        discard_preview(user=request.user, operation_id=row.pk, revision=revision)
    except ConcurrentUpdate:
        messages.error(request, gettext("Este plano já foi aprovado, descartado ou substituído."))
        return redirect("platform:updates-operation", operation_id=row.pk)
    messages.success(request, gettext("Plano descartado. Você pode preparar a atualização de novo quando quiser."))
    return redirect(AREAS[area_of(row.operation)]["url_name"])


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def recover(request, operation_id):
    """Recover a failed operation through the running agent (#1005): the same guard as the approval."""
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    form = RecoveryForm(request.POST)
    if not form.is_valid():
        return HttpResponse(gettext("Pedido de recuperação inválido."), status=400)
    try:
        request_recovery(
            user=request.user,
            operation_id=row.pk,
            revision=form.cleaned_data["revision"],
            action=form.cleaned_data["action"],
            acknowledge_new_writes=form.cleaned_data["acknowledge_new_writes"],
        )
    except ConcurrentUpdate:
        messages.error(request, gettext("A operação mudou desde que a página foi aberta. Confira o estado abaixo."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    else:
        messages.success(request, gettext("A recuperação começou no agente; esta página mostra o andamento."))
    return redirect("platform:updates-operation", operation_id=row.pk)


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def status_link(request, operation_id):
    """Open the independent follow-up channel of a plan (#823): the ticket is asked for on the click.

    The ticket is short-lived and private to this operation; it is never stored, and asking for it
    only when the operator opens it keeps it from expiring on a page left open.
    """
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    try:
        url = agent_client().status_ticket(str(row.pk)).get("status_url")
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-operation", operation_id=row.pk)
    if not isinstance(url, str) or not re.fullmatch(r"https?://[^\s\"'<>]{1,2000}", url):
        messages.error(request, gettext("O agente não devolveu um endereço de acompanhamento válido."))
        return redirect("platform:updates-operation", operation_id=row.pk)
    return HttpResponseRedirect(url)


# --------------------------------------------------------------------------- rescue console (#1230)
#
# The agent draws the console at RESCUE_PATH while an update keeps the site in maintenance, and
# decides by itself who enters: a rescue code, or the session of who approved the operation. Here
# the platform administrator generates codes (shown once), sees which are valid and what happened in
# the console, revokes codes and ends sessions. No code or session value is stored by the web.

RESCUE_EVENTS = {
    "code_added": gettext_lazy("Código gerado"),
    "code_revoked": gettext_lazy("Código revogado"),
    "code_used": gettext_lazy("Entrada com código"),
    "code_refused": gettext_lazy("Código recusado na entrada"),
    "ticket_issued": gettext_lazy("Sessão dada a quem aprovou"),
    "sessions_revoked": gettext_lazy("Sessões encerradas"),
    "action_started": gettext_lazy("Ação iniciada"),
    "action_refused": gettext_lazy("Ação recusada"),
    "action_finished": gettext_lazy("Ação concluída"),
    "action_failed": gettext_lazy("Ação falhou"),
    "logout": gettext_lazy("Saída do console"),
}
RESCUE_ACTIONS = {
    "abort": gettext_lazy("voltar à versão anterior"),
    "restore": gettext_lazy("restaurar o backup"),
    "complete": gettext_lazy("concluir a atualização"),
    "recheck": gettext_lazy("conferir de novo o release ativo"),
    "repoint": gettext_lazy("repor o release ativo"),
    "agent_restart": gettext_lazy("reiniciar o agente"),
    "agent_rollback": gettext_lazy("voltar o agente à versão anterior"),
    "agent_update": gettext_lazy("atualizar o agente"),
}
RESCUE_RESULT = re.compile(r"[a-z0-9_]{1,80}")


def _give_rescue_session(request, response, operation_id):
    """Who has just approved gets the console's session in this browser (#1230); never required."""
    try:
        ticket = approver_rescue_ticket(user=request.user, operation_id=operation_id)
    except (ValueError, RuntimeError, OSError):
        return
    if ticket is None:
        return
    response.set_cookie(
        RESCUE_COOKIE,
        ticket["value"],
        max_age=ticket["max_age"],
        path=RESCUE_PATH,
        secure=request.is_secure(),
        httponly=True,
        samesite="Strict",
    )


def _rescue_code_rows(listing):
    rows = []
    for row in (listing.get("codes") or ())[:16]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not RESCUE_CODE_ID.fullmatch(row["id"]):
            continue
        rows.append(
            {
                "id": row["id"],
                "created_at": _text(row.get("created_at"), 64),
                "expires_at": _text(row.get("expires_at"), 64),
            }
        )
    return rows


def _rescue_event_rows(listing):
    entries = [entry for entry in (listing.get("events") or ())[:20] if isinstance(entry, dict)]
    names = _emails([entry.get("actor_id") for entry in entries])
    rows = []
    for entry in entries:
        if entry.get("event") not in RESCUE_EVENTS:
            continue
        details = []
        if entry.get("action") in RESCUE_ACTIONS:
            details.append(str(RESCUE_ACTIONS[entry["action"]]))
        code_id = entry.get("code_id")
        if isinstance(code_id, str) and RESCUE_CODE_ID.fullmatch(code_id):
            details.append(gettext("código %(code)s") % {"code": code_id})
        result = entry.get("result")
        if isinstance(result, str) and RESCUE_RESULT.fullmatch(result):
            details.append(str(ERROR_TEXT.get(result) or result))
        rows.append(
            {
                "at": _text(entry.get("at"), 64),
                "label": RESCUE_EVENTS[entry["event"]],
                "detail": " · ".join(details) or "—",
                "actor": _actor_label(names, entry.get("actor_id")) or "—",
            }
        )
    return rows


@platform_page(capability="updates.operate", writes=True)
@require_safe
def rescue(request):
    """Resgate: what the console is and where it opens; the agent's list loads after (#1165)."""
    return render(
        request,
        "skeleton/web/platform/updates/rescue.html",
        _context(PLATFORM, "rescue", rescue_url=request.build_absolute_uri(RESCUE_PATH)),
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
@recent_authentication_required
def logs(request, run_id):
    """The command logs of an operation, a plan or an agent build (#1232); the agent's text loads after.

    Reading needs a recent authentication: the text is redacted by the agent, yet it is what the
    commands printed on the server.
    """
    return render(
        request,
        "skeleton/web/platform/updates/logs.html",
        _context(PLATFORM, "history", run_id=str(run_id)),
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def logs_panel(request, run_id, step=None):
    """The steps of a run and the redacted tail of one (#1232): a region of the log and operation pages.

    Without a recent authentication it shows only the way to confirm it; an agent from before
    #1232 answers ``not_found`` and the region says to update the agent.
    """
    from skeleton.accounts.reauthentication import has_recent_authentication

    if step is not None and not re.fullmatch(r"\d{2}", step):
        raise Http404
    page = reverse("platform:updates-logs", kwargs={"run_id": run_id})
    logs, agent_error, missing = None, None, False
    reauthenticate = not has_recent_authentication(request)
    if not reauthenticate:
        try:
            logs = operation_logs(user=request.user, run_id=run_id, step=step)
        except (ValueError, RuntimeError, OSError) as exc:
            if getattr(exc, "code", None) == "not_found":
                missing = True  # No log for this run, or an agent from before #1232.
            else:
                agent_error = error_text(exc)[0]
    return _panel(
        request,
        "skeleton/web/platform/updates/logs-panel.html",
        _context(
            PLATFORM,
            "history",
            run_id=str(run_id),
            logs=logs,
            agent_error=agent_error,
            missing=missing,
            reauthenticate=reauthenticate,
            page=page,
        ),
        title=gettext("Log"),
        back="platform:updates-operations",
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def rescue_panel(request):
    """The valid codes, never their values, and what happened in the console: the agent's part of the tab."""
    listing, agent_error, unsupported = {}, None, False
    try:
        listing = rescue_codes(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            unsupported = True  # An agent from before the console: the tab says how to get it.
        else:
            agent_error = error_text(exc)[0]
    listing = listing if isinstance(listing, dict) else {}
    limit = listing.get("limit") if type(listing.get("limit")) is int else 5
    codes = _rescue_code_rows(listing)
    return _panel(
        request,
        "skeleton/web/platform/updates/rescue-panel.html",
        _context(
            PLATFORM,
            "rescue",
            agent_error=agent_error,
            unsupported=unsupported,
            loaded=bool(listing),
            codes=codes,
            limit=limit,
            days=listing.get("days") if type(listing.get("days")) is int else 7,
            can_generate=bool(listing) and len(codes) < limit,
            events=_rescue_event_rows(listing),
        ),
        title=gettext("Códigos de resgate"),
        back="platform:updates-rescue",
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_code(request):
    """Generate a rescue code and show it this once: the agent keeps only its hash, the web nothing."""
    try:
        made = add_rescue_code(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-rescue")
    response = render(
        request,
        "skeleton/web/platform/updates/rescue-code.html",
        _context(
            PLATFORM,
            "rescue",
            code=_text(made["code"], 64),
            expires_at=_text(made.get("expires_at"), 64),
            rescue_url=request.build_absolute_uri(RESCUE_PATH),
        ),
    )
    response["Cache-Control"] = "no-store"  # The code is on this page and nowhere else.
    return response


def _describe_revoke_rescue_code(request):
    code_id = request.GET.get("id", "")
    if not RESCUE_CODE_ID.fullmatch(code_id):
        raise Http404
    return Confirmation(
        title=gettext("Revogar código de resgate"),
        subject=code_id,
        message=gettext(
            "Este código deixa de abrir o console de resgate. Uma sessão já aberta com ele continua até expirar; "
            "para encerrá-la agora, use Encerrar sessões."
        ),
        submit_label=gettext("Revogar código"),
        cancel_url=reverse("platform:updates-rescue"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"id": code_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_revoke_rescue_code)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_revoke(request):
    code_id = request.POST.get("id", "")
    if not RESCUE_CODE_ID.fullmatch(code_id):
        return HttpResponse(gettext("Identificador de código inválido."), status=400)
    try:
        revoke_rescue_code(user=request.user, code_id=code_id)
        messages.success(request, gettext("Código de resgate revogado."))
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            messages.info(request, gettext("Este código já tinha sido usado, revogado ou vencido."))
        else:
            _error(request, exc)
    return redirect("platform:updates-rescue")


def _describe_end_rescue_sessions(request):
    return Confirmation(
        title=gettext("Encerrar sessões do console de resgate"),
        message=gettext(
            "Toda sessão aberta no console de resgate termina agora, inclusive a de quem aprovou uma atualização "
            "em andamento. Os códigos ainda não usados continuam valendo."
        ),
        submit_label=gettext("Encerrar sessões"),
        cancel_url=reverse("platform:updates-rescue"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_end_rescue_sessions)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_sessions(request):
    try:
        revoke_rescue_sessions(user=request.user)
        messages.success(request, gettext("Sessões do console de resgate encerradas."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    response = redirect("platform:updates-rescue")
    response.delete_cookie(RESCUE_COOKIE, path=RESCUE_PATH)
    return response


# --------------------------------------------------------------------------- the agent itself (#1231)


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


# --------------------------------------------------------------------- diagnostics and repairs (#1233, #1234)

# The URL slug of each repair; the agent's kinds stay out of the address.
REPAIR_SLUGS = {
    "prune": "prune",
    "cancel-preparation": "cancel_preparation",
    "restart-services": "restart_services",
    "release": "repair_release",
}


def _remedy(remedy):
    """What the screen offers for a remedy of the agent: a link, a repair or only the sentence."""
    links = {
        "rescue_console": ("platform:updates-rescue", gettext("Abrir Resgate")),
        "prune": ("platform:updates-prune", gettext("Ver o que pode ser apagado")),
        "agent_update": ("platform:updates", gettext("Ver o agente")),
        "sources": ("platform:updates-sources", gettext("Ver as fontes")),
        "nodes": ("platform:nodes", gettext("Ver os nós")),
        "retry": ("platform:updates-diagnostics", gettext("Verificar de novo")),
    }
    repairs = {
        "repair_release": "release",
        "cancel_preparation": "cancel-preparation",
        "restart_services": "restart-services",
    }
    if remedy in links:
        url_name, label = links[remedy]
        return {"url": reverse(url_name), "label": label, "repair": False}
    if remedy in repairs:
        slug = repairs[remedy]
        return {
            "url": reverse("platform:updates-repair", kwargs={"kind": slug}),
            "label": str(REPAIR_TEXT[REPAIR_SLUGS[slug]]),
            "repair": True,
        }
    return None


@platform_page(capability="updates.operate", writes=True)
@require_safe
def diagnostics(request):
    """Diagnóstico (#1233): what the agent checks of this node; the checks load after (#1165)."""
    return render(request, "skeleton/web/platform/updates/diagnostics.html", _context(PLATFORM, "diagnostics"))


@platform_page(capability="updates.operate", writes=True)
@require_safe
def diagnostics_panel(request):
    """The checks, the problems first, each with its sentence and the action that fixes it; and the repairs."""
    report, history, agent_error, unsupported = None, [], None, False
    try:
        report = installation_diagnostics(user=request.user)
        history = repair_history(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            unsupported = True  # An agent from before #1233.
        else:
            agent_error = error_text(exc)[0]
    rows = [
        {
            "label": DIAGNOSTIC_CHECK_TEXT.get(row["check"], row["check"]),
            "severity": row["severity"],
            "text": diagnostic_sentence(row["code"], row["data"]),
            "remedy": _remedy(row["remedy"]) if row["severity"] != "ok" else None,
        }
        for row in (report or {}).get("checks", ())
    ]
    names = _emails(entry["actor_id"] for entry in history)
    repairs = [
        {
            "at": entry["at"],
            "label": REPAIR_TEXT[entry["kind"]],
            "result": gettext("Concluído") if entry["result"] == "done" else error_text(_Coded(entry["result"]))[0],
            "done": entry["result"] == "done",
            "actor": _actor_label(names, entry["actor_id"]) or "—",
        }
        for entry in history
    ]
    return _panel(
        request,
        "skeleton/web/platform/updates/diagnostics-panel.html",
        _context(
            PLATFORM,
            "diagnostics",
            checks=rows,
            problems=sum(1 for row in rows if row["severity"] != "ok"),
            checked_at=(report or {}).get("checked_at"),
            repairs=repairs,
            agent_error=agent_error,
            unsupported=unsupported,
        ),
        title=gettext("Diagnóstico"),
        back="platform:updates-diagnostics",
    )


class _Coded(Exception):
    """A result code of the repairs' history, read by ``error_text`` like an agent failure."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@platform_page(capability="updates.operate", writes=True)
@require_safe
def prune(request):
    """What a prune removes (#1234): the agent's list loads after; removing asks for confirmation."""
    return render(request, "skeleton/web/platform/updates/prune.html", _context(PLATFORM, "diagnostics"))


@platform_page(capability="updates.operate", writes=True)
@require_safe
def prune_panel(request):
    listing, agent_error = None, None
    try:
        listing = prune_listing(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        agent_error = error_text(exc)[0]
    return _panel(
        request,
        "skeleton/web/platform/updates/prune-panel.html",
        _context(PLATFORM, "diagnostics", listing=listing, agent_error=agent_error),
        title=gettext("O que pode ser apagado"),
        back="platform:updates-prune",
    )


def _describe_repair(request, kind):
    kind = REPAIR_SLUGS.get(kind)
    if kind is None:
        raise Http404
    messages_by_kind = {
        "prune": gettext(
            "O agente apaga as versões que não estão em uso nem são a anterior, as prévias com mais de 7 dias e os "
            "backups fora do prazo de retenção. A versão em uso, a anterior e o backup da última atualização ficam."
        ),
        "cancel_preparation": gettext(
            "A prévia em preparação para, e o comando que ela roda é encerrado. Nada foi aplicado: depois disso, "
            "prepare a prévia de novo."
        ),
        "restart_services": gettext(
            "Web, worker e agendador deste nó reiniciam na versão em uso. As requisições em andamento podem falhar "
            "durante alguns segundos."
        ),
        "repair_release": gettext(
            "O agente monta de novo a versão em uso a partir dos mesmos pacotes conferidos e da mesma versão de "
            "origem. Só troca se o resultado for idêntico, arquivo por arquivo, ao que ele registrou; a versão "
            "alterada fica guardada até a próxima limpeza. Os serviços reiniciam no fim."
        ),
    }
    return Confirmation(
        title=str(REPAIR_TEXT[kind]),
        subject=gettext("Agente de deployment"),
        message=messages_by_kind[kind],
        submit_label=str(REPAIR_TEXT[kind]),
        cancel_url=reverse("platform:updates-diagnostics"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_repair)
@require_http_methods(["POST"])
@recent_authentication_required
def repair(request, kind):
    """Run one repair of #1234; the agent records it with who asked, and the long ones run in its thread."""
    agent_kind = REPAIR_SLUGS.get(kind)
    if agent_kind is None:
        raise Http404
    try:
        run_repair(user=request.user, kind=agent_kind)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-diagnostics")
    if agent_kind == "cancel_preparation":
        messages.success(request, gettext("Preparação cancelada. Prepare a prévia de novo quando quiser."))
    else:
        messages.success(
            request,
            gettext("Reparo iniciado. O resultado aparece no histórico de reparos, abaixo, em alguns instantes."),
        )
    return redirect("platform:updates-diagnostics")


# --------------------------------------------------------------------------- agent settings (#1238)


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
