"""The apps' screens in the settings areas (#1058): only links move; ``require`` only restricts.

PostgreSQL with the runtime role. ``example_notes`` is open and active in every organization of the
test (``apps_open_by_default``) and declares one organization screen, its configuration.
"""

import re
from dataclasses import replace

import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import include, path, resolve, reverse

from skeleton.system import app_registry, presentation
from skeleton.system.applications import configure_application
from skeleton.system.presentation import AdminScreenSpec, AdminSectionSpec, register_admin_requirement
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.testing.applications import activation_revision
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]


@pytest.fixture
def org():
    admin = make_person(email="admin@app-settings.example.test")
    member = make_person(email="member@app-settings.example.test")
    organization = make_organization(owner=admin, slug="app-settings", name="Apps em configuração")
    add_member(organization=organization, user=member)
    return organization, admin, member


def url(name, organization, **kwargs):
    return reverse(name, kwargs={"organization_id": organization.pk, **kwargs})


def sidebar(html, menu="org-sidebar"):
    return html.split(f'id="{menu}"', 1)[1].split("</nav>", 1)[0]


def apps_group(response):
    return next((group for group in response.context["settings_navigation"] if group["id"] == "apps"), None)


def test_hub_lists_the_screens_of_effective_apps_for_the_app_manager(org, subtests):
    organization, admin, member = org
    configuration_url = url("application-configuration", organization, app_label="example_notes")
    client = login(admin, password=FIXTURE_PASSWORD)
    with subtests.test("administrator"):
        hub = client.get(url("web:organization-admin", organization))
        assert hub.status_code == 200
        assert hub.context["groups"][-1]["id"] == "apps"  # After the fixed groups.
        group = apps_group(hub)
        assert [(str(item["label"]), str(item["description"]), item["url"]) for item in group["items"]] == [
            ("Configuração de anotações", "Anotações", configuration_url)
        ]
        html = hub.content.decode()
        assert f'href="{configuration_url}"' in html and "Configuração de anotações" in html
    with subtests.test("current page in the settings menu"):
        page = client.get(configuration_url)
        assert page.status_code == 200 and page.context["settings_area"]
        current = re.findall(
            r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', sidebar(page.content.decode())
        )
        # An app screen outside every area is reached from "Aplicativos", which the rail marks (#1483).
        assert current == [url("application-list", organization)]
        assert configuration_url in {item["url"] for item in apps_group(hub)["items"]}
    with subtests.test("member"):
        member_client = login(member, password=FIXTURE_PASSWORD)
        hub = member_client.get(url("web:organization-admin", organization))
        assert hub.status_code == 302 and hub["Location"] == url("web:membership", organization)
        own = member_client.get(hub["Location"])
        assert apps_group(own) is None and configuration_url not in own.content.decode()
        assert member_client.get(configuration_url).status_code == 404  # Authorization is unchanged.
    with subtests.test("disabled app"):
        with tenant_context(organization_id=organization.pk, actor=admin, source="test:app-settings-disable"):
            configure_application(
                "example_notes",
                user=admin,
                enabled=False,
                configuration={},
                revision=activation_revision("example_notes"),
            )
        hub = client.get(url("web:organization-admin", organization))
        assert apps_group(hub) is None and configuration_url not in hub.content.decode()
        assert client.get(configuration_url).status_code == 200  # The panel still lets it be turned back on.


@pytest.fixture
def platform_screen(monkeypatch):
    original = app_registry.get_app("example_notes")
    screen = AdminScreenSpec(
        "limits", "platform_section", "Limites das anotações", "platform", "custom", handler_id="limits"
    )
    changed = replace(
        original,
        administration=replace(
            original.administration,
            sections=(*original.administration.sections, AdminSectionSpec("platform_section", "Plataforma")),
            screens=(*original.administration.screens, screen),
        ),
    )
    monkeypatch.setitem(app_registry._manifests, original.app_label, changed)
    monkeypatch.setattr(presentation, "_handlers", dict(presentation._handlers))
    return changed


def make_platform_admin(user):
    with system_context(reason="test:app-settings-platform"):
        user.refresh_from_db()
        user.is_staff = user.is_superuser = True
        user.save(update_fields=["is_staff", "is_superuser"])


def test_platform_menu_lists_the_platform_screens_for_the_platform_administrator(org, platform_screen):
    organization, admin, _ = org
    screen_url = reverse("platform:app-screen", kwargs={"app_label": "example_notes", "screen_id": "limits"})

    def handler(request):
        return HttpResponse("Limites")

    handler.__module__ = apps.get_app_config("example_notes").name + ".admin_handlers"
    client = login(admin, password=FIXTURE_PASSWORD)
    assert client.get(reverse("platform:overview")).status_code == 403  # Organization administrator only.
    make_platform_admin(admin)
    client = login(admin, password=FIXTURE_PASSWORD)
    overview = client.get(reverse("platform:overview"))
    assert overview.status_code == 200
    assert screen_url not in sidebar(overview.content.decode(), "platform-sidebar")  # No handler, no dead link.
    presentation.register_admin_handler("example_notes", "limits", handler)
    menu = sidebar(client.get(reverse("platform:overview")).content.decode(), "platform-sidebar")
    assert 'id="platform-app-screens"' in menu and f'href="{screen_url}"' in menu
    assert "Limites das anotações" in menu
    # The organization screens never enter the platform menu, and the platform screens never the hub.
    assert url("application-configuration", organization, app_label="example_notes") not in menu
    hub = login(admin, password=FIXTURE_PASSWORD).get(url("web:organization-admin", organization))
    assert screen_url not in hub.content.decode()


@pytest.fixture
def required_screen(org, monkeypatch):
    """A custom organization screen of the notes app that requires ``example_notes.unlocked``."""
    organization, admin, member = org
    original = app_registry.get_app("example_notes")
    screen = AdminScreenSpec(
        "rules",
        "parameters",
        "Regras das anotações",
        "organization",
        "custom",
        order=20,
        url_name="example_notes:rules",
        organization_admin_only=True,
        require="example_notes.unlocked",
    )
    manifest = replace(
        original,
        administration=replace(original.administration, screens=(*original.administration.screens, screen)),
    )
    monkeypatch.setitem(app_registry._manifests, manifest.app_label, manifest)
    monkeypatch.setattr(presentation, "_requirements", dict(presentation._requirements))
    state = {"reason": None, "calls": [], "views": []}

    def unlocked(*, request, actor):
        state["calls"].append(actor.pk)
        if isinstance(state["reason"], Exception):
            raise state["reason"]
        return state["reason"]

    unlocked.__module__ = apps.get_app_config("example_notes").name + ".admin"
    register_admin_requirement("example_notes.unlocked", unlocked)

    def rules(request, organization_id, *, read_only, read_only_reason):
        state["views"].append((request.method, read_only, read_only_reason))
        return HttpResponse("ok")

    from skeleton.web.app_routing import guard_application_urls

    guarded = guard_application_urls([path("rules/", rules, name="rules")], manifest)
    routes = (path("", include((guarded, manifest.app_label), namespace=manifest.app_label)),)

    def call(user, method="get"):
        request = getattr(RequestFactory(), method)("/rules/")
        request.resolver_match = resolve("/rules/", urlconf=routes)
        request.user = user
        request.session = login(user, password=FIXTURE_PASSWORD).session
        with tenant_context(organization_id=organization.pk, actor=user, source="test:app-settings-require"):
            return request.resolver_match.func(request, organization_id=organization.pk)

    return state, call, admin, member


def test_require_opens_the_screen_read_only_and_refuses_writes(required_screen, subtests):
    state, call, admin, member = required_screen
    with subtests.test("satisfied"):
        assert call(admin).status_code == 200 and call(admin, "post").status_code == 200
        assert state["views"] == [("GET", False, ""), ("POST", False, "")]
        assert state["calls"] == [admin.pk, admin.pk]  # The condition gets the actor of the request.
    with subtests.test("refused"):
        state["views"].clear()
        state["reason"] = "Feche o período antes de mudar as regras."
        assert call(admin).status_code == 200
        assert state["views"] == [("GET", True, "Feche o período antes de mudar as regras.")]
        for method in ("post", "put", "delete"):
            with pytest.raises(PermissionDenied):
                call(admin, method)
        assert len(state["views"]) == 1  # No write reached the view.
    with subtests.test("failing condition stays closed"):
        state["views"].clear()
        state["reason"] = RuntimeError("database detail")
        call(admin)
        assert state["views"] == [("GET", True, "Esta configuração não pode ser alterada agora.")]
        with pytest.raises(PermissionDenied):
            call(admin, "post")
    with subtests.test("never opens the screen"):
        state["views"].clear()
        state["reason"] = None
        calls = len(state["calls"])
        with pytest.raises(PermissionDenied):
            call(member)  # No apps.manage: refused before the condition runs.
        assert state["views"] == [] and len(state["calls"]) == calls


def test_screen_with_require_is_listed_in_the_hub(org, required_screen, monkeypatch):
    from skeleton.system import administration

    organization, admin, _ = org
    client = login(admin, password=FIXTURE_PASSWORD)
    hub_url = url("web:organization-admin", organization)
    # The test route lives outside the app's URL tree, so it does not resolve: never linked.
    assert [str(item["label"]) for item in apps_group(client.get(hub_url))["items"]] == ["Configuração de anotações"]
    rules_url = url("application-admin", organization, app_label="example_notes")
    original = administration.tenant_screen_url

    def tenant_screen_url(manifest, screen, organization_id):
        return rules_url if screen.id == "rules" else original(manifest, screen, organization_id)

    monkeypatch.setattr(administration, "tenant_screen_url", tenant_screen_url)
    labels = [str(item["label"]) for item in apps_group(client.get(hub_url))["items"]]
    assert labels == ["Configuração de anotações", "Regras das anotações"]  # By the screens' order.


def test_app_screen_and_subroute_stay_in_settings_area_with_custom_gate(org, monkeypatch, subtests):
    """#1103: custom organization screen and its sub-route render inside settings_area with custom gate."""
    from examples.notes.models import Note
    from skeleton.access.models import Role, TablePermission
    from skeleton.access.services import provision_membership
    from skeleton.system.models import TableDefinition

    organization, admin, member = org
    original = app_registry.get_app("example_notes")
    screen = AdminScreenSpec(
        "notes_cfg",
        "parameters",
        "Parâmetros de anotações",
        "organization",
        "custom",
        order=20,
        url_name="example_notes:home",
        routes=("example_notes:note",),
        organization_admin_only=False,
        permission="example_notes.note:update",
    )
    changed = replace(
        original,
        administration=replace(original.administration, screens=(*original.administration.screens, screen)),
    )
    monkeypatch.setitem(app_registry._manifests, original.app_label, changed)

    with system_context(reason="test:settings-screen-gate", organization_id=organization.pk):
        note = Note.objects.create(
            organization=organization, owner=admin, visibility="organization", code="N-1", title="Nota"
        )
        editor_role = Role.objects.create(organization=organization, code="notes-editor", name="Editor de notas")
        table = TableDefinition.objects.get(model_label="example_notes.note")
        TablePermission.objects.create(organization=organization, role=editor_role, table=table, action="read")
        TablePermission.objects.create(organization=organization, role=editor_role, table=table, action="update")
        provision_membership(organization=organization, user=member, role=editor_role)

    member_client = login(member, password=FIXTURE_PASSWORD)
    screen_url = url("example_notes:home", organization)
    subroute_url = url("example_notes:note", organization, note_id=note.pk)

    with subtests.test("member with gate sees entry in hub without apps.manage"):
        hub = member_client.get(url("web:organization-admin", organization))
        assert hub.status_code == 200
        group = apps_group(hub)
        assert group is not None
        assert [str(item["label"]) for item in group["items"]] == ["Parâmetros de anotações"]

    with subtests.test("screen opens inside settings_area with entry marked"):
        page = member_client.get(screen_url)
        assert page.status_code == 200
        assert page.context["settings_area"] is True
        current = re.findall(
            r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', sidebar(page.content.decode())
        )
        assert current == [screen_url]

    with subtests.test("declared sub-route keeps settings_area and marks the screen"):
        sub = member_client.get(subroute_url)
        assert sub.status_code == 200
        assert sub.context["settings_area"] is True
        current = re.findall(
            r'<a class="sidebar-link" href="([^"]+)" aria-current="page"', sidebar(sub.content.decode())
        )
        assert current == [screen_url]

    with subtests.test("route outside the screen does not enable settings_area"):
        home = member_client.get(url("web:dashboard", organization))
        assert home.status_code == 200
        assert home.context["settings_area"] is False

    with subtests.test("member without the gate does not see the entry"):
        outsider = make_person(email="no-gate@app-settings.example.test")
        add_member(organization=organization, user=outsider)
        outsider_client = login(outsider, password=FIXTURE_PASSWORD)
        assert apps_group(outsider_client.get(url("web:membership", organization))) is None
        assert outsider_client.get(screen_url).status_code == 403
