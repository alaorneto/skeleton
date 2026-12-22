"""The settings area of an organization (#621): only links move, no authorization changes.

Since #1323 the rail lists areas and the sister screens of an area are its tabs, the way
``/platform/`` is organized; the overview links the areas.

PostgreSQL with the runtime role. Profiles: plain member, administrator, delegated manager with
only ``members.view``; billing and custom domains on and off; the organization's own host.
"""

import re

import pytest
from django.urls import reverse

from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from tests.support import login

pytestmark = pytest.mark.usefixtures("skeleton_db")
# "Configuração" at the foot of the rail (#1256), where the gear beside the name used to be.
GEAR = '<div class="sidebar-foot"><a class="sidebar-link" href="'
GROUPS = [
    "personal",
    "general",
    "communication",
    "billing",
    "people",
    "groups",
    "roles",
    "admission",
    "applications",
    "flows",
    "data",
    "integrations",
]
PERSONAL = ["Seu vínculo", "Suas notificações", "Sua conta"]


def app_screens_group():
    """``["apps"]`` when an installed app declares an organization screen (#1058): every app is active here."""
    from skeleton.system.app_registry import all_apps

    declared = any(
        screen.scope == "organization" for manifest in all_apps() for screen in manifest.administration.screens
    )
    return ["apps"] if declared else []


@pytest.fixture
def org(monkeypatch):
    from skeleton.access import capabilities
    from skeleton.access.capabilities import MEMBERS_VIEW, BuiltinRole

    # A delegated manager holding only members.view (no builtin role is that narrow).
    monkeypatch.setitem(
        capabilities.BUILTIN_ROLES,
        "people_manager",
        BuiltinRole("people_manager", "Gestor de pessoas", frozenset({MEMBERS_VIEW})),
    )
    admin = make_person(email="admin@settings-area.example.test")
    member = make_person(email="member@settings-area.example.test")
    manager = make_person(email="manager@settings-area.example.test")
    organization = make_organization(owner=admin, slug="settings-area", name="Área de configuração")
    add_member(organization=organization, user=member)
    add_member(organization=organization, user=manager, role_code="people_manager")
    return organization, {"admin": admin, "member": member, "manager": manager}


def url(name, organization, **kwargs):
    return reverse(name, kwargs={"organization_id": organization.pk, **kwargs})


def sidebar(html):
    return html.split('id="org-sidebar"', 1)[1].split("</nav>", 1)[0]


def tabs(html):
    """The URL the tabs of the area mark as the current page, or ``None`` for an area of one screen."""
    nav = re.search(r'<nav class="link-tabs".*?</nav>', html, re.S)
    if nav is None:
        return None
    found = re.findall(r'href="([^"]+)" aria-current="page"', nav.group(0))
    assert len(found) == 1, nav.group(0)
    return found[0]


def test_plain_member_has_only_what_is_their_own(org):
    """A person with nothing to configure sees only "Você" (#1483): no overview, no other area."""
    organization, people = org
    client = login(people["member"], password=FIXTURE_PASSWORD)
    response = client.get(url("web:dashboard", organization))
    assert response.status_code == 200
    menu = sidebar(response.content.decode())
    assert "Início" in menu and "Nenhum aplicativo disponível." in menu
    membership_url = url("web:membership", organization)
    assert f'{GEAR}{membership_url}"' in menu  # Every member has "Configuração" (#1029).
    for name in ("web:catalog", "web:audit", "web:organization-admin"):
        assert f'href="{url(name, organization)}"' not in menu
    assert response.context["can_open_settings"] and not response.context["administers_organization"]
    home = response.content.decode().split('id="conteudo"', 1)[1]
    assert "Tabelas disponíveis" not in home and "Administração" not in home and "Sair da organização" not in home
    hub = client.get(url("web:organization-admin", organization))
    assert hub.status_code == 302 and hub["Location"] == membership_url
    own = client.get(membership_url)
    groups = {
        group["id"]: [str(item["label"]) for item in group["items"]] for group in own.context["settings_navigation"]
    }
    assert groups == {"personal": PERSONAL}
    assert re.findall(r'<a class="sidebar-link" href="([^"]+)"', sidebar(own.content.decode())) == [
        url("web:dashboard", organization),  # "Voltar para a organização"
        membership_url,
    ]
    for href in (reverse("notifications:preferences"), reverse("web:profile")):
        assert f'href="{href}"' in own.content.decode()
    # Authorization is unchanged: Tables stay open by the URL to a member, the admin screens stay closed.
    for name in ("web:catalog", "transfer:list"):
        page = client.get(url(name, organization))
        assert page.status_code == 200 and not page.context["settings_area"]
    assert client.get(url("web:access-list", organization, resource="roles")).status_code in (403, 404)


def test_membership_page_holds_the_way_out(org, subtests):
    organization, people = org
    membership_url = url("web:membership", organization)
    leave_url = url("web:leave-organization", organization)
    for who, roles in (("member", "Membro"), ("admin", "Administrador")):
        with subtests.test(who):
            client = login(people[who], password=FIXTURE_PASSWORD)
            response = client.get(membership_url)
            assert response.status_code == 200 and response.context["settings_area"]
            html = response.content.decode()
            assert roles in ", ".join(response.context["roles"])
            assert f'href="{leave_url}"' in html and "Sair da organização" in html
            menu = sidebar(html)
            assert re.findall(r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', menu) == [membership_url]
            # The confirmation belongs to the area too, and "Cancelar" goes back to the membership.
            confirm = client.get(leave_url)
            assert confirm.status_code == 200 and confirm.context["settings_area"]
            assert re.findall(
                r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', sidebar(confirm.content.decode())
            ) == [membership_url]
            assert f'<a class="btn btn-secondary" href="{membership_url}">' in confirm.content.decode()
    with subtests.test("another organization"):
        other = make_organization(owner=people["member"], slug="settings-area-other", name="Outra")
        client = login(people["admin"], password=FIXTURE_PASSWORD)
        assert client.get(url("web:membership", other)).status_code == 404


def test_administrator_reaches_every_group_through_the_gear(org, settings, subtests):
    organization, people = org
    settings.SKELETON_BILLING_ENABLED = True
    settings.SKELETON_ORGANIZATION_BASE_DOMAIN = "example.test"
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    settings.SKELETON_ORGANIZATION_CUSTOM_DOMAINS = True
    client = login(people["admin"], password=FIXTURE_PASSWORD)
    dashboard = client.get(url("web:dashboard", organization)).content.decode()
    hub_url = url("web:organization-admin", organization)
    assert f'{GEAR}{hub_url}"' in sidebar(dashboard)
    hub = client.get(hub_url)
    assert hub.status_code == 200
    assert [group["id"] for group in hub.context["groups"]] == GROUPS + app_screens_group()
    html = hub.content.decode()
    # The overview links each area; every screen is a tab of its area (#1323).
    for group in hub.context["groups"]:
        for link in [item["url"] for item in group["items"]] if group.get("list") else [group["url"]]:
            assert f'href="{link}"' in html
    screens = {item["url"] for group in hub.context["groups"] for item in group["items"]}
    for name in (
        "web:organization-settings",
        "web:organization-security",
        "web:site-domains",
        "web:external",
        "web:join-requests",
        "web:join-links",
        "web:admission",
        "web:verified-domains",
        "web:identity",
        "application-list",
        "integrations:webhooks",
        "integrations:service-accounts",
        "flows:catalog",
        "flows:operations",
        "web:catalog",
        "web:audit",
        "billing-overview",
        "billing-consumption",
    ):
        with subtests.test(name):
            assert url(name, organization) in screens
    for resource in ("memberships", "invitations", "groups", "roles", "table-permissions"):
        assert url("web:access-list", organization, resource=resource) in screens
    with subtests.test("billing and custom domains off"):
        settings.SKELETON_BILLING_ENABLED = False
        settings.SKELETON_ORGANIZATION_CUSTOM_DOMAINS = False
        off = client.get(hub_url)
        # "Plano e consumo" stays with only the consumption page, which reads without billing (#1087).
        assert [group["id"] for group in off.context["groups"]] == GROUPS + app_screens_group()
        billing_group = next(group for group in off.context["groups"] if group["id"] == "billing")
        assert [str(item["label"]) for item in billing_group["items"]] == ["Consumo"]
        assert f'href="{url("billing-overview", organization)}"' not in off.content.decode()
        assert f'href="{url("billing-consumption", organization)}"' in off.content.decode()
        assert url("web:site-domains", organization) not in {
            item["url"] for group in off.context["groups"] for item in group["items"]
        }


def test_delegated_manager_sees_only_people(org):
    organization, people = org
    client = login(people["manager"], password=FIXTURE_PASSWORD)
    dashboard = client.get(url("web:dashboard", organization)).content.decode()
    assert GEAR in sidebar(dashboard)
    hub = client.get(url("web:organization-admin", organization))
    assert hub.status_code == 200
    groups = {group["id"]: [str(item["label"]) for item in group["items"]] for group in hub.context["groups"]}
    # Only the tab of the members: the rest of "Pessoas" needs more than members.view.
    assert groups == {"personal": PERSONAL, "people": ["Membros"]}
    menu = sidebar(hub.content.decode())
    assert "Voltar para a organização" in menu
    assert f'href="{url("web:access-list", organization, resource="memberships")}"' in menu
    assert url("web:access-list", organization, resource="roles") not in menu
    assert url("web:audit", organization) not in menu


def test_settings_routes_show_the_settings_menu_and_record_screens_keep_the_functional_one(org, subtests):
    organization, people = org
    client = login(people["admin"], password=FIXTURE_PASSWORD)
    roles = url("web:access-list", organization, resource="roles")
    # page: (the area marked in the rail, its first tab; the tab marked, None for an area of one screen)
    current = {
        url("web:organization-settings", organization): (
            url("web:organization-settings", organization),
            url("web:organization-settings", organization),
        ),
        roles: (roles, roles),
        # A list reached from another one keeps the area marked and is not a tab (#1483).
        url("web:access-list", organization, resource="table-permissions"): (roles, None),
        # A form of the area keeps the area marked and shows no tabs.
        url("web:access-create", organization, resource="groups"): (
            url("web:access-list", organization, resource="groups"),
            None,
        ),
        url("web:catalog", organization): (url("web:catalog", organization), url("web:catalog", organization)),
        url("web:audit", organization): (url("web:catalog", organization), url("web:audit", organization)),
        url("web:join-links", organization): (
            url("web:access-list", organization, resource="memberships"),
            url("web:join-links", organization),
        ),
        url("web:verified-domains", organization): (
            url("web:admission", organization),
            url("web:verified-domains", organization),
        ),
        url("transfer:list", organization): (url("web:catalog", organization), url("transfer:list", organization)),
        url("application-list", organization): (url("application-list", organization), None),
        url("integrations:webhooks", organization): (
            url("integrations:webhooks", organization),
            url("integrations:webhooks", organization),
        ),
        url("flows:drafts", organization): (url("flows:catalog", organization), url("flows:drafts", organization)),
        url("web:membership", organization): (url("web:membership", organization), None),
    }
    for page, (area, tab) in current.items():
        with subtests.test(page):
            response = client.get(page)
            assert response.status_code == 200
            html = response.content.decode()
            menu = sidebar(html)
            assert "Voltar para a organização" in menu and response.context["settings_area"]
            assert re.findall(r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', menu) == [area]
            if tab is not None:
                assert tabs(html) == tab
    with subtests.test("dashboard"):
        response = client.get(url("web:dashboard", organization))
        assert not response.context["settings_area"] and "Voltar para a organização" not in sidebar(
            response.content.decode()
        )


def test_area_works_with_clean_urls_on_the_organization_host(org, settings):
    from skeleton.tenancy.organization_settings import update_settings
    from skeleton.testing.service_api import acting_as
    from tests.site_support import BLANK, host_of, site_client, site_settings

    organization, people = org
    site_settings(settings)
    with acting_as(people["admin"], organization) as actor:
        update_settings(actor=actor, data={**BLANK, "site_enabled": True}, expected_revision=0)
    client = site_client(people["admin"], host_of(organization), FIXTURE_PASSWORD)
    hub = client.get("/admin/")
    assert hub.status_code == 200
    html = hub.content.decode()
    assert 'href="/settings/"' in html and 'href="/access/memberships/"' in html and 'href="/catalog/"' in html
    assert 'href="/audit/" aria-current="page"' in client.get("/audit/").content.decode()
    assert client.get("/access/roles/").status_code == 200
    member = site_client(people["member"], host_of(organization), FIXTURE_PASSWORD)
    personal = member.get("/admin/")
    assert personal.status_code == 302 and personal["Location"] == "/admin/me/"
    assert 'href="/settings/"' not in member.get("/admin/me/").content.decode()
    assert GEAR in member.get("/").content.decode()


@pytest.mark.needs_example_app
def test_record_screens_keep_the_functional_menu():
    from examples.notes.models import Note
    from skeleton.testing.service_api import build_service_scenario

    scenario = build_service_scenario(Note, slug="settings-records")
    client = login(scenario.member, password=FIXTURE_PASSWORD)
    note = scenario.create(scenario.a, code="n-1", title="Uma nota")
    for page in (
        url("web:records", scenario.a, table_key="example_notes.note"),
        url("web:record", scenario.a, table_key="example_notes.note", sysid=note.pk),
    ):
        response = client.get(page)
        assert response.status_code == 200 and not response.context["settings_area"]
        menu = sidebar(response.content.decode())
        assert "Voltar para a organização" not in menu and "Anotações" in menu


def test_the_overview_joins_what_waits_and_the_settings_of_the_apps(org, subtests):
    """No repeated menu cards (#1486): the numbers with their hint, what waits and the apps' settings."""
    import datetime as dt

    from django.utils import timezone

    from skeleton.access.models import Role
    from skeleton.tenancy.context import tenant_context
    from skeleton.tenancy.models import Invitation

    organization, people = org
    hub = url("web:organization-admin", organization)
    client = login(people["admin"], password=FIXTURE_PASSWORD)

    with subtests.test("nothing pending is one line, and the areas of the rail are not repeated"):
        page = client.get(hub)
        html = page.content.decode()
        assert "Nada precisa de você agora." in html and page.context["sections"] == []
        assert bool(page.context["app_cards"]) == bool(app_screens_group())
        assert ("Configurações dos aplicativos" in html) == bool(app_screens_group())

    with subtests.test("an expired invitation is counted beside the open ones and waits for an answer"):
        with tenant_context(organization_id=organization.pk, actor=people["admin"], source="test:settings-area"):
            Invitation.objects.create(
                organization=organization,
                email="late@settings-area.example.test",
                role=Role.objects.get(code="member", is_builtin=True),
                token_digest="0" * 64,
                expires_at=timezone.now() - dt.timedelta(days=1),
            )
        page = client.get(hub)
        assert "Nada precisa de você agora." not in page.content.decode()
        assert len(page.context["pending"]) == 1
        hints = {stat["key"]: stat["hint"] for stat in page.context["stats"]}
        assert hints["invitations"] == "1 vencido"

    with subtests.test("who only sees people reads neither the invitations' hint nor the apps"):
        page = login(people["manager"], password=FIXTURE_PASSWORD).get(hub)
        assert page.context["app_cards"] == [] and page.context["pending"] == []
        assert page.context["invite_url"] == ""
        assert "vencido" not in page.content.decode()
