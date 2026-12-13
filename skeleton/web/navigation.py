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
    "SETTINGS_GROUPS",
    "SETTINGS_ROUTE_NAMES",
    "SettingsItem",
    "app_settings_entries",
    "can_open_settings",
    "organization_shell",
    "settings_navigation",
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
            ("record-grants", gettext_lazy("Concessões de registros")),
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
    ``organization_id``. ``routes`` are the view names that mark the entry as the current one. ``icon`` is a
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


# The settings area of an organization, grouped by what a person is trying to do (#621). Only the
# links move here: every target view keeps its own authorization.
SETTINGS_GROUPS: tuple[tuple[str, Any, tuple[SettingsItem, ...]], ...] = (
    # What concerns the person themself (#1029): open to every member, so the gear always shows.
    # Notifications and the account are the person's own pages, valid in every organization.
    (
        "personal",
        gettext_lazy("Você"),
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
    (
        "organization",
        gettext_lazy("Organização"),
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
                "web:organization-setup",
                gettext_lazy("Assistente de configuração"),
                "configuration",
                "setup_wizard",
                ("web:organization-setup",),
                description=gettext_lazy("Passos iniciais das apps para deixar a organização pronta para uso."),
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
                editor_route_names("organization-page-public", "web"),
            ),
            # The configurable internal home (#624).
            SettingsItem(
                "web:organization-page-home",
                gettext_lazy("Página inicial"),
                "home",
                "organization_admin",
                editor_route_names("organization-page-home", "web"),
            ),
            # Which notices the organization sends and how they are written (#785).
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
            # Letterhead, page and default texts of the organization's PDFs (#1185).
            SettingsItem(
                "documents:templates",
                gettext_lazy("Templates de documento"),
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
    (
        "people",
        gettext_lazy("Pessoas e acesso"),
        (
            SettingsItem("web:access-list", gettext_lazy("Pessoas"), "people", "access:people"),
            SettingsItem("web:access-list", gettext_lazy("Grupos"), "groups", "access:groups"),
            SettingsItem("web:access-list", gettext_lazy("Papéis e permissões"), "roles", "access:roles"),
            # Who must enrol MFA here (#740).
            SettingsItem("web:organization-security", gettext_lazy("Segurança"), "security", "organization_admin"),
            SettingsItem(
                "web:external",
                gettext_lazy("Pessoas externas"),
                "external_people",
                "external.manage",
                ("web:external", "web:external-access-revoke", "web:external-invitation-revoke"),
            ),
        ),
    ),
    (
        "admission",
        gettext_lazy("Admissão"),
        (
            SettingsItem(
                "web:join-requests",
                gettext_lazy("Solicitações"),
                "join_requests",
                "admission.decide",
                ("web:join-requests", "web:join-request-decide"),
            ),
            SettingsItem(
                "web:join-links",
                gettext_lazy("Links de ingresso"),
                "join_links",
                "invitations.manage",
                ("web:join-links", "web:join-link-revoke"),
            ),
            SettingsItem("web:admission", gettext_lazy("Admissão"), "admission", "admission.configure"),
            SettingsItem(
                "web:verified-domains",
                gettext_lazy("Domínios verificados"),
                "email_domains",
                "admission.configure",
                ("web:verified-domains", "web:verified-domain-action"),
            ),
            SettingsItem(
                "web:identity",
                gettext_lazy("Identidade"),
                "identity",
                "identity.configure",
                ("web:identity", "web:identity-admission"),
            ),
        ),
    ),
    (
        "applications",
        gettext_lazy("Aplicativos e integrações"),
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
                    "application-suite-configuration",
                ),
            ),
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
            SettingsItem(
                "flows:operations",
                gettext_lazy("Fluxos"),
                "flows",
                "flows.manage",
                ("flows:operations", "flows:drafts", "flows:draft"),
            ),
        ),
    ),
    (
        "data",
        gettext_lazy("Dados"),
        (
            SettingsItem("web:catalog", gettext_lazy("Tabelas"), "tables", "member"),
            SettingsItem("web:audit", gettext_lazy("Auditoria"), "audit", "audit"),
        ),
    ),
    (
        "billing",
        gettext_lazy("Plano e consumo"),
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
SETTINGS_GROUPS = tuple(
    (
        group,
        label,
        tuple(
            replace(item, description=item.description or _SETTINGS_DESCRIPTIONS.get(item.icon, "")) for item in items
        ),
    )
    for group, label, items in SETTINGS_GROUPS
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
        *(item.url_name for _, _, items in SETTINGS_GROUPS for item in items),
        *(route for _, _, items in SETTINGS_GROUPS for item in items for route in item.routes),
    }
)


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
    """The groups of the settings area with only the entries this person sees (no query of its own).

    Each entry is ``{label, icon, description, url, current}``; a group without entries is left out.
    ``app_entries`` (``app_settings_entries``) become the last groups (#1058): one per installed
    suite with entries (#1141; its name and icon, the suite's own settings page first, then its
    members' screens in the manifest's order) and then "Apps" with the standalone apps. Without
    suites, the single "Apps" group as before. When one of them is the current page, it is the
    only entry marked.
    """
    from skeleton.system.setup_wizard import all_setup_steps, effective_setup_steps
    from skeleton.tenancy.site_domains import custom_domains_enabled

    has_setup_wizard = bool(
        all_setup_steps() and current_context().organization_id is not None and effective_setup_steps()
    )
    sections = {section["id"]: section for section in access_sections}
    facts = {
        "capabilities": capabilities,
        "is_admin": is_admin,
        "table_permissions": table_permissions,
        "access_sections": sections,
        "custom_domains": custom_domains_enabled(),
        "billing": bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)),
        "setup_wizard": has_setup_wizard,
    }
    in_area = view_name in SETTINGS_ROUTE_NAMES
    groups = []
    for group_id, label, items in SETTINGS_GROUPS:
        entries = []
        for item in items:
            if not _gate_open(item.gate, facts):
                continue
            if item.gate.startswith("access:"):
                section = sections[item.gate.removeprefix("access:")]
                url, current = section["url"], bool(section["current"]) and in_area
            elif item.personal:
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
                }
            )
        if entries:
            groups.append({"id": group_id, "label": label, "items": entries})
    if app_entries:
        if any(entry["current"] for entry in app_entries):
            for group in groups:  # The apps panel also claims the screen's route: one mark only.
                for entry in group["items"]:
                    entry["current"] = False
        from skeleton.system.suites import group_by_suite

        for group in group_by_suite(app_entries):
            suite = group["suite"]
            if suite is None:
                if group["entries"]:
                    groups.append({"id": "apps", "label": gettext_lazy("Apps"), "items": group["entries"]})
                continue
            groups.append(
                {
                    "id": "suite-" + suite["suite_id"].replace(".", "-"),
                    "label": suite["name"],
                    "icon_svg": suite["icon_svg"],
                    "items": group["entries"],
                }
            )
    return groups


def app_settings_entries(
    organization_id: Any,
    *,
    capabilities: frozenset[str],
    path: str,
    view_name: str = "",
    table_permissions: frozenset[tuple[str, str]] = frozenset(),
) -> list[dict[str, Any]]:
    """The "Apps" group of the settings area (#1058, #1103): organization screens of effective apps.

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
    facts = _navigation_facts(request, user, organization_id)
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
    # The header's counters in one statement (#1168); own tasks of every organization (#409).
    unread, tasks, platform_unread = count_together(
        unread_queryset(user, organization_ids=organization_ids),
        open_task_queryset(user, organization_ids=organization_ids),
        platform_inbox.unread_queryset(user),
    )
    request._skeleton_platform_unread = platform_unread  # Read by the platform_notifications processor.
    values: dict[str, Any] = {
        "organization_memberships": memberships,
        "notifications_unread": unread,
        "notifications_label": counter_label(unread),
        "flow_tasks_open": tasks,
        "flow_tasks_label": counter_label(tasks),
        "header_shortcuts": [],
        "user_menu_shortcuts": [],
    }
    organization_id = current_context().organization_id
    if organization_id is None:
        values["help_url"] = _platform_help_url(request, user)
        return values
    from .slots import shell_shortcuts

    values["header_shortcuts"] = shell_shortcuts(request, "skeleton.header", organization_id)
    values["user_menu_shortcuts"] = shell_shortcuts(request, "skeleton.user_menu", organization_id)
    values["help_url"] = _organization_help_url(request, organization_id)
    values["current_organization"] = next(
        (item for item in memberships if item["organization_id"] == organization_id),
        {"organization_id": organization_id, "organization_name": None},
    )
    match = getattr(request, "resolver_match", None)
    resource = match.kwargs.get("resource") if match is not None else None
    view_name = match.view_name if match is not None else ""
    facts = _navigation_facts(request, user, organization_id)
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
    values["can_open_settings"] = can_open_settings(groups)
    values["settings_area"] = view_name in SETTINGS_ROUTE_NAMES or any(entry["current"] for entry in app_entries)
    values["organization_brand"] = _brand(organization_id, site)
    from skeleton.records.search import global_search_declared

    # No query: whether any registered table opted in or any search provider (#1245) is registered whose
    # gate this person passes, by what the shell already read.
    if global_search_declared(capabilities=capabilities, table_permissions=facts["table_permissions"]):
        values["global_search_url"] = reverse("web:search", kwargs={"organization_id": organization_id})
        values["global_search_palette_url"] = reverse("web:search-palette", kwargs={"organization_id": organization_id})
    if site is None:
        icon = values["organization_brand"].get("icon_key", "")
        if icon:
            values["organization_icon_url"] = (
                reverse("web:organization-icon", kwargs={"organization_id": organization_id}) + f"?v={icon[-12:]}"
            )
    return values


def _organization_help_url(request: HttpRequest, organization_id: Any) -> str:
    """The header's Ajuda button inside an organization (#1278): only where the help center is effective."""
    from skeleton.system.help import help_center

    from .help import center_effective, help_link

    center = help_center()
    if center is None or not center_effective(center):
        return ""
    return help_link(request, organization_id=organization_id)


def _platform_help_url(request: HttpRequest, user: Any) -> str:
    """On the platform's pages, the Ajuda button for whoever holds a platform role (#1278)."""
    from skeleton.accounts.platform import is_platform_admin, platform_capabilities
    from skeleton.system.help import help_center

    from .help import help_link

    center = help_center()
    if center is None or not center.platform_urls or not request.path.startswith("/platform/"):
        return ""
    if not (is_platform_admin(user) or platform_capabilities(user)):
        return ""
    return help_link(request, platform=True)


def _navigation_facts(request: HttpRequest, user: Any, organization_id: Any) -> dict[str, Any]:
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
        ("admission.configure", "web:admission", gettext("Admissão")),
        ("admission.configure", "web:verified-domains", gettext("Domínios verificados")),
        ("identity.configure", "web:identity", gettext("Identidade")),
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
