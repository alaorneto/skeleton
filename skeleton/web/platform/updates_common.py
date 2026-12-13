"""Shared pieces of the update screens (#1243): areas, the page context, errors and the agent's client."""

import re
from datetime import timedelta
from uuid import UUID

from django.contrib import messages
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_lazy
from packaging.version import InvalidVersion, Version

from skeleton.system.models import DeploymentOperation
from skeleton.system.releases import (
    UPSTREAM_REPOSITORY,
    DeploymentUnavailable,
    plan_scope,
    remember_update_notice,
)
from skeleton.web.fragments import render_fragment

from .updates_codes import remedy_of
from .updates_text import (
    ERROR_TEXT,
    NOTICE_CODES,
    _text,
    build_cause_text,
)


def agent_client():
    """The agent's client of the update screens: the one ``updates.agent_client`` names.

    Every screen module asks the agent through it, so a test that replaces ``updates.agent_client``
    replaces it for all of them.
    """
    from . import updates

    return updates.agent_client()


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


def manual_update(agent, digest=None):
    """The closed shape of the agent's ``manual_update`` (#775), or ``None`` for the generic text.

    Only ``container`` (#932): the agent comes from a new image or the ``agent_code`` volume.
    """
    raw = agent.get("manual_update") if isinstance(agent, dict) else None
    if isinstance(raw, dict) and raw.get("layout") == "container":
        return {"layout": "container"}
    return None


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


def _version_at_least(installed, target):
    try:
        return Version(installed) >= Version(target)
    except (InvalidVersion, TypeError):
        return False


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


AGENT_COMPONENT = "skeleton-deployment-agent"


SET_SCOPES = ("required", "all")
