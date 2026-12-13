"""Shell shortcut slots ``skeleton.header`` and ``skeleton.user_menu`` (#1289), on PostgreSQL runtime role."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.system.shell_slots import HEADER_SLOT, USER_MENU_SLOT
from skeleton.system.slots import SlotContribution, contribute
from skeleton.tenancy.context import system_context
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.external import external_scenario
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from skeleton.testing.slots import SLOT_CONTRACT_STEPS, assert_slot_contract, isolated_slots
from tests.site_support import enable_site, host_of, site_client, sites  # noqa: F401

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "example_notes"
NOTE_TABLE = "example_notes.note"
NOTES_URL = "example_notes:home"
NOTES_SUB_URL = "example_notes:summary"


@pytest.fixture
def scenario(sites):  # noqa: F811
    from examples.notes.models import Note

    built = build_service_scenario(Note, slug="shell-slots")
    open_app(APP)
    activate_app(APP, built.a.pk)
    enable_site(built, built.a, display_name="Acme Atalhos")
    return built


def _login(user):
    client = Client()
    client.force_login(user)
    return client


def _header_shortcuts_block(html: str) -> str:
    if 'class="header-shortcuts"' not in html:
        return ""
    return html.split('class="header-shortcuts"', 1)[1].split("</div>", 1)[0]


def _user_menu_block(html: str) -> str:
    return html.split('id="user-menu"', 1)[1].split("</div>", 1)[0]


def test_header_and_user_menu_shortcuts_render_position_tooltip_and_current(scenario):
    with isolated_slots():
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.header_notes",
                owner_app=APP,
                label="Minhas notas",
                url_name=NOTES_URL,
                icon="calendar",
                table_key=NOTE_TABLE,
            )
        )
        contribute(
            SlotContribution(
                slot=USER_MENU_SLOT.name,
                name=f"{APP}.menu_notes",
                owner_app=APP,
                label="Anotações da conta",
                url_name=NOTES_URL,
                icon="documents",
                table_key=NOTE_TABLE,
            )
        )
        client = _login(scenario.member)
        dashboard_url = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
        notes_url = reverse(NOTES_URL, kwargs={"organization_id": scenario.a.pk})

        dashboard = client.get(dashboard_url)
        assert dashboard.status_code == 200
        html = dashboard.content.decode()
        # Header shortcuts group appears BEFORE Notifications inside .header-end.
        header_pos = html.index('class="header-shortcuts"')
        notifications_pos = html.index("data-notifications")
        assert header_pos < notifications_pos
        group = _header_shortcuts_block(html)
        assert f'href="{notes_url}"' in group
        assert 'data-tooltip="Minhas notas"' in group
        assert '<span class="header-icon-label">Minhas notas</span>' in group
        assert 'aria-current="page"' not in group

        # User menu shortcut appears AFTER "Minha conta".
        menu = _user_menu_block(html)
        assert menu.index("Minha conta") < menu.index("Anotações da conta")
        assert f'href="{notes_url}"' in menu

        # On a route whose path starts with the shortcut URL, aria-current="page" is set.
        notes_page = client.get(notes_url).content.decode()
        assert 'aria-current="page"' in _header_shortcuts_block(notes_page)
        assert 'aria-current="page"' in _user_menu_block(notes_page)
        sub_url = reverse(NOTES_SUB_URL, kwargs={"organization_id": scenario.a.pk})
        sub_page = client.get(sub_url).content.decode()
        assert 'aria-current="page"' in _header_shortcuts_block(sub_page)


def test_gates_isolation_app_disabled_and_revocation(scenario):
    from skeleton.access.models import TablePermission
    from skeleton.access.policies import table_definition
    from skeleton.system.applications import configure_application
    from skeleton.testing.service_api import acting_as

    with isolated_slots():
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.gated_table",
                owner_app=APP,
                label="Atalho tabela",
                url_name=NOTES_URL,
                icon="calendar",
                table_key=NOTE_TABLE,
            )
        )
        contribute(
            SlotContribution(
                slot=USER_MENU_SLOT.name,
                name=f"{APP}.gated_cap",
                owner_app=APP,
                label="Atalho admin",
                url_name=NOTES_URL,
                icon="settings",
                capability="access.manage",
            )
        )
        dash_a = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
        dash_b = reverse("web:dashboard", kwargs={"organization_id": scenario.b.pk})

        # Member has NOTE_TABLE read, not access.manage.
        member_html = _login(scenario.member).get(dash_a).content.decode()
        assert "Atalho tabela" in _header_shortcuts_block(member_html)
        assert "Atalho admin" not in _user_menu_block(member_html)

        # Admin has both.
        admin_html = _login(scenario.admin_a).get(dash_a).content.decode()
        assert "Atalho tabela" in _header_shortcuts_block(admin_html)
        assert "Atalho admin" in _user_menu_block(admin_html)

        # Denied user sees neither.
        denied_html = _login(scenario.denied).get(dash_a).content.decode()
        assert _header_shortcuts_block(denied_html) == ""
        assert "Atalho admin" not in _user_menu_block(denied_html)

        # Organization B (app disabled in B) shows nothing.
        with acting_as(scenario.admin_b, scenario.b):
            configure_application(APP, user=scenario.admin_b, enabled=False, configuration={}, revision=1)
        b_html = _login(scenario.member).get(dash_b).content.decode()
        assert _header_shortcuts_block(b_html) == ""
        assert "Atalho admin" not in _user_menu_block(b_html)

        # Disabling the app in A hides both shortcuts.
        with acting_as(scenario.admin_a, scenario.a):
            configure_application(APP, user=scenario.admin_a, enabled=False, configuration={}, revision=1)
        disabled_html = _login(scenario.admin_a).get(dash_a).content.decode()
        assert _header_shortcuts_block(disabled_html) == ""
        assert "Atalho admin" not in _user_menu_block(disabled_html)
        with acting_as(scenario.admin_a, scenario.a):
            configure_application(APP, user=scenario.admin_a, enabled=True, configuration={}, revision=2)

        # Revoking table permission takes effect on the very next request.
        from examples.notes.models import Note

        with acting_as(scenario.admin_a, scenario.a):
            TablePermission.objects.filter(table=table_definition(Note), action="read").exclude(
                role__code="organization_admin"
            ).delete()
        revoked_html = _login(scenario.member).get(dash_a).content.decode()
        assert _header_shortcuts_block(revoked_html) == ""


def test_visible_refusal_failure_disabled_context_and_limits(scenario):
    def boom(*, actor, organization_id):
        raise RuntimeError("broken visible")

    with isolated_slots():
        # 4 header shortcuts + 1 hidden + 1 failing + 1 disabled context -> only first 3 by (order, name).
        for order, slug, label in (
            (20, "h_b", "Cab B"),
            (10, "h_a", "Cab A"),
            (30, "h_c", "Cab C"),
            (40, "h_d", "Cab D"),
        ):
            contribute(
                SlotContribution(
                    slot=HEADER_SLOT.name,
                    name=f"{APP}.{slug}",
                    owner_app=APP,
                    label=label,
                    order=order,
                    url_name=NOTES_URL,
                    icon="calendar",
                    table_key=NOTE_TABLE,
                )
            )
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.h_hidden",
                owner_app=APP,
                label="Cab Oculto",
                order=1,
                url_name=NOTES_URL,
                icon="calendar",
                visible=lambda *, actor, organization_id: False,
            )
        )
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.h_broken",
                owner_app=APP,
                label="Cab Quebrado",
                order=2,
                url_name=NOTES_URL,
                icon="calendar",
                visible=boom,
            )
        )
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.h_disabled",
                owner_app=APP,
                label="Cab Desligado",
                order=25,
                url_name=NOTES_URL,
                icon="calendar",
                context=lambda *, request, actor, organization_id: False,
            )
        )
        # 6 user_menu shortcuts -> only first 5 by (order, name).
        for idx in range(1, 7):
            contribute(
                SlotContribution(
                    slot=USER_MENU_SLOT.name,
                    name=f"{APP}.u_{idx}",
                    owner_app=APP,
                    label=f"Conta {idx}",
                    order=idx * 10,
                    url_name=NOTES_URL,
                    icon="documents",
                    table_key=NOTE_TABLE,
                )
            )
        response = _login(scenario.member).get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk}))
        assert response.status_code == 200
        html = response.content.decode()
        group = _header_shortcuts_block(html)
        assert "Cab A" in group and "Cab B" in group
        assert "Cab C" not in group and "Cab D" not in group
        assert "Cab Oculto" not in group and "Cab Quebrado" not in group and "Cab Desligado" not in group
        assert group.index("Cab A") < group.index("Cab B")

        menu = _user_menu_block(html)
        for idx in range(1, 6):
            assert f"Conta {idx}" in menu
        assert "Conta 6" not in menu

    # Pure limit check without a disabled entry consuming a slot: first 3 of 4 appear in order.
    with isolated_slots():
        for order, slug, label in (
            (20, "lim_b", "Lim B"),
            (10, "lim_a", "Lim A"),
            (30, "lim_c", "Lim C"),
            (40, "lim_d", "Lim D"),
        ):
            contribute(
                SlotContribution(
                    slot=HEADER_SLOT.name,
                    name=f"{APP}.{slug}",
                    owner_app=APP,
                    label=label,
                    order=order,
                    url_name=NOTES_URL,
                    icon="calendar",
                    table_key=NOTE_TABLE,
                )
            )
        html = (
            _login(scenario.member)
            .get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk}))
            .content.decode()
        )
        group = _header_shortcuts_block(html)
        assert "Lim A" in group and "Lim B" in group and "Lim C" in group and "Lim D" not in group
        assert group.index("Lim A") < group.index("Lim B") < group.index("Lim C")


def test_global_pages_portal_and_site_mode(scenario):
    with isolated_slots():
        contribute(
            SlotContribution(
                slot=HEADER_SLOT.name,
                name=f"{APP}.header_site",
                owner_app=APP,
                label="Atalho Site",
                url_name=NOTES_URL,
                icon="calendar",
                table_key=NOTE_TABLE,
            )
        )
        contribute(
            SlotContribution(
                slot=USER_MENU_SLOT.name,
                name=f"{APP}.menu_site",
                owner_app=APP,
                label="Menu Site",
                url_name=NOTES_URL,
                icon="documents",
                table_key=NOTE_TABLE,
            )
        )
        with system_context(reason="test:shell-slots-platform"):
            scenario.admin_a.is_staff = scenario.admin_a.is_superuser = True
            scenario.admin_a.save(update_fields=["is_staff", "is_superuser"])
        client = _login(scenario.admin_a)

        # Global pages without organization: no shortcuts.
        for path in (reverse("web:home"), reverse("web:profile"), reverse("platform:overview")):
            page = client.get(path)
            assert page.status_code == 200
            body = page.content.decode()
            assert _header_shortcuts_block(body) == ""
            assert "Menu Site" not in body

        # Organization host (site_mode): shows that organization's shortcuts.
        site = site_client(scenario.member, host_of(scenario.a), FIXTURE_PASSWORD)
        site_html = site.get("/").content.decode()
        assert "Atalho Site" in _header_shortcuts_block(site_html)
        assert "Menu Site" in _user_menu_block(site_html)

        # Portal for external people: never shows member shortcuts.
        portal_world = external_scenario(slug="shell-slots-portal")
        activate_app(APP, portal_world.a.pk)
        portal_client = _login(portal_world.external)
        portal_page = portal_client.get(f"/portal/{portal_world.a.pk}/")
        assert portal_page.status_code == 200
        portal_html = portal_page.content.decode()
        assert "Atalho Site" not in portal_html and "Menu Site" not in portal_html


def test_bare_shortcuts_add_no_extra_queries(scenario):
    client = _login(scenario.member)
    url = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
    # Warm up session/auth queries first.
    assert client.get(url).status_code == 200

    with isolated_slots():
        with CaptureQueriesContext(connection) as baseline:
            assert client.get(url).status_code == 200
        for idx in range(3):
            contribute(
                SlotContribution(
                    slot=HEADER_SLOT.name,
                    name=f"{APP}.q_h_{idx}",
                    owner_app=APP,
                    label=f"QH {idx}",
                    url_name=NOTES_URL,
                    icon="calendar",
                    table_key=NOTE_TABLE,
                )
            )
            contribute(
                SlotContribution(
                    slot=USER_MENU_SLOT.name,
                    name=f"{APP}.q_u_{idx}",
                    owner_app=APP,
                    label=f"QU {idx}",
                    url_name=NOTES_URL,
                    icon="documents",
                    table_key=NOTE_TABLE,
                )
            )
        with CaptureQueriesContext(connection) as with_shortcuts:
            response = client.get(url)
            assert response.status_code == 200
        assert "QH 0" in response.content.decode()
        assert len(with_shortcuts) <= len(baseline)


def test_slot_contract_kit_supports_shell_slots(scenario):
    activate_app(APP, scenario.b.pk)
    # Give member NOTE_TABLE read in B too so precondition of step 5 holds.
    from examples.notes.models import Note
    from skeleton.access.models import Role, TablePermission
    from skeleton.access.policies import table_definition
    from skeleton.testing.service_api import acting_as

    with acting_as(scenario.admin_b, scenario.b):
        member_role = Role.objects.get(code="member", is_builtin=True)
        TablePermission.objects.get_or_create(
            organization_id=scenario.b.pk, role=member_role, table=table_definition(Note), action="read"
        )
    # Treat the test app as project-local (canonical=None, like test_slots_kit.py) so step 0 and step 3
    # run cleanly before the 0.25.0 core release bumps pyproject.toml.
    from dataclasses import replace

    from skeleton.system import app_registry

    original_manifest = app_registry.get_app(APP)
    patched = replace(original_manifest, canonical=None)

    with isolated_slots():
        app_registry._manifests[APP] = patched
        try:
            contribute(
                SlotContribution(
                    slot=HEADER_SLOT.name,
                    name=f"{APP}.contract_header",
                    owner_app=APP,
                    label="Atalho contrato",
                    url_name=NOTES_URL,
                    icon="calendar",
                    table_key=NOTE_TABLE,
                )
            )
            contribute(
                SlotContribution(
                    slot=USER_MENU_SLOT.name,
                    name=f"{APP}.contract_user_menu",
                    owner_app=APP,
                    label="Menu contrato",
                    url_name=NOTES_URL,
                    icon="documents",
                    table_key=NOTE_TABLE,
                )
            )
            expected = tuple(step for step in SLOT_CONTRACT_STEPS if step != 4)
            for name in (f"{APP}.contract_header", f"{APP}.contract_user_menu"):
                steps = assert_slot_contract(
                    name,
                    scenario=scenario,
                    subject_factory=lambda org: {"organization_id": org.pk},
                    allowed_actor=scenario.member,
                    denied_actor=scenario.denied,
                )
                assert steps == expected
        finally:
            app_registry._manifests[APP] = original_manifest
