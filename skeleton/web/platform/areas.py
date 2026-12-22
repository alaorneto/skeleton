"""The ten areas of the platform administration and the tabs of each area (#1277).

The trilho of ``/platform/`` shows areas, not screens: Visão geral on top, then the groups Gestão and
Operação (``design/skeleton-telas.figcraft``, board Q1). The sister screens of an area are its tabs.
Each tab carries the same guard the screen applies on the server (platform administrator or one
platform capability), so a limited platform role only sees what it can open; an area without any tab
it can open leaves the trilho, and so does a group without areas. Links never grant access: every
screen checks the guard again.

Only data and pure functions here; the views keep their own ``platform_section``, which says the
area a screen belongs to, and the URL name says which tab is the current one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

ADMIN = "admin"  # Platform administrator; any other guard is a platform capability.


@dataclass(frozen=True)
class Tab:
    label: Any
    url_name: str
    guard: str
    sections: tuple[str, ...]
    attention: str = ""  # Name of the fact that puts a point of attention on the tab.


@dataclass(frozen=True)
class Area:
    key: str
    label: Any
    icon: str
    tabs: tuple[Tab, ...]


@dataclass(frozen=True)
class Group:
    label: Any
    areas: tuple[Area, ...]


OVERVIEW = Area("overview", _("Visão geral"), "overview", (Tab(_("Visão geral"), "overview", ADMIN, ("overview",)),))
# The notices of the platform (#1305): "Avisos", so they are not taken for a person's notifications,
# right under Visão geral and open to every platform role.
NOTICES = Area(
    "notifications",
    _("Avisos"),
    "notifications",
    (Tab(_("Avisos"), "notifications", "", ("notifications",), "unread"),),
)

GROUPS: tuple[Group, ...] = (
    Group(
        _("Gestão"),
        (
            Area(
                "organizations",
                _("Organizações"),
                "organization",
                (
                    Tab(_("Organizações"), "organizations", ADMIN, ("organizations",)),
                    Tab(_("Política das novas"), "organization-policy", ADMIN, ()),
                    Tab(_("Domínios"), "domains", ADMIN, ("domains",)),
                ),
            ),
            Area(
                "identity",
                _("Identidade"),
                "identity",
                (
                    Tab(_("Usuários"), "users", ADMIN, ("users",)),
                    Tab(_("Provedores de identidade"), "identity-providers", ADMIN, ("identity-providers",)),
                    Tab(_("Pedidos de eliminação"), "privacy", ADMIN, ("privacy",)),
                ),
            ),
            Area(
                "apps",
                _("Aplicativos"),
                "apps",
                (
                    Tab(_("Instalados"), "apps", ADMIN, ("apps",)),
                    Tab(_("Pacotes"), "packages", ADMIN, ("packages",)),
                    Tab(_("Atualizações"), "updates-apps", "updates.operate", ("updates-apps",), "apps_update"),
                    Tab(_("Clientes nativos"), "native-clients", "updates.operate", ("native-clients",)),
                ),
            ),
            Area(
                "billing", _("Cobrança"), "billing", (Tab(_("Cobrança"), "billing", "billing.operate", ("billing",)),)
            ),
        ),
    ),
    Group(
        _("Operação"),
        (
            Area(
                "instance",
                _("Instância"),
                "instance_configuration",
                (
                    # From what is looked at every week to what is set once (#1483).
                    Tab(_("Atualizações do núcleo"), "updates", "updates.operate", ("updates",), "core_update"),
                    Tab(_("Jobs"), "jobs", ADMIN, ("jobs",)),
                    Tab(_("Nós"), "nodes", "inventory.read", ("nodes",)),
                    Tab(_("Aparência"), "appearance", ADMIN, ("appearance",)),
                    Tab(_("Fluxos"), "flows", ADMIN, ("flows", "flow-detail")),
                    Tab(_("Configuração"), "instance", ADMIN, ("instance",)),
                ),
            ),
            Area(
                "data",
                _("Dados"),
                "tables",
                (
                    Tab(_("Catálogo de tabelas"), "catalog", "inventory.read", ("catalog",)),
                    Tab(_("Armazenamento"), "storage", ADMIN, ("storage",)),
                    Tab(_("Auditoria global"), "audit", "audit.read", ("audit",)),
                ),
            ),
            Area(
                "integrations",
                _("Integrações"),
                "api_clients",
                (
                    Tab(_("Clientes da API"), "api-clients", ADMIN, ("api-clients",)),
                    Tab(_("Instâncias remotas"), "remote-instances", ADMIN, ("remote-instances",)),
                ),
            ),
            Area(
                "insights",
                _("Indicadores"),
                "insights",
                (Tab(_("Indicadores"), "insights", "inventory.read", ("insights",)),),
            ),
        ),
    ),
)


_TAB_ICONS = {
    "overview": "home",
    "notifications": "bell",
    "organizations": "building",
    "organization-policy": "settings",
    "domains": "globe",
    "users": "users",
    "identity-providers": "key",
    "privacy": "shield",
    "apps": "puzzle-piece",
    "packages": "cube",
    "updates-apps": "refresh",
    "native-clients": "device-phone",
    "billing": "credit-card",
    "instance": "settings",
    "updates": "arrow-up-circle",
    "nodes": "rectangle-group",
    "flows": "queue-list",
    "jobs": "queue-list",
    "appearance": "paint-brush",
    "catalog": "table",
    "storage": "database",
    "audit": "document-search",
    "api-clients": "command-line",
    "remote-instances": "server",
    "insights": "chart-bar",
}


def _allowed(tab: Tab, *, admin: bool, capabilities: Any) -> bool:
    if not tab.guard:
        return True
    if tab.guard == ADMIN:
        return admin
    return tab.guard in capabilities


_COUNT_HINTS = {
    "unread": _("há avisos não lidos"),
    "core_update": _("há atualização disponível"),
    "apps_update": _("há atualização disponível"),
}


def _attention(tab: Tab, facts: dict[str, int]) -> bool:
    return bool(tab.attention and facts.get(tab.attention))


def navigation(*, admin: bool, capabilities: Any, section: str, url_name: str, facts: dict[str, int]) -> dict[str, Any]:
    """The trilho (``groups``), the current ``area`` and its ``tabs``, all filtered by the guards.

    ``facts`` holds how much waits in each place (``unread``, ``core_update``, ``apps_update``): the
    number beside the area in the rail (#1483) and a point of attention on the tab.
    """
    from skeleton.notifications.inbox import counter_label

    def area_entry(area: Area) -> dict[str, Any] | None:
        tabs = [tab for tab in area.tabs if _allowed(tab, admin=admin, capabilities=capabilities)]
        if not tabs:
            return None
        # The tab of the URL name; on a screen under a tab (a sub-view of Atualizações), the tab of its section.
        current_tab = next((tab for tab in tabs if tab.url_name == url_name), None) or next(
            (tab for tab in tabs if section in tab.sections), None
        )
        current = current_tab is not None
        waiting = sum(int(facts.get(tab.attention) or 0) for tab in tabs if tab.attention)
        return {
            "key": area.key,
            "label": area.label,
            "icon": area.icon,
            "url": reverse(f"platform:{tabs[0].url_name}"),
            "current": current,
            "count_label": counter_label(waiting) if waiting else "",
            "count_hint": next((_COUNT_HINTS[tab.attention] for tab in tabs if _attention(tab, facts)), ""),
            "tabs": [
                {
                    "label": tab.label,
                    "url": reverse(f"platform:{tab.url_name}"),
                    "icon": _TAB_ICONS[tab.url_name],
                    "current": tab is current_tab,
                    "attention": _attention(tab, facts),
                }
                for tab in tabs
            ],
        }

    overview = area_entry(OVERVIEW)
    notices = area_entry(NOTICES)
    top = [entry for entry in (overview, notices) if entry]
    groups = []
    current_area = next((entry for entry in top if entry["current"]), None)
    for group in GROUPS:
        areas = [entry for entry in (area_entry(area) for area in group.areas) if entry]
        if areas:
            groups.append({"label": group.label, "areas": areas})
            current_area = current_area or next((entry for entry in areas if entry["current"]), None)
    group_label = ""
    if current_area:
        group_label = next((g["label"] for g in groups for a in g["areas"] if a is current_area), "")
    tabs = current_area["tabs"] if current_area and len(current_area["tabs"]) > 1 else []
    # The eyebrow of the screen (#1305): "Grupo · Área", or the group alone when the screen has the
    # name of its area (Organizações under Gestão), as the boards of the design library show it.
    eyebrow = group_label
    if current_area:
        current_tab = next((tab for tab in current_area["tabs"] if tab["current"]), None)
        if not current_tab or current_tab["label"] != current_area["label"]:
            eyebrow = f"{group_label} · {current_area['label']}" if group_label else str(current_area["label"])
    return {
        "eyebrow": eyebrow,
        "overview": overview,
        "top": top,
        "groups": groups,
        "area": current_area,
        "group_label": group_label,
        "tabs": tabs,
    }
