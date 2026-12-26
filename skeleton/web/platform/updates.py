"""Versions and updates of the platform (/platform/updates/), in steps.

The web process only asks the independent deployment agent for previews and
approvals; it never runs pip, migrations or DDL. Mutations require a platform
administrator, CSRF and a recent authentication. The upload handler is bounded
and installed before CSRF parses the multipart body, in place of the global
attachment bound (``SKELETON_PACKAGE_MAX_BYTES`` instead of ``SKELETON_UPLOAD_MAX_BYTES``).

This module draws choosing and planning, and is the facade of the screens split by subject
(#1243): ``updates_common`` (areas, context, errors, the agent's client), ``updates_advice``
(the agent's advice, #1242), ``updates_paths`` (the paths of agents without advice),
``updates_agent``, ``updates_sources`` and ``updates_operation``. The routes keep naming
``updates.<view>``.
"""

import tempfile
from pathlib import Path

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods, require_safe
from packaging.version import InvalidVersion, Version

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.instance.resolve import is_replicated
from skeleton.system.deployment_client import AgentError, sanitize_details
from skeleton.system.models import ComponentInstallation, DeploymentOperation
from skeleton.system.releases import (
    RESCUE_PATH,
    accept_catalogue_digest,
    agent_client,
    invalidate_update_notice,
    plan_artifact,
    preview_status,
    record_preview,
    remember_update_notice,
    request_preview,
    request_set_preview,
    require_release_operator,
)
from skeleton.web.fragments import operation_status_response

from .guards import platform_page
from .updates_advice import agent_first_mark, agent_upgrade_offer, read_advice
from .updates_agent import (  # noqa: F401 - the facade of #1243
    BOOT_REASON_TEXT,
    _agent_progress,
    _catalog_agent_upgrade,
    _continuation,
    _continue_after_agent,
    _describe_agent_restart,
    _describe_agent_rollback,
    _setting_initial,
    _start_agent_update,
    _valid_selection,
    agent_restart,
    agent_rollback,
    agent_setting,
    agent_settings_page,
    agent_settings_panel,
    agent_wait,
    agent_wait_message,
    agent_wait_state,
    boot_error_text,
    reconcile_text,
    update_agent,
)
from .updates_common import (  # noqa: F401 - the facade of #1243
    ACTIVE_STATES,
    AGENT_COMPONENT,
    AGENT_CONTINUATION_KEY,
    AGENT_GUIDE_ANCHORS,
    AGENT_WAIT_LIMIT,
    APPS,
    AREAS,
    CORE_COMPONENT,
    CORE_ORIGIN_LABELS,
    DIGEST,
    ERROR_REMEDY_LINKS,
    FLOW_STEPS,
    MAX_SET_CHANGES,
    PANEL_BASE,
    PLATFORM,
    SET_ACTIONS,
    SET_SCOPES,
    TARGET,
    TARGET_SESSION_KEY,
    TARGET_UNREACHABLE,
    _agent_reads,
    _area,
    _component_names,
    _context,
    _described,
    _documentation_base,
    _error,
    _identifiers,
    _installed_components,
    _inventory,
    _panel,
    _version_at_least,
    active_operations,
    agent_guide,
    area_of,
    describe_plan,
    error_remedy,
    error_text,
    guide_url,
    log_id_of,
    open_previews,
    ready_plan,
    running_core,
)
from .updates_forms import (  # noqa: F401 - the facade of #929
    PACKAGE_ACTIONS,
    AgentSettingForm,
    ApprovalForm,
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
from .updates_operation import (  # noqa: F401 - the facade of #1243
    REPAIR_SLUGS,
    RESCUE_ACTIONS,
    RESCUE_EVENTS,
    RESCUE_RESULT,
    _Coded,
    _describe_cluster_restart,
    _describe_end_rescue_sessions,
    _describe_repair,
    _describe_revoke_rescue_code,
    _give_rescue_session,
    _remedy,
    _rescue_code_rows,
    _rescue_event_rows,
    approve_operation,
    cluster_restart,
    diagnostics,
    diagnostics_panel,
    discard,
    logs,
    logs_panel,
    operation,
    operation_state,
    operations,
    prune,
    prune_panel,
    recover,
    repair,
    rescue,
    rescue_code,
    rescue_panel,
    rescue_revoke,
    rescue_sessions,
    status_link,
)
from .updates_paths import (  # noqa: F401 - the facade of #1243
    DOCUMENT_CORE,
    _agent_behind,
    _agent_offer,
    _blocking,
    _skipped_versions,
    _steps,
    _transition,
    agent_package_for,
    agent_rows,
    agent_upgrade,
    brings_transition_agent,
    manual_update,
    mark_agent_first,
    set_changes,
    toward_target,
    update_paths,
)
from .updates_progress import new_version_card, plan_title
from .updates_sources import (  # noqa: F401 - the facade of #1243
    _actor_label,
    _actor_names,
    _code_text,
    _describe_remove_publisher,
    _describe_remove_source,
    _describe_restore,
    _emails,
    _fingerprint,
    _history_rows,
    _managed_source,
    _own_token,
    _probe_message,
    _publisher_rows,
    _publishers_page,
    _reserved_publishers,
    _source_row,
    _sources_page,
    _uuid_key,
    publishers,
    publishers_panel,
    remove_publisher,
    remove_source,
    restore_publishers,
    restore_sources,
    sources,
    sources_panel,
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
    "operation_state",
    "operations",
    "plan",
    "preview",
    "prune",
    "prune_panel",
    "publishers",
    "publishers_panel",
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
    "sources_panel",
    "status_link",
    "update_agent",
    "upload",
]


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
    selection=None,
):
    """The plan before its preview (#823): a summary and one button when the plan came prefilled.

    The full form (operation, digests, app IDs) is the advanced, manual path, on a page of its
    own (one field form per page, #1104): it opens by itself when it comes back with an error or
    when nothing came prefilled. The summary only shows when something is missing (#1492): see
    ``_prepare_plan``.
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
            flow="review",
            plan_manual=manual,
            plan_values=values,
            plan_heading=plan_heading(values, artifact),
            plan_form=form,
            artifact=artifact,
            problems=problems,
            problem_suggestions=any(problem.get("suggestions") for problem in problems),
            # What is missing is of the instance, not a package (#1545, #1546): solved on another page.
            instance_problems=bool(problems) and all(_of_the_instance(problem) for problem in problems),
            instance_replicated=is_replicated(),
            plan_selection=_selection_fields(selection),
            plan_action=plan_action,
            plan_artifacts=plan_artifacts,
            agent_offer=agent_offer,
        ),
        status=status,
    )


def _of_the_instance(problem):
    code = problem.get("code") or ""
    return code.startswith("requirement_") or code in ("configuration_error", "restore_lock_capacity")


def _selection_fields(selection):
    """``(name, value)`` of the hidden fields that ask for the same catalogue set again (#1546).

    A plan of a suite only exists from its set: sent again as packages, its members would be refused.
    """
    fields = []
    for name, value in (selection or {}).items():
        fields += [(name, item) for item in value] if isinstance(value, list) else [(name, value)]
        if name == "optional":
            fields.append(("optional_sent", "1"))
    return fields


def _prepare_plan(request, *, action, artifacts, artifact=None, agent_offer=None):
    """Ask for the preview of a plan with its packages at hand (#1492), without a page in between.

    The plan page opens only when something is missing: the release has no dependencies for this
    server, its agent must come before the core, or the agent refuses the plan (then with what to add).
    """
    if (
        artifact is not None
        and artifact.get("kind") == "release"
        and (not artifact.get("target") or (agent_offer or {}).get("before_core"))
    ):
        initial = {"action": action, "artifacts": artifacts}
        return _plan_page(request, PlanForm(initial=initial), artifact=artifact, agent_offer=agent_offer)
    form = PlanForm({"action": action, "artifacts": artifacts})
    if not form.is_valid():
        return _plan_page(request, form, status=400)
    try:
        plan_id = request_preview(user=request.user, **form.cleaned_data)
    except (ValueError, RuntimeError, OSError) as exc:
        return _preview_failure(request, form, exc)
    return redirect("platform:updates-preview", plan_id=plan_id)


def _agent_before_plan(request, *, identifiers=None, scope=None, selection=None):
    """Install the newer agent the agent's advice names before any plan (#1241), or ``None`` to go on.

    Only the agent decides it (``state == "agent_first"``): it is idle, replaces itself and has a
    newer agent of its major in the verified sources (or, a transition agent, a newer core release
    whose package carries one). An agent without advice keeps the path of before. When the newer
    agent cannot be fetched or installed, a warning says so and the plan goes on with this agent.
    """
    advice = read_advice()
    first = advice["agent_first"] if advice is not None and advice["state"] == "agent_first" else None
    if first is None:
        return None
    try:
        component, kind = (AGENT_COMPONENT, "agent") if first["package"] == "agent" else (CORE_COMPONENT, "release")
        fetched = agent_client().fetch_release(
            component_id=component, version=first["version"], source_id=first["source_id"]
        )
        digest = fetched.get("digest") if isinstance(fetched, dict) else None
        if fetched.get("kind") != kind or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise AgentError("package_verification_failed", 409)
        offer = fetched.get("agent") if isinstance(fetched.get("agent"), dict) else {}
        required = first["version"] if kind == "agent" else _text(offer.get("version"), 64)
        if required is None:
            raise AgentError("release_without_agent", 409)
        return _start_agent_update(
            request,
            digest=digest,
            required=required,
            action="core_update",
            identifiers=identifiers,
            scope=scope,
            selection=selection,
            optional=True,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        messages.warning(
            request,
            gettext(
                "O agente de deployment não foi atualizado para %(version)s antes do plano: %(reason)s "
                "O plano segue com o agente atual."
            )
            % {"version": first["version"], "reason": error_text(exc)[0]},
        )
        return None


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
            flow="review",
            artifact=artifact,
            agent=agent,
            identifiers=identifiers,
            plan_artifacts=artifacts,
            manual=manual_update(agent, artifact.get("digest")),
            package=package,
            protocol=protocol,
        ),
    )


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


def _chosen_target(request):
    """The core version the operator chose (#653): ``?target=`` or the one kept in the session."""
    target = _text(request.GET.get("target"), 64)
    if target is None:
        return request.session.get(TARGET_SESSION_KEY)
    if target == "latest":  # The default path again: forget the chosen version.
        request.session.pop(TARGET_SESSION_KEY, None)
        return None
    return target


@platform_page(capability="updates.operate", writes=True)
@require_safe
def installed(request):
    """Atualizações da plataforma (#822): only what the database knows (#1165); the agent's panels load after.

    ``?target=`` (the version chosen in the form of the core card) goes to the panel as is.
    """
    target = _text(request.GET.get("target"), 64)
    pending = open_previews(PLATFORM)
    return render(
        request,
        "skeleton/web/platform/updates/platform.html",
        _context(
            PLATFORM,
            "overview",
            core=running_core(),
            target=target if target and TARGET.fullmatch(target) else None,
            pending=pending,
            ready=ready_plan(pending),
            active=active_operations(),
            components=ComponentInstallation.objects.order_by("kind", "component_id"),
        ),
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def platform_panel(request, target=None):
    """The core, the agent and the consultation of the sources (#1165): the agent's part of the page."""
    if target is not None and not TARGET.fullmatch(target):
        raise Http404
    inventory, status, agent_error = _agent_reads()
    # What the agent advises (#1242), when it can: its paths and the agent to install first.
    advice = read_advice() if not agent_error else None
    paths = update_paths({"paths": advice["paths"]} if advice else status, _component_names(inventory))
    if target == "latest":  # The default path again: forget the chosen version.
        request.session.pop(TARGET_SESSION_KEY, None)
        chosen = None
    else:
        chosen = target if target is not None else request.session.get(TARGET_SESSION_KEY)
    paths, reached = toward_target(paths, chosen)
    if reached:
        request.session.pop(TARGET_SESSION_KEY, None)
    if advice is None:
        mark_agent_first(paths, inventory.get("agent"))  # An agent without advice (compatibility).
    core_card = next((card for card in paths if card["component_id"] == CORE_COMPONENT), None)
    releases = [
        row
        for row in status.get("releases") or ()
        if isinstance(row, dict) and row.get("component_id") == CORE_COMPONENT
    ]
    if advice is not None and core_card is not None and core_card["steps"]:
        mark = agent_first_mark(advice)
        if mark is not None:
            core_card["agent_first"] = mark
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
            agent_upgrade=(
                agent_upgrade_offer(advice) if advice is not None else agent_upgrade(status, inventory.get("agent"))
            ),
            boot_error=boot_error_text((inventory.get("agent") or {}).get("boot_error")),
            reconciled=reconcile_text(inventory.get("config_reconcile")),
            check=_check_summary(status),
            core_card=core_card,
            app_updates=sum(1 for card in paths if card["component_id"] != CORE_COMPONENT and card["latest"]),
            releases=releases,
            # A plan awaiting approval is already the first card of the page (#1492).
            now=None if open_previews(PLATFORM) else new_version_card(core_card, running_core().get("version")),
            release_notes=bool(core_card and core_card["steps"])
            and any(row.get("notes") for row in releases if row.get("version") == core_card["steps"][0]["version"]),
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
    pending = open_previews(APPS)
    return render(
        request,
        "skeleton/web/platform/updates/apps-area.html",
        _context(APPS, "overview", pending=pending, ready=ready_plan(pending), active=active_operations()),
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
            ready=bool(open_previews(APPS)),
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
            return _prepare_plan(
                request, action=action, artifacts=digest, artifact=artifact, agent_offer=_agent_offer(artifact)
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


def _preview_failure(request, form, exc, *, selection=None):
    _error(request, exc)
    cleaned = getattr(form, "cleaned_data", {}) or {}
    return _plan_page(
        request,
        form,
        status=409 if getattr(exc, "details", ()) else 400,
        problems=selectable_problems(describe_problems(getattr(exc, "details", ()))),
        plan_action=cleaned.get("action", ""),
        plan_artifacts=" ".join(cleaned.get("artifacts", ())),
        selection=selection,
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


REQUIREMENT_STATES = ("met", "missing", "invalid", "pending", "unknown")


def plan_requirements(plan):
    """What the apps of the plan ask of the instance and how it stands (#1546), in a closed shape.

    ``open`` has what the person still has to do or know: a recommended one that is missing, a secret to
    fill once the app is installed, a setting only the new version knows. ``met`` has the rest.
    """
    result = {"open": [], "met": []}
    for raw in ((plan.get("requirements") if isinstance(plan, dict) else None) or ())[:128]:
        if (
            not isinstance(raw, dict)
            or raw.get("state") not in REQUIREMENT_STATES
            or not _text(raw.get("setting"), 100)
        ):
            continue
        apps = [_text(app.get("name"), 200) for app in raw.get("apps") or () if isinstance(app, dict)]
        result["met" if raw["state"] == "met" else "open"].append(
            {
                "kind": raw.get("kind"),
                "setting": raw["setting"],
                "state": raw["state"],
                "reason": _text(raw.get("reason"), 300) or "",
                "apps": ", ".join(name for name in apps[:8] if name),
            }
        )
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
        "requirements": plan_requirements(plan),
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
    """Follow a plan the agent prepares (#298), then approve it or keep it for later (#1492).

    GET only reads. ``intent=approve`` records the plan and approves it at once, bound to the digest
    the page showed; any other POST only records it, waiting for approval.
    """
    if request.method == "POST":
        if request.POST.get("intent") == "approve":
            return _approve_shown_plan(request, plan_id)
        try:
            row = record_preview(user=request.user, plan_id=plan_id)
        except (ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
            return redirect("platform:updates-preview", plan_id=plan_id)
        if getattr(row, "replaced", 0):
            messages.info(request, gettext("O plano anterior para os mesmos componentes foi substituído por este."))
        if row.state == "preview":
            messages.success(request, gettext("Plano guardado. Aprove quando quiser, enquanto a instalação não mudar."))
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
        return _preview_failure(request, form, _PreparationFailed(status, log_id=str(plan_id)), selection=selection)
    plan_data = status.get("plan") or {}
    ready = status["state"] == "ready"
    if ready and isinstance(plan_data.get("digest"), str):
        recorded = DeploymentOperation.objects.filter(plan_digest=plan_data["digest"]).only("pk").first()
        if recorded is not None:  # Kept for later or already approved: that page has its next step.
            return redirect("platform:updates-operation", operation_id=recorded.pk)
    inventory = _inventory() if ready else {}
    generation = inventory.get("generation")
    return render(
        request,
        "skeleton/web/platform/updates/preview.html",
        _context(
            area_of(plan_data.get("action") or source.get("action")),
            flow="review",
            plan_id=str(plan_id),
            plan_title=plan_title(plan_data or source, "review", _component_names(inventory)),
            # The installation changed while the plan was on screen: it can no longer run (#821).
            stale=ready and type(generation) is int and generation != plan_data.get("generation"),
            approval_form=ApprovalForm(
                initial={"plan_digest": plan_data.get("digest")},
                rolling=plan_data.get("rollout_mode") == "rolling",
            )
            if ready
            else None,
            rescue_path=RESCUE_PATH,
            plan_state=status["state"],
            preparing_message=preview_message(plan_progress(status)),
            plan=plan_data,
            summary=plan_summary(plan_data, inventory) if ready else None,
            theme_warnings=uninstall_theme_warnings(source),
        ),
    )


def _approve_shown_plan(request, plan_id):
    """Record and approve the plan the preview page showed, in one click (#1492).

    Same guarantees as the approval of a kept plan: the digest posted is the one the page showed,
    the row is locked and approved by its revision, and the generation is read from the agent again.
    Anything that changed approves nothing and sends the person back to look.
    """
    form = ApprovalForm(request.POST, rolling=True)
    if not form.is_valid():
        messages.error(request, gettext("A confirmação não corresponde a este plano. Confira o plano de novo."))
        return redirect("platform:updates-preview", plan_id=plan_id)
    try:
        row = record_preview(user=request.user, plan_id=plan_id, expected_digest=form.cleaned_data["plan_digest"])
    except ConcurrentUpdate:
        messages.error(request, gettext("O plano mudou desde que a página foi aberta. Confira o plano de novo."))
        return redirect("platform:updates-preview", plan_id=plan_id)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-preview", plan_id=plan_id)
    response = redirect("platform:updates-operation", operation_id=row.pk)
    approve_operation(request, response, row.pk, revision=row.revision, force_window=form.cleaned_data["force_window"])
    return response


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
            flow="review",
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
        return _prepare_plan(request, action=data["action"], artifacts=" ".join(artifacts))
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
        first = _agent_before_plan(request, identifiers=identifiers)
        if first is not None:
            return first
        artifact = agent_client().fetch_release(**identifiers)
        return _fetched_plan(request, identifiers, artifact)
    except (ValueError, RuntimeError, OSError) as exc:
        conflict = digest_conflict(getattr(exc, "details", ()))
        if conflict is not None:
            return _digest_page(request, conflict, retry="fetch")
        _error(request, exc)
        return redirect(back)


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
        return _agent_before_plan(request, selection=selection) or _set_plan(request, selection, back=back)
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
        first = _agent_before_plan(request, identifiers=identifiers, scope=selection["scope"])
        if first is not None:
            return first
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
    # After the wait (``automatic`` off) the agent is already the one this step asked for.
    offer = _agent_offer(artifact) if automatic else None
    return _prepare_plan(request, action=action, artifacts=digest, artifact=artifact, agent_offer=offer)
