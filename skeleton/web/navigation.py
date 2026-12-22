"""Navigation context for the SSR shell: organization switcher and access sections.

Only presentation data is produced here. Every target view keeps enforcing its own
authorization; a link shown here never grants access.
"""

from dataclasses import dataclass, replace
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy

from skeleton.tenancy.context import current_context, memberships_for_user

from .page_editor import editor_route_names

__all__ = [
    "ACCESS_SECTIONS",
    "FLOW_TASK_ROUTES",
    "SETTINGS_AREAS",
    "SETTINGS_GROUPS",
    "SETTINGS_ROUTE_NAMES",
    "SETTINGS_SECTIONS",
    "SettingsArea",
    "SettingsItem",
    "administers",
    "app_settings_entries",
    "can_open_settings",
    "navigation_facts",
    "organization_menu",
    "organization_shell",
    "settings_current",
    "settings_home_url",
    "settings_navigation",
    "settings_rail",
]

# Administration of an organization grouped by what a person is trying to do.
# Each section is one sidebar entry; its resources become tabs on the list screens.
ACCESS_SECTIONS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    (
        "people",
        gettext_lazy("Pessoas"),
        (
            ("memberships", gettext_lazy("Membros")),
            ("invitations", gettext_lazy("Convites")),
            ("member-roles", gettext_lazy("Papéis de membros")),
        ),
    ),
    (
        "groups",
        gettext_lazy("Grupos"),
        (
            ("groups", gettext_lazy("Grupos")),
            ("group-members", gettext_lazy("Membros de grupos")),
            ("group-roles", gettext_lazy("Papéis de grupos")),
        ),
    ),
    (
        "roles",
        gettext_lazy("Papéis e permissões"),
        (
            ("roles", gettext_lazy("Papéis")),
            ("table-permissions", gettext_lazy("Permissões de tabelas")),
            ("record-grants", gettext_lazy("Acessos a um registro")),
        ),
    ),
)


@dataclass(frozen=True)
class SettingsItem:
    """One entry of the organization settings area (#621): presentation data, never a permission.

    ``gate`` decides whether the entry is shown: a capability name, ``organization_admin``,
    ``custom_domains`` (the feature on and the administrator), ``billing`` (billing on and
    ``billing.view``), ``audit`` (the administrator or the ``audit`` action on some table),
    ``member`` (any member) or ``access:<section>`` (a section of ``ACCESS_SECTIONS`` the person
    sees). ``personal`` marks a page of the person outside the organization, whose URL takes no
    ``organization_id``; it is never a tab of its area (``tab``). ``routes`` are the view names that mark the entry as the current one. ``icon`` is a
    concept of ``skeleton.web.icons.CONCEPT_ICONS``, never an icon name (#768).
    """

    url_name: str
    label: Any
    icon: str
    gate: str
    routes: tuple[str, ...] = ()
    # One line on the card of the settings hub (#780): what the person does there.
    description: Any = ""
    # A page of the person, outside the organization (no ``organization_id`` in its URL, #1029).
    personal: bool = False
    # ``False`` for a screen that is not a sister view of the area but a way out of it (#1323): a
    # page of the person or a step-by-step flow. The area's own screen links it; it is never a tab.
    tab: bool = True


@dataclass(frozen=True)
class SettingsArea:
    """One area of the settings rail (#1323): its screens are the tabs of the area.

    ``section`` is the heading the area sits under in the rail (a key of ``SETTINGS_SECTIONS``; empty
    for the areas on top, beside "Visão geral"). An app adds sections and areas of its own by its
    manifest (``runtime.administration``, #1483), never here. ``icon`` is a concept of ``CONCEPT_ICONS``. An area
    whose items are all closed to the person leaves the rail, and a section without areas too.
    """

    key: str
    label: Any
    icon: str
    section: str
    items: tuple[SettingsItem, ...]


# The headings of the settings rail (#1323, #1483), in order; what is rarely changed comes last. The
# sections that apps declare stand above "Pessoas e acesso", with "Organização" after it.
SETTINGS_SECTIONS: tuple[tuple[str, Any], ...] = (
    ("organization", gettext_lazy("Organização")),
    ("people", gettext_lazy("Pessoas e acesso")),
    ("advanced", gettext_lazy("Avançado")),
)
# Resources of ``ACCESS_SECTIONS`` reached from the list they belong to, never a tab of the area (#1483).
_ACCESS_WITHOUT_TAB = frozenset({"member-roles", "group-members", "group-roles", "table-permissions"})

# The settings area of an organization (#621) as areas with tabs (#1323), the way ``/platform/`` is
# organized (#1277): the rail shows areas, the sister screens of an area are its tabs. Only the links
# move here: every target view keeps its own authorization.
# The steps of an import belong to the same screen of the area (#1488).
_TRANSFER_ROUTES = (
    "transfer:list",
    "transfer:import-start",
    "transfer:import",
    "transfer:detail",
    "transfer:lines",
    "transfer:errors",
    "transfer:apply",
)
SETTINGS_AREAS: tuple[SettingsArea, ...] = (
    # What concerns the person themself (#1029): open to every member, so "Configuração" always shows.
    # Notifications and the account are the person's own pages, valid in every organization.
    SettingsArea(
        "personal",
        gettext_lazy("Você"),
        "account",
        "",
        (
            SettingsItem(
                "web:membership",
                gettext_lazy("Seu vínculo"),
                "join_links",
                "member",
                ("web:membership", "web:leave-organization"),
                gettext_lazy("Sua participação nesta organização e a saída dela."),
            ),
            SettingsItem(
                "notifications:preferences",
                gettext_lazy("Suas notificações"),
                "notifications",
                "member",
                description=gettext_lazy("Como os avisos chegam a você, em todas as organizações."),
                personal=True,
            ),
            SettingsItem(
                "web:profile",
                gettext_lazy("Sua conta"),
                "account",
                "member",
                description=gettext_lazy("Nome, email, senha e segurança, em todas as organizações."),
                personal=True,
            ),
        ),
    ),
    SettingsArea(
        "general",
        gettext_lazy("Geral"),
        "organization",
        "organization",
        (
            SettingsItem(
                "web:organization-settings",
                gettext_lazy("Geral"),
                "organization",
                "organization_admin",
                (
                    "web:organization-settings",
                    "web:organization-slug",
                    "web:organization-logo-update",
                    "web:organization-icon-update",
                ),
            ),
            SettingsItem(
                "web:site-domains",
                gettext_lazy("Domínios próprios"),
                "site_domains",
                "custom_domains",
                ("web:site-domains", "web:site-domain-action"),
            ),
            # The public page on the organization's own address (#623).
            SettingsItem(
                "web:organization-page-public",
                gettext_lazy("Página pública"),
                "public_page",
                "organization_admin",
                (*editor_route_names("organization-page-public", "web"), "web:organization-page-public-address"),
            ),
            # The configurable internal home (#624).
            SettingsItem(
                "web:organization-page-home",
                gettext_lazy("Página inicial"),
                "home",
                "organization_admin",
                editor_route_names("organization-page-home", "web"),
            ),
        ),
    ),
    # What the organization sends to people: notices (#785) and PDFs (#1185).
    SettingsArea(
        "communication",
        gettext_lazy("Comunicação"),
        "notifications",
        "organization",
        (
            SettingsItem(
                "notifications:organization-settings",
                gettext_lazy("Notificações"),
                "notifications",
                "notifications.manage",
                (
                    "notifications:organization-settings",
                    "notifications:organization-setting",
                    "notifications:organization-setting-text",
                    "notifications:organization-setting-text-restore",
                    "notifications:organization-setting-switch",
                ),
            ),
            SettingsItem(
                "documents:templates",
                gettext_lazy("Modelos de documento"),
                "documents",
                "documents.manage",
                (
                    "documents:templates",
                    "documents:template-create",
                    "documents:template",
                    "documents:template-duplicate",
                    "documents:template-image",
                    "documents:template-preview",
                    "documents:template-action",
                    "documents:preview",
                    "documents:preview-status",
                    "documents:preview-download",
                ),
                description=gettext_lazy("Timbre, página e textos-padrão dos documentos em PDF."),
            ),
        ),
    ),
    SettingsArea(
        "billing",
        gettext_lazy("Plano e consumo"),
        "billing",
        "organization",
        (
            # What the organization consumes of its packages (#1087); with billing off, only reading.
            SettingsItem(
                "billing-consumption",
                gettext_lazy("Consumo"),
                "insights",
                "billing.view",
                ("billing-consumption", "consumption-action"),
                description=gettext_lazy("Pacotes, usuários e espaço: franquia, uso e excedente."),
            ),
            SettingsItem(
                "billing-overview",
                gettext_lazy("Cobrança"),
                "billing",
                "billing",
                ("billing-overview", "billing-action", "billing-pay", "billing-package"),
            ),
        ),
    ),
    # The three sections of ``ACCESS_SECTIONS``: each resource the person may list becomes a tab.
    SettingsArea(
        "people",
        gettext_lazy("Pessoas"),
        "people",
        "people",
        (
            SettingsItem("web:access-list", gettext_lazy("Pessoas"), "people", "access:people"),
            SettingsItem(
                "web:join-requests",
                gettext_lazy("Solicitações"),
                "join_requests",
                "admission.decide",
                ("web:join-requests", "web:join-request-decide", "web:join-request-approve"),
            ),
            SettingsItem(
                "web:join-links",
                gettext_lazy("Links de ingresso"),
                "join_links",
                "invitations.manage",
                ("web:join-links", "web:join-link-revoke"),
            ),
            SettingsItem(
                "web:external",
                gettext_lazy("Pessoas externas"),
                "external_people",
                "external.manage",
                ("web:external", "web:external-access-revoke", "web:external-invitation-revoke"),
                tab=False,  # Who uses the portal is not a member: a link of the list of people.
            ),
        ),
    ),
    SettingsArea(
        "groups",
        gettext_lazy("Grupos"),
        "groups",
        "people",
        (SettingsItem("web:access-list", gettext_lazy("Grupos"), "groups", "access:groups"),),
    ),
    SettingsArea(
        "roles",
        gettext_lazy("Papéis e permissões"),
        "roles",
        "people",
        (SettingsItem("web:access-list", gettext_lazy("Papéis e permissões"), "roles", "access:roles"),),
    ),
    # The rules of who comes in (the policy and the verified email domains) and how people prove who
    # they are here: who must enrol MFA (#740) and the login providers.
    SettingsArea(
        "admission",
        gettext_lazy("Segurança"),
        "security",
        "people",
        (
            SettingsItem("web:admission", gettext_lazy("Entrada"), "admission", "admission.configure"),
            SettingsItem(
                "web:verified-domains",
                gettext_lazy("Domínios de e-mail"),
                "email_domains",
                "admission.configure",
                ("web:verified-domains", "web:verified-domain-action"),
            ),
            SettingsItem("web:organization-security", gettext_lazy("Dois fatores"), "security", "organization_admin"),
            SettingsItem(
                "web:identity",
                gettext_lazy("Provedores de login"),
                "identity",
                "identity.configure",
                ("web:identity", "web:identity-admission"),
            ),
        ),
    ),
    SettingsArea(
        "applications",
        gettext_lazy("Aplicativos"),
        "apps",
        "advanced",
        (
            SettingsItem(
                "application-list",
                gettext_lazy("Aplicativos"),
                "apps",
                "apps.manage",
                (
                    "application-list",
                    "application-admin",
                    "application-admin-screen",
                    "application-configuration",
                    "application-people",
                    "application-secrets",
                    "application-suite-configuration",
                ),
            ),
            SettingsItem(
                "web:organization-setup",
                gettext_lazy("Configuração inicial"),
                "configuration",
                "setup_wizard",
                ("web:organization-setup", "web:setup-team"),
                description=gettext_lazy("Passos iniciais das apps para deixar a organização pronta para uso."),
                tab=False,  # A step-by-step flow: a button of the apps screen and of the overview.
            ),
        ),
    ),
    SettingsArea(
        "flows",
        gettext_lazy("Fluxos"),
        "flows",
        "advanced",
        (
            SettingsItem(
                "flows:catalog",
                gettext_lazy("Catálogo"),
                "flows",
                "flows.manage",
                ("flows:catalog", "flows:catalog-detail", "flows:assignments"),
                description=gettext_lazy("Etapas, formulários e responsáveis dos fluxos disponíveis."),
            ),
            SettingsItem(
                "flows:drafts",
                gettext_lazy("Rascunhos"),
                "tables",
                "flows.manage",
                ("flows:drafts", "flows:draft", "flows:editor", "flows:new"),
                description=gettext_lazy("Criar, editar e publicar fluxos da organização."),
            ),
            SettingsItem(
                "flows:operations",
                gettext_lazy("Operação"),
                "configuration",
                "flows.manage",
                ("flows:operations",),
                description=gettext_lazy("Processos com falha e tarefas sem responsável ou em atraso."),
            ),
            SettingsItem(
                "flows:absences",
                gettext_lazy("Ausências"),
                "people",
                "flows.manage",
                ("flows:absences",),
                description=gettext_lazy("Quem substitui cada pessoa e em qual período."),
            ),
        ),
    ),
    SettingsArea(
        "data",
        gettext_lazy("Dados e histórico"),
        "tables",
        "advanced",
        (
            # Every member may open both by their address; the area is for whom looks after the data.
            SettingsItem("web:catalog", gettext_lazy("Registros"), "tables", "audit"),
            SettingsItem(
                "transfer:list",
                gettext_lazy("Importações e exportações"),
                "transfers",
                "audit",
                _TRANSFER_ROUTES,
                gettext_lazy("Arquivos que você pediu e o andamento de cada um."),
            ),
            SettingsItem("web:audit", gettext_lazy("Auditoria"), "audit", "audit"),
        ),
    ),
    SettingsArea(
        "integrations",
        gettext_lazy("Integrações"),
        "webhooks",
        "advanced",
        (
            SettingsItem(
                "integrations:webhooks",
                gettext_lazy("Webhooks"),
                "webhooks",
                "integrations.manage",
                (
                    "integrations:webhooks",
                    "integrations:webhook-create",
                    "integrations:webhook",
                    "integrations:webhook-rotate",
                    "integrations:webhook-delete",
                    "integrations:webhook-deliveries",
                    "integrations:webhook-delivery-resend",
                    "integrations:webhook-ping",
                ),
            ),
            SettingsItem(
                "integrations:service-accounts",
                gettext_lazy("Contas de serviço"),
                "service_accounts",
                "integrations.manage",
                (
                    "integrations:service-accounts",
                    "integrations:service-account",
                    "integrations:service-account-deactivate",
                    "integrations:service-token-revoke",
                ),
            ),
        ),
    ),
)


# What each entry of the settings hub is for, by the concept of its icon (#780).
_SETTINGS_DESCRIPTIONS = {
    "organization": gettext_lazy("Nome, idioma, fuso horário, marca e expediente."),
    "site_domains": gettext_lazy("Endereços próprios da organização, comprovados por DNS."),
    "public_page": gettext_lazy("O que quem não entrou vê no endereço da organização."),
    "home": gettext_lazy("O que os membros veem ao abrir a organização."),
    "notifications": gettext_lazy("Quais avisos a organização envia e como cada um é escrito."),
    "people": gettext_lazy("Membros, convites e os papéis de cada pessoa."),
    "groups": gettext_lazy("Grupos de pessoas e os papéis de cada grupo."),
    "roles": gettext_lazy("Papéis, permissões nas tabelas e concessões de registros."),
    "security": gettext_lazy("Quem precisa usar a autenticação em dois fatores."),
    "external_people": gettext_lazy("Quem acessa o portal sem ser membro."),
    "join_requests": gettext_lazy("Pedidos de entrada à espera de decisão."),
    "join_links": gettext_lazy("Links que deixam alguém entrar com um papel."),
    "admission": gettext_lazy("Como novas pessoas podem entrar na organização."),
    "email_domains": gettext_lazy("Domínios de email cujas pessoas podem entrar direto."),
    "identity": gettext_lazy("Provedores de login da organização."),
    "apps": gettext_lazy("Apps ativas e a configuração de cada uma."),
    "webhooks": gettext_lazy("Endereços que recebem os eventos da organização."),
    "service_accounts": gettext_lazy("Contas usadas por integrações, com tokens de API."),
    "flows": gettext_lazy("Processos que a organização define sem código."),
    "tables": gettext_lazy("As tabelas que você pode consultar."),
    "audit": gettext_lazy("O que mudou nos registros, por quem e quando."),
    "billing": gettext_lazy("Faturas, pagamento, descontos e dados de cobrança."),
}
SETTINGS_AREAS = tuple(
    replace(
        area,
        items=tuple(
            replace(item, description=item.description or _SETTINGS_DESCRIPTIONS.get(item.icon, ""))
            for item in area.items
        ),
    )
    for area in SETTINGS_AREAS
)
# The same table by area, as ``(key, label, items)``: the shape the settings area had before the
# areas (#621), kept for whoever reads the items of every group.
SETTINGS_GROUPS: tuple[tuple[str, Any, tuple[SettingsItem, ...]], ...] = tuple(
    (area.key, area.label, area.items) for area in SETTINGS_AREAS
)
# Routes whose screens show the settings menu in the sidebar: the items above, their sub-routes
# and the hub. Record screens (web:records, web:record...) keep the functional menu: apps link there.
SETTINGS_ROUTE_NAMES: frozenset[str] = frozenset(
    {
        "web:organization-admin",
        "web:access-create",
        "web:access-edit",
        "web:access-delete",
        "web:invitation-resend",
        "web:member-copy",
        "web:member-tasks",
        "web:group-people",
        *(item.url_name for _, _, items in SETTINGS_GROUPS for item in items),
        *(route for _, _, items in SETTINGS_GROUPS for item in items for route in item.routes),
    }
)


# Screens of the settings area that also serve whom does not administer: they keep the organization's
# menu, unless the area is open to the person (#1483).
_SHARED_ROUTES = frozenset({"web:catalog", *_TRANSFER_ROUTES})


def _gate_open(gate: str, facts: dict[str, Any]) -> bool:
    if gate == "member":
        return True
    if gate == "organization_admin":
        return facts["is_admin"]
    if gate == "custom_domains":
        return facts["is_admin"] and facts["custom_domains"]
    if gate == "billing":
        return facts["billing"] and "billing.view" in facts["capabilities"]
    if gate == "audit":
        return facts["is_admin"] or any(action == "audit" for _, action in facts["table_permissions"])
    if gate == "setup_wizard":
        return "apps.manage" in facts["capabilities"] and facts["setup_wizard"]
    if gate.startswith("access:"):
        return gate.removeprefix("access:") in facts["access_sections"]
    return gate in facts["capabilities"]


def settings_navigation(
    organization_id: Any,
    *,
    view_name: str,
    capabilities: frozenset[str],
    is_admin: bool,
    table_permissions: frozenset[tuple[str, str]],
    access_sections: list[dict[str, Any]],
    app_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The areas of the settings area with only the tabs this person sees (no query of its own).

    Each area (#1323) is ``{id, label, icon, icon_svg, section, section_label, url, current, items}``:
    ``items`` are its screens, each ``{label, icon, description, url, current, tab}`` (``tab`` false for
    a way out of the area: a page of the person, a step-by-step flow, a list reached from another);
    ``url`` is the first tab the person may open and ``current`` says the screen belongs to the area. An
    item of ``access:<section>`` becomes one entry per resource of that section the person may list.
    An area without tabs is left out.

    ``app_entries`` (``app_settings_entries``) that name an area an effective app declares become the
    tabs of that area (#1483), whatever app each one comes from. The others are the last groups
    (#1058), with ``list`` set: one per installed suite with entries (#1141) and then "Apps". Whoever
    has the "Aplicativos" area finds them there and in the overview, so ``rail`` is false and the
    screen marks that area; whoever has not keeps them as links of the rail.
    """
    from skeleton.system.setup_wizard import all_setup_steps, effective_setup_steps
    from skeleton.tenancy.site_domains import custom_domains_enabled

    has_setup_wizard = bool(
        all_setup_steps() and current_context().organization_id is not None and effective_setup_steps()
    )
    facts = {
        "capabilities": capabilities,
        "is_admin": is_admin,
        "table_permissions": table_permissions,
        "access_sections": {section["id"]: section for section in access_sections},
        "custom_domains": custom_domains_enabled(),
        "billing": bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)),
        "setup_wizard": has_setup_wizard,
    }
    section_labels = dict(SETTINGS_SECTIONS)
    groups: list[dict[str, Any]] = []
    for area in SETTINGS_AREAS:
        entries = _area_entries(area, organization_id, view_name, facts)
        if entries:
            groups.append(
                _area_group(
                    area.key, area.label, area.icon, area.section, section_labels.get(area.section, ""), entries
                )
            )
    own_sections, own_areas, loose = _app_areas(app_entries or [])
    if any(entry["current"] for entry in app_entries or []):
        for group in groups:  # The apps panel also claims the screen's route: one mark only.
            group["current"] = False
            for entry in group["items"]:
                entry["current"] = False
    rank = {"": 0}
    order = (*own_sections, *(("people", "organization", "advanced") if own_sections else section_labels))
    rank.update((name, position) for position, name in enumerate(order, start=1))
    groups = sorted([*groups, *own_areas], key=lambda group: rank[group["section"]])
    in_applications = next((group for group in groups if group["id"] == "applications"), None)
    if in_applications is not None and any(entry["current"] for entry in loose):
        in_applications["current"] = True
    return [*groups, *_loose_groups(loose, rail=in_applications is None)]


def _area_entries(
    area: SettingsArea, organization_id: Any, view_name: str, facts: dict[str, Any]
) -> list[dict[str, Any]]:
    """The screens of one core area whose gate the person passes."""
    in_area = view_name in SETTINGS_ROUTE_NAMES
    entries: list[dict[str, Any]] = []
    for item in area.items:
        if not _gate_open(item.gate, facts):
            continue
        if item.gate.startswith("access:"):
            # One entry per resource of the section (Membros, Convites...), already filtered.
            section = facts["access_sections"][item.gate.removeprefix("access:")]
            entries.extend(
                {
                    "label": tab["label"],
                    "icon": item.icon,
                    "description": item.description,
                    "url": tab["url"],
                    "current": bool(tab["current"]) and in_area,
                    "tab": tab["resource"] not in _ACCESS_WITHOUT_TAB,
                }
                for tab in section["tabs"]
            )
            continue
        if item.personal:
            url, current = reverse(item.url_name), False
        else:
            url = reverse(item.url_name, kwargs={"organization_id": organization_id})
            current = view_name in (item.routes or (item.url_name,))
        entries.append(
            {
                "label": item.label,
                "icon": item.icon,
                "description": item.description,
                "url": url,
                "current": current,
                # A page of the person or a flow: a link of the area's own screen, never a tab.
                "tab": item.tab and not item.personal,
            }
        )
    return entries


def _area_group(
    key: str,
    label: Any,
    icon: str,
    section: str,
    section_label: Any,
    entries: list[dict[str, Any]],
    *,
    icon_svg: Any = "",
) -> dict[str, Any]:
    inside = [entry for entry in entries if entry["tab"]] or entries
    return {
        "id": key,
        "label": label,
        "icon": icon,
        "icon_svg": icon_svg,
        "section": section,
        "section_label": section_label,
        "url": inside[0]["url"],
        "current": any(entry["current"] for entry in entries),
        "items": entries,
    }


def _app_areas(
    app_entries: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """``(section names, area groups, loose entries)`` of the app screens (#1483).

    A screen names its area by text only, so an area that no effective app declares leaves the
    screen loose, as before. Tabs follow the ``order`` of each screen, whatever app it comes from.
    """
    if not any(entry.get("settings_area") for entry in app_entries):
        return [], [], app_entries
    from skeleton.system.administration import effective_settings_areas
    from skeleton.system.app_icons import entry_icon

    sections, areas = effective_settings_areas()
    loose = [entry for entry in app_entries if entry.get("settings_area") not in areas]
    groups = []
    for name, (manifest, area) in areas.items():
        tabs = [entry for entry in app_entries if entry.get("settings_area") == name]
        if not tabs:
            continue
        tabs.sort(key=lambda entry: entry["order"])
        icon = entry_icon(manifest, area)
        groups.append(
            _area_group(
                name.replace(".", "-"),
                area.label,
                icon.concept,
                area.section,
                sections[area.section][1].label,
                [{**entry, "tab": True} for entry in tabs],
                icon_svg=icon.markup,
            )
        )
        if area.description and len(tabs) == 1:
            groups[-1]["items"][0]["description"] = area.description
    used = {group["section"] for group in groups}
    return [name for name in sections if name in used], groups, loose


def _loose_groups(entries: list[dict[str, Any]], *, rail: bool) -> list[dict[str, Any]]:
    """The app screens outside every area: one group per suite with entries, then "Apps"."""
    if not entries:
        return []
    from skeleton.system.suites import group_by_suite

    groups: list[dict[str, Any]] = []
    for group in group_by_suite(entries):
        suite = group["suite"]
        if suite is not None:
            identity = "suite-" + suite["suite_id"].replace(".", "-")
            label, icon_svg = suite["name"], suite["icon_svg"]
        elif group["entries"]:
            identity, label, icon_svg = "apps", gettext_lazy("Apps"), ""
        else:
            continue
        groups.append(
            {
                "id": identity,
                "label": label,
                "icon_svg": icon_svg,
                "items": group["entries"],
                "list": True,
                "rail": rail,
            }
        )
    return groups


def administers(groups: list[dict[str, Any]]) -> bool:
    """Whether the person has something to configure besides what is their own (#1483).

    Whoever has not sees only "Você" in the settings area, without the overview.
    """
    return any(group.get("list") or group["section"] for group in groups)


def settings_home_url(organization_id: Any, groups: list[dict[str, Any]]) -> str:
    """Where "Configuração" leads: the overview, or the person's own membership for a plain member."""
    name = "web:organization-admin" if administers(groups) else "web:membership"
    return reverse(name, kwargs={"organization_id": organization_id})


def settings_rail(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rail of the settings area (#1323) from ``settings_navigation``: headings with their links.

    One ``{id, label, icon_svg, entries}`` per heading, in order: the areas on top (no label), the
    sections with some area, then one heading per group of loose app screens shown in the rail.
    An entry is ``{label, icon, icon_svg, url, current}``: an area links its first tab; a screen of
    an app links itself.
    """
    rail: list[dict[str, Any]] = []
    by_section: dict[str, dict[str, Any]] = {}
    for group in groups:
        if group.get("list"):
            if group["rail"]:
                rail.append(
                    {
                        "id": group["id"],
                        "label": group["label"],
                        "icon_svg": group.get("icon_svg", ""),
                        "entries": group["items"],
                    }
                )
            continue
        heading = by_section.get(group["section"])
        if heading is None:
            heading = {
                "id": group["section"].replace(".", "-") or "top",
                "label": group["section_label"],
                "icon_svg": "",
                "entries": [],
            }
            by_section[group["section"]] = heading
            rail.append(heading)
        heading["entries"].append(
            {
                "label": group["label"],
                "icon": group["icon"],
                "icon_svg": group["icon_svg"],
                "url": group["url"],
                "current": group["current"],
            }
        )
    return rail


def settings_current(groups: list[dict[str, Any]]) -> dict[str, Any]:
    """Where the screen is in the settings area (#1323): ``{area, tabs, links, eyebrow}``.

    ``tabs`` are the sister screens of the current area, when it has more than one inside the
    organization; ``links`` are the ways out of it (a page of the person, a step-by-step flow), which
    the area's own screen shows as links, never as tabs.
    ``eyebrow`` says the place the way the rail does, "Seção · Área", or the section alone when the
    screen has the name of its area. Outside the areas (the overview, a screen of an app) all empty.
    """
    area = next((group for group in groups if group.get("current") and not group.get("list")), None)
    if area is None:
        return {"area": None, "tabs": [], "links": [], "eyebrow": ""}
    tabs = [entry for entry in area["items"] if entry["tab"]]
    tab = next((entry for entry in tabs if entry["current"]), None)
    section = area["section_label"] or gettext("Configuração")
    named_after_area = tab is not None and str(tab["label"]) == str(area["label"])
    eyebrow = section if named_after_area else f"{section} · {area['label']}"
    links = [entry for entry in area["items"] if not entry["tab"]]
    return {"area": area, "tabs": tabs if len(tabs) > 1 else [], "links": links, "eyebrow": eyebrow}


def app_settings_entries(
    organization_id: Any,
    *,
    capabilities: frozenset[str],
    path: str,
    view_name: str = "",
    table_permissions: frozenset[tuple[str, str]] = frozenset(),
) -> list[dict[str, Any]]:
    """The app screens of the settings area (#1058, #1103): organization screens of effective apps.

    Each screen uses its own visibility gate (``apps.manage`` by default, or the capability /
    table permission declared on the screen); every target route still revalidates on the server.
    A screen is marked current on its own route, on any sub-route declared in ``routes``, or on
    any path under its URL prefix. Each entry carries its ``app_label``; a suite that is on and
    declares configuration adds its "Configurações da suíte" page for ``apps.manage`` (#1141),
    with ``suite_id`` instead.
    """
    from django.http import Http404
    from django.urls import NoReverseMatch

    from skeleton.system.administration import effective_organization_screens, screen_gate_open, tenant_screen_url
    from skeleton.system.app_icons import EntryIcon, entry_icon, icons_shared_between_apps

    screens = [
        (manifest, screen)
        for manifest, screen in effective_organization_screens()
        if screen_gate_open(screen, capabilities=capabilities, table_permissions=table_permissions)
    ]
    suites = _configurable_suites(capabilities)
    if not screens and not suites:
        return []
    shared = icons_shared_between_apps() if screens else {}
    entries = []
    matches: list[tuple[tuple[int, int], int]] = []
    for suite in suites:
        url = reverse(
            "application-suite-configuration",
            kwargs={"organization_id": organization_id, "suite_id": suite["suite_id"]},
        )
        if view_name == "application-suite-configuration" and path == url:
            matches.append(((2, len(url)), len(entries)))
        entries.append(
            {
                "label": gettext_lazy("Configurações da suíte"),
                "icon": "configuration",
                "icon_svg": "",
                "description": suite["name"],
                "url": url,
                "current": False,
                "order": 0,
                "settings_area": None,
                "suite_id": suite["suite_id"],
            }
        )
    for manifest, screen in screens:
        try:
            url = tenant_screen_url(manifest, screen, organization_id)
        except (Http404, NoReverseMatch):
            continue  # A custom URL outside the app's own routes is never linked (E013 reports it).
        icon = entry_icon(manifest, manifest.navigation[0], shared=shared) if manifest.navigation else EntryIcon()
        idx = len(entries)
        entries.append(
            {
                "label": screen.label,
                "icon": icon.concept,
                "icon_svg": icon.markup,
                "description": manifest.label,
                "url": url,
                "current": False,
                "order": screen.order,
                "settings_area": screen.settings_area,  # The area it is a tab of, by name (#1483).
                "app_label": manifest.app_label,
            }
        )
        prefix = url if url.endswith("/") else url + "/"
        if view_name and (view_name == screen.url_name or view_name in screen.routes):
            matches.append(((2, len(url)), idx))
        elif path == url or path.startswith(prefix):
            matches.append(((1, len(url)), idx))
    if matches:
        _, best = max(matches)
        entries[best]["current"] = True
    return entries


def _configurable_suites(capabilities: frozenset[str]) -> list[dict[str, Any]]:
    """Installed suites that are on in the organization and declare configuration (#1141), for ``apps.manage``."""
    from skeleton.system.app_registry import all_suites

    if "apps.manage" not in capabilities:
        return []
    declared = {suite.suite_id for suite in all_suites() if suite.configuration_fields}
    if not declared:
        return []  # No query without a suite that has something to configure.
    from skeleton.system.suites import suite_states

    return [state for state in suite_states() if state["suite_id"] in declared and state["enabled"]]


def settings_navigation_for(request: HttpRequest, organization_id: Any) -> list[dict[str, Any]]:
    """``settings_navigation`` for the person of ``request`` in the context organization (the hub)."""
    user = request.user
    facts = navigation_facts(request, user, organization_id)
    match = getattr(request, "resolver_match", None)
    resource = match.kwargs.get("resource") if match is not None else None
    view_name = match.view_name if match is not None else ""
    access = _access_navigation(organization_id, resource, facts["capabilities"])
    return settings_navigation(
        organization_id,
        view_name=view_name,
        capabilities=facts["capabilities"],
        is_admin=facts["is_admin"],
        table_permissions=facts["table_permissions"],
        access_sections=access["access_sections"],
        app_entries=app_settings_entries(
            organization_id,
            capabilities=facts["capabilities"],
            path=request.path,
            view_name=view_name,
            table_permissions=facts["table_permissions"],
        ),
    )


def can_open_settings(groups: list[dict[str, Any]]) -> bool:
    """Whether the gear shows: some entry; every member has the personal ones (#1029)."""
    return any(group["items"] for group in groups)


# The person's own work in the flows: the screens of the menu entry "Tarefas" (#1483).
FLOW_TASK_ROUTES = frozenset({"flows:tasks", "flows:task", "flows:instances", "flows:instance"})


def organization_menu(
    request: HttpRequest, organization_id: Any, entries: list[dict[str, Any]], *, tasks_open: int = 0
) -> dict[str, Any]:
    """The organization's rail (#1483): ``{top, groups}``, each entry with the ``count_label`` of its pending work.

    Called when the rail is drawn, so a page fragment never pays for the numbers. ``entries`` are the
    person's app entries (``application_navigation``); their numbers come from the callables the apps
    registered (``skeleton.system.navigation_counts``), in the request's tenant context and together
    inside one time budget. ``SKELETON_NAVIGATION_TASKS`` off leaves "Tarefas" only in the header.
    """
    from skeleton.notifications.inbox import counter_label
    from skeleton.system.applications import rail_groups
    from skeleton.system.navigation_counts import navigation_counts

    match = getattr(request, "resolver_match", None)
    counts = navigation_counts([entry["url_name"] for entry in entries], actor=request.user)
    shown = [
        {**entry, "count_label": _count_label(counts.get(entry["url_name"], 0), counter_label)} for entry in entries
    ]
    tasks = None
    if getattr(settings, "SKELETON_NAVIGATION_TASKS", True):
        tasks = {
            "label": gettext("Tarefas"),
            "url": reverse("flows:tasks", kwargs={"organization_id": organization_id}),
            "concept": "tasks",
            "icon_svg": "",
            "current": getattr(match, "view_name", "") in FLOW_TASK_ROUTES,
            "count_label": _count_label(tasks_open, counter_label),
        }
    top, groups = rail_groups(shown, tasks=tasks)
    return {"top": top, "groups": groups}


def _count_label(count: int, label: Any) -> str:
    return label(count) if count else ""


def _access_navigation(organization_id: Any, resource: str | None, capabilities: frozenset[str]) -> dict[str, Any]:
    from skeleton.access.capabilities import RESOURCE_VIEW_CAPABILITIES

    sections = []
    current = None
    for section_id, label, resources in ACCESS_SECTIONS:
        tabs = [
            {
                "resource": name,
                "label": tab_label,
                "url": reverse("web:access-list", kwargs={"organization_id": organization_id, "resource": name}),
                "current": name == resource,
            }
            for name, tab_label in resources
            if RESOURCE_VIEW_CAPABILITIES[name] in capabilities
        ]
        if not tabs:
            continue  # A delegated manager sees only the sections of their capabilities.
        active = any(tab["current"] for tab in tabs)
        entry = {"id": section_id, "label": label, "url": tabs[0]["url"], "tabs": tabs, "current": active}
        if active:
            current = entry
        sections.append(entry)
    return {"access_sections": sections, "access_section": current}


def organization_shell(request: HttpRequest) -> dict[str, Any]:
    """The shell of every page, rendered in the person's colour scheme (#665)."""
    from .color_scheme import resolve, with_scheme

    scheme = getattr(request, "color_scheme", None)
    if scheme is None:  # Rendered without the middleware (a test client view, a bare request).
        scheme = resolve(request)
    shell = _organization_shell(request)
    shell["color_scheme"] = scheme
    if scheme:
        from skeleton.appearance.color_scheme import force_color_scheme

        brand = dict(shell["instance_brand"])
        brand["theme_url"] = with_scheme(brand["theme_url"], scheme)
        shell["instance_brand"] = brand
        organization_brand = shell.get("organization_brand")
        if organization_brand and organization_brand.get("css"):
            shell["organization_brand"] = {
                **organization_brand,
                "css": force_color_scheme(organization_brand["css"], scheme),
            }
    return shell


def _organization_shell(request: HttpRequest) -> dict[str, Any]:
    from skeleton.appearance.snapshot import current_appearance

    from .instance_brand import instance_brand, is_safe_path

    site = getattr(request, "organization_site", None)  # Set by OrganizationSiteMiddleware (#482).
    # The brand of the instance (#598), under the organization's own brand on its screens.
    brand = instance_brand(current_appearance(), safe=is_safe_path(request.path))
    shell: dict[str, Any] = {
        "site_mode": site is not None,
        "organization_site": site,  # Not "site": allauth views pass their own "site" (RequestSite).
        "instance_brand": brand,
        # The suffix of every page title (#484): the organization on its own address, else the product.
        "site_name": site.name if site is not None else (brand["name"] or "Skeleton"),
        # The favicon (#485): the site's public icon on its host; inside /o/<org>/ the members' icon.
        "organization_icon_url": reverse("web:site-icon") + f"?v={site.icon_key[-12:]}"
        if site is not None and site.icon_key
        else "",
    }
    if site is not None and current_context().organization_id is None:
        # Before login or outside the tenant context: the brand the administrator published (#484).
        shell["organization_brand"] = _site_brand(site)
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return shell
    context = current_context()
    if context.external and context.organization_id is not None:
        # The portal (#533): only the organization's brand, never member navigation or counters.
        shell["organization_brand"] = _brand(context.organization_id, site)
        shell["portal_organization_id"] = context.organization_id
        return shell
    shell.update(_signed_in_shell(request, user, site))
    return shell


def _signed_in_shell(request: HttpRequest, user: Any, site: Any) -> dict[str, Any]:
    # On an organization host the memberships (and so the counters) are only that organization's (#483).
    memberships = memberships_for_user(user)
    from skeleton.common.db import count_together
    from skeleton.flows.inbox import open_task_queryset
    from skeleton.notifications import platform as platform_inbox
    from skeleton.notifications.inbox import counter_label, unread_queryset

    organization_ids = [item["organization_id"] for item in memberships]
    here = current_context().organization_id
    # The header's counters in one statement (#1168); own tasks of every organization (#409).
    unread, tasks, platform_unread, tasks_here = count_together(
        unread_queryset(user, organization_ids=organization_ids),
        open_task_queryset(user, organization_ids=organization_ids),
        platform_inbox.unread_queryset(user),
        open_task_queryset(user, organization_ids=[here]) if here is not None else None,
    )
    request._skeleton_platform_unread = platform_unread  # Read by the platform_notifications processor.
    values: dict[str, Any] = {
        "organization_memberships": memberships,
        "notifications_unread": unread,
        "notifications_label": counter_label(unread),
        "flow_tasks_open": tasks,
        "flow_tasks_label": counter_label(tasks),
        "flow_tasks_here": tasks_here,  # The number beside "Tarefas" in the organization's rail (#1483).
        "header_shortcuts": [],
        "user_menu_shortcuts": [],
    }
    organization_id = current_context().organization_id
    if organization_id is None:
        values["help_url"] = _account_help_url(request, user, organization_ids)
        return values
    from .slots import shell_shortcuts

    values["header_shortcuts"] = shell_shortcuts(request, "skeleton.header", organization_id)
    values["user_menu_shortcuts"] = shell_shortcuts(request, "skeleton.user_menu", organization_id)
    values["help_url"] = organization_help_url(request, organization_id)
    values["current_organization"] = next(
        (item for item in memberships if item["organization_id"] == organization_id),
        {"organization_id": organization_id, "organization_name": None},
    )
    match = getattr(request, "resolver_match", None)
    resource = match.kwargs.get("resource") if match is not None else None
    view_name = match.view_name if match is not None else ""
    facts = navigation_facts(request, user, organization_id)
    capabilities = facts["capabilities"]
    values.update(_access_navigation(organization_id, resource, capabilities))
    values["admission_links"] = _admission_links(organization_id, capabilities, request.path)
    # The settings area (#621, #1103): the gear for whom sees some entry, and the settings menu on its routes
    # as well as on any app configuration screen (and its sub-routes).
    app_entries = app_settings_entries(
        organization_id,
        capabilities=capabilities,
        path=request.path,
        view_name=view_name,
        table_permissions=facts["table_permissions"],
    )
    groups = settings_navigation(
        organization_id,
        view_name=view_name,
        capabilities=capabilities,
        is_admin=facts["is_admin"],
        table_permissions=facts["table_permissions"],
        access_sections=values["access_sections"],
        app_entries=app_entries,
    )
    values["settings_navigation"] = groups
    values["settings_rail"] = settings_rail(groups)
    values["settings_current"] = settings_current(groups)
    values["can_open_settings"] = can_open_settings(groups)
    values["administers_organization"] = administers(groups)
    values["settings_home_url"] = settings_home_url(organization_id, groups)
    values["settings_area"] = (
        view_name in SETTINGS_ROUTE_NAMES - _SHARED_ROUTES
        or any(group.get("current") for group in groups)
        or any(entry["current"] for entry in app_entries)
    )
    values["organization_brand"] = _brand(organization_id, site)
    from skeleton.records.search import global_search_declared

    # No query: whether any registered table opted in or any search provider (#1245) is registered whose
    # gate this person passes, by what the shell already read.
    if global_search_declared(capabilities=capabilities, table_permissions=facts["table_permissions"]):
        values["global_search_url"] = reverse("web:search", kwargs={"organization_id": organization_id})
        values["global_search_palette_url"] = reverse("web:search-palette", kwargs={"organization_id": organization_id})
        values["global_search_palette_recent_url"] = reverse(
            "web:search-palette-recent", kwargs={"organization_id": organization_id}
        )
    if site is None:
        icon = values["organization_brand"].get("icon_key", "")
        if icon:
            values["organization_icon_url"] = (
                reverse("web:organization-icon", kwargs={"organization_id": organization_id}) + f"?v={icon[-12:]}"
            )
    return values


def organization_help_url(request: HttpRequest, organization_id: Any) -> str:
    """The header's Ajuda button inside an organization (#1278): only where the help center is effective."""
    from skeleton.system.help import help_center

    from .help import center_effective, help_link

    center = help_center()
    if center is None or not center_effective(center):
        return ""
    return help_link(request, organization_id=organization_id)


def _platform_help_url(request: HttpRequest, user: Any, center: Any) -> str:
    """A center with only ``platform_urls`` keeps its button on the platform's pages, as before #1328."""
    from skeleton.accounts.platform import is_platform_admin, platform_capabilities

    from .help import help_link

    if not center.platform_urls or not request.path.startswith("/platform/"):
        return ""
    if not (is_platform_admin(user) or platform_capabilities(user)):
        return ""
    return help_link(request, platform=True)


def _account_help_url(request: HttpRequest, user: Any, organization_ids: list[Any]) -> str:
    """Outside an organization (account, list of organizations, platform): ``/help/`` (#1328).

    Only when the person has some article to read: the help scope she copies from her
    organizations and her platform role (``skeleton.system.help.person_help_catalog``).
    """
    from skeleton.system.help import help_center, person_help_catalog

    from .help import help_link

    center = help_center()
    if center is None:
        return ""
    if not center.account_urls:
        return _platform_help_url(request, user, center)
    if not person_help_catalog(user, organization_ids=organization_ids).articles:
        return ""
    return help_link(request)


def navigation_facts(request: HttpRequest, user: Any, organization_id: Any) -> dict[str, Any]:
    """Capabilities, administrator and table permissions of the person in this organization.

    The processor ``skeleton.system.applications.application_navigation`` runs first in the same
    render and leaves what it read on the request (``skeleton_navigation_facts``), for the same
    person and organization: the shell reuses it instead of asking the database again.
    """
    facts = getattr(request, "skeleton_navigation_facts", None)
    if facts is not None and facts.get("user_id") == user.pk and facts.get("organization_id") == organization_id:
        return facts
    from skeleton.access.capabilities import capabilities_for
    from skeleton.access.policies import is_organization_admin, table_permissions

    return {
        "capabilities": capabilities_for(user),
        "is_admin": is_organization_admin(user),
        "table_permissions": table_permissions(user),
    }


def _admission_links(organization_id: Any, capabilities: frozenset[str], path: str) -> list[dict[str, Any]]:
    """Join requests (#26) for deciders and the admission policy for who configures it."""
    links = []
    for capability, name, label in (
        ("admission.decide", "web:join-requests", gettext("Solicitações")),
        ("invitations.manage", "web:join-links", gettext("Links de ingresso")),
        ("admission.configure", "web:admission", gettext("Entrada de novas pessoas")),
        ("admission.configure", "web:verified-domains", gettext("Domínios de e-mail")),
        ("identity.configure", "web:identity", gettext("Provedores de login")),
        ("external.manage", "web:external", gettext("Pessoas externas")),
    ):
        if capability in capabilities:
            url = reverse(name, kwargs={"organization_id": organization_id})
            links.append({"label": label, "url": url, "current": path == url})
    return links


def _brand(organization_id: Any, site: Any = None) -> dict[str, Any]:
    """Presentation of the current organization's brand (#168); CSS only from validated hex."""
    from skeleton.tenancy.branding import palette
    from skeleton.tenancy.organization_settings import current_settings

    record = current_settings()
    if record is None:
        return {}
    tokens = palette(record.brand_color)
    logo_url = ""
    if record.logo_key:
        if site is not None and site.organization_id == organization_id and site.logo_key == record.logo_key:
            logo_url = _site_logo_url(site)  # One public, cacheable URL on the organization's own host (#484).
        else:
            logo_url = reverse("web:organization-logo", kwargs={"organization_id": organization_id})
    return {
        "display_name": record.display_name,
        "css": tokens.css() if tokens else "",
        "color": tokens.brand if tokens else "",
        "logo_url": logo_url,
        "icon_key": record.icon_key,
    }


def _site_logo_url(site: Any) -> str:
    return reverse("web:site-logo") + f"?v={site.logo_key[-12:]}"


def _site_brand(site: Any) -> dict[str, Any]:
    """The published brand of the organization host, read from the site index (no tenant context needed)."""
    from skeleton.tenancy.branding import palette

    tokens = palette(site.brand_color)
    return {
        "display_name": site.name,
        "css": tokens.css() if tokens else "",
        "color": tokens.brand if tokens else "",
        "logo_url": _site_logo_url(site) if site.logo_key else "",
    }
