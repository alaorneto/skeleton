"""Integration tests for the organization setup wizard and group member service API (#1106).

Runs against PostgreSQL with the runtime role.
"""

from uuid import uuid4

import pytest
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import clear_url_caches, path, reverse

from skeleton.access.capabilities import APPS_MANAGE
from skeleton.access.models import AccessGroup, GroupMember, GroupRole, MemberRole, Role
from skeleton.audit.models import AuditEvent
from skeleton.service_api.access import AccessService
from skeleton.service_api.errors import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.setup_wizard import SetupWizardService
from skeleton.system.applications import configure_application
from skeleton.system.setup_wizard import SetupStep, register_setup_step
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.testing.applications import activation_revision
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from skeleton.testing.registries import isolated_setup_steps
from skeleton.web.setup_wizard import setup_step_context
from skeleton.web.views import tenant_page
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]


def _url(name, organization, **kwargs):
    return reverse(name, kwargs={"organization_id": organization.pk, **kwargs})


@pytest.fixture
def wizard_routes(monkeypatch):
    """Mount two temporary setup wizard step routes on example_notes for testing."""
    import sys
    import types

    from django.test import override_settings

    import examples.notes.urls as notes_urls
    from skeleton.conf.urls import application_urls

    @tenant_page(capability=APPS_MANAGE)
    def step_one(request, organization_id):
        frame = setup_step_context(request, organization_id, "example_notes.step_one")
        if isinstance(frame, HttpResponseRedirect):
            return frame
        return render(request, "skeleton/web/setup_wizard_step.html", frame)

    @tenant_page(capability=APPS_MANAGE)
    def step_two(request, organization_id):
        frame = setup_step_context(request, organization_id, "example_notes.step_two")
        if isinstance(frame, HttpResponseRedirect):
            return frame
        return render(request, "skeleton/web/setup_wizard_step.html", frame)

    extra = [
        path("setup/step-one/", step_one, name="setup-step-one"),
        path("setup/step-two/", step_two, name="setup-step-two"),
    ]
    monkeypatch.setattr(notes_urls, "urlpatterns", [*notes_urls.urlpatterns, *extra])

    urlconf = types.ModuleType("_test_setup_wizard_urlconf")
    urlconf.urlpatterns = application_urls("config.urls_project")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, urlconf.__name__, urlconf)
    clear_url_caches()
    with override_settings(ROOT_URLCONF=urlconf.__name__):
        try:
            yield
        finally:
            clear_url_caches()


def test_wizard_two_steps_flow_home_card_settings_and_authorization(wizard_routes, subtests):
    admin = make_person(email="admin@wizard.example.test")
    member = make_person(email="member@wizard.example.test")
    organization = make_organization(owner=admin, slug="wizard-org", name="Clínica Exemplo")
    add_member(organization=organization, user=member)

    state = {"one": False, "two": False}

    with isolated_setup_steps():
        register_setup_step(
            SetupStep(
                code="example_notes.step_two",
                label="Equipe",
                description="Vincule quem vai operar.",
                order=20,
                url_name="example_notes:setup-step-two",
                is_done=lambda actor: state["two"],
                owner_app="example_notes",
            )
        )
        register_setup_step(
            SetupStep(
                code="example_notes.step_one",
                label="Unidades",
                description="Cadastre a primeira unidade.",
                order=10,
                url_name="example_notes:setup-step-one",
                is_done=lambda actor: state["one"],
                owner_app="example_notes",
            )
        )

        admin_client = login(admin, password=FIXTURE_PASSWORD)
        member_client = login(member, password=FIXTURE_PASSWORD)
        step1_url = _url("example_notes:setup-step-one", organization)
        step2_url = _url("example_notes:setup-step-two", organization)
        entry_url = _url("web:organization-setup", organization)
        dashboard_url = _url("web:dashboard", organization)
        admin_hub_url = _url("web:organization-admin", organization)

        with subtests.test("entry redirects to first pending step"):
            resp = admin_client.get(entry_url)
            assert resp.status_code == 302
            assert resp["Location"] == step1_url

        with subtests.test("locked step redirects back to first pending step"):
            resp = admin_client.get(step2_url)
            assert resp.status_code == 302
            assert resp["Location"] == step1_url

        with subtests.test("step 1 renders trail with link only on current step"):
            resp = admin_client.get(step1_url)
            assert resp.status_code == 200
            html = resp.content.decode()
            assert "Passo 1 de 2" in html
            assert f'href="{step1_url}"' in html
            assert f'href="{step2_url}"' not in html
            assert "Equipe" in html

        with subtests.test("home card shows Passo 1 de 2 for admin and not for member"):
            home = admin_client.get(dashboard_url)
            assert home.status_code == 200
            html = home.content.decode()
            assert "Passo 1 de 2" in html
            assert "Unidades" in html
            assert f'href="{step1_url}"' in html

            member_home = member_client.get(dashboard_url)
            assert member_home.status_code == 200
            assert "Passo 1 de 2" not in member_home.content.decode()
            assert member_client.get(entry_url).status_code == 403

        with subtests.test("settings hub shows Configuração inicial for admin"):
            hub = admin_client.get(admin_hub_url)
            assert hub.status_code == 200
            assert f'href="{entry_url}"' in hub.content.decode()
            assert f'href="{entry_url}"' not in member_client.get(admin_hub_url).content.decode()

        with subtests.test("completing step 1 unlocks step 2 and updates card and trail"):
            state["one"] = True
            resp = admin_client.get(entry_url)
            assert resp.status_code == 302 and resp["Location"] == step2_url

            page = admin_client.get(step2_url)
            assert page.status_code == 200
            html = page.content.decode()
            assert "Passo 2 de 2" in html
            assert f'href="{step1_url}"' in html
            assert f'href="{step2_url}"' in html

            home = admin_client.get(dashboard_url)
            assert "Passo 2 de 2" in home.content.decode()
            assert f'href="{step2_url}"' in home.content.decode()

            with tenant_context(organization_id=organization.pk, actor=admin, source="test:wizard-service"):
                progress = SetupWizardService().progress(actor=admin)
            assert progress.ready is False
            assert progress.completed == 1
            assert progress.total == 2
            assert progress.current_code == "example_notes.step_two"

        with subtests.test("completing all steps hides home card and marks ready"):
            state["two"] = True
            home = admin_client.get(dashboard_url)
            assert "Passo 2 de 2" not in home.content.decode()
            assert "Passo 1 de 2" not in home.content.decode()
            assert "Configure sua organização" not in home.content.decode()

            with tenant_context(organization_id=organization.pk, actor=admin, source="test:wizard-service-ready"):
                progress = SetupWizardService().progress(actor=admin)
            assert progress.ready is True
            assert progress.completed == 2
            assert progress.current_code is None

        with subtests.test("disabling the app hides steps and settings entry"):
            state["one"] = False
            with tenant_context(organization_id=organization.pk, actor=admin, source="test:wizard-disable-app"):
                configure_application(
                    "example_notes",
                    user=admin,
                    enabled=False,
                    configuration={},
                    revision=activation_revision("example_notes"),
                )
            assert admin_client.get(entry_url).status_code == 404
            assert f'href="{entry_url}"' not in admin_client.get(admin_hub_url).content.decode()
            assert "Passo 1 de 2" not in admin_client.get(dashboard_url).content.decode()


def test_access_service_group_members_authorized_denied_isolated_and_protected(subtests):
    admin_a = make_person(email="admin-a@group-svc.example.test")
    member_a = make_person(email="member-a@group-svc.example.test")
    admin_b = make_person(email="admin-b@group-svc.example.test")
    org_a = make_organization(owner=admin_a, slug="group-svc-a", name="Org A")
    org_b = make_organization(owner=admin_b, slug="group-svc-b", name="Org B")
    add_member(organization=org_a, user=member_a)

    with system_context(reason="test:group-svc-setup", organization_id=org_a.pk):
        group_a = AccessGroup.objects.create(organization=org_a, code="recepcao", name="Recepção")
    with system_context(reason="test:group-svc-setup-b", organization_id=org_b.pk):
        group_b = AccessGroup.objects.create(organization=org_b, code="recepcao", name="Recepção B")

    service = AccessService()

    with subtests.test("default deny without access.manage"):
        with tenant_context(organization_id=org_a.pk, actor=member_a, source="test:group-svc-deny"):
            with pytest.raises(Forbidden):
                service.group_members(actor=member_a, group_id=group_a.pk)
            with pytest.raises(Forbidden):
                service.add_group_member(actor=member_a, group_id=group_a.pk, user_id=member_a.pk)
            with pytest.raises(Forbidden):
                service.remove_group_member(
                    actor=member_a, group_id=group_a.pk, user_id=member_a.pk, expected_revision=1
                )

    with subtests.test("tenant A/B isolation returns NotFound for foreign group and InvalidInput for foreign user"):
        with tenant_context(organization_id=org_a.pk, actor=admin_a, source="test:group-svc-isolation"):
            with pytest.raises(NotFound):
                service.group_members(actor=admin_a, group_id=group_b.pk)
            with pytest.raises(NotFound):
                service.add_group_member(actor=admin_a, group_id=group_b.pk, user_id=member_a.pk)
            with pytest.raises(InvalidInput):
                service.add_group_member(actor=admin_a, group_id=group_a.pk, user_id=admin_b.pk)

    with subtests.test("add, idempotency, list, audit, CAS conflict, and remove"):
        with tenant_context(organization_id=org_a.pk, actor=admin_a, source="test:group-svc-lifecycle"):
            assert service.group_members(actor=admin_a, group_id=group_a.pk) == ()

            created = service.add_group_member(actor=admin_a, group_id=group_a.pk, user_id=member_a.pk)
            assert created.group_id == group_a.pk
            assert created.user_id == member_a.pk
            assert created.revision == 1

            # Repeating add is idempotent.
            same = service.add_group_member(actor=admin_a, group_id=group_a.pk, user_id=member_a.pk)
            assert same == created

            listed = service.group_members(actor=admin_a, group_id=group_a.pk)
            assert listed == (created,)

            # Audit event recorded by DB trigger.
            assert AuditEvent.objects.filter(
                model_label="sk_access.groupmember",
                record_sysid=created.sysid,
                operation=AuditEvent.Operation.CREATE,
            ).exists()

            # Stale revision -> Conflict("stale_revision").
            with pytest.raises(Conflict) as stale:
                service.remove_group_member(
                    actor=admin_a,
                    group_id=group_a.pk,
                    user_id=member_a.pk,
                    expected_revision=created.revision + 1,
                )
            assert stale.value.code == "stale_revision"

            # Correct revision removes membership.
            service.remove_group_member(
                actor=admin_a,
                group_id=group_a.pk,
                user_id=member_a.pk,
                expected_revision=created.revision,
            )
            assert service.group_members(actor=admin_a, group_id=group_a.pk) == ()

            # Removing missing link -> NotFound.
            with pytest.raises(NotFound):
                service.remove_group_member(
                    actor=admin_a,
                    group_id=group_a.pk,
                    user_id=member_a.pk,
                    expected_revision=1,
                )
            with pytest.raises(NotFound):
                service.remove_group_member(
                    actor=admin_a,
                    group_id=uuid4(),
                    user_id=member_a.pk,
                    expected_revision=1,
                )

    with subtests.test("last_administrator protection via group removal"):
        # Move admin_a's sole organization_admin role onto a group and remove direct MemberRole.
        with system_context(reason="test:group-svc-last-admin", organization_id=org_a.pk):
            admin_role = Role.objects.get(code="organization_admin", is_builtin=True)
            admin_group = AccessGroup.objects.create(organization=org_a, code="admins", name="Administradores")
            GroupRole.objects.create(organization=org_a, group=admin_group, role=admin_role)
            admin_membership = MemberRole.objects.get(role=admin_role, membership__user=admin_a).membership
            link = GroupMember.objects.create(organization=org_a, group=admin_group, membership=admin_membership)
            MemberRole.objects.filter(role=admin_role, membership=admin_membership).delete()

        with tenant_context(organization_id=org_a.pk, actor=admin_a, source="test:group-svc-last-admin-rm"):
            with pytest.raises(Conflict) as last_admin:
                service.remove_group_member(
                    actor=admin_a,
                    group_id=admin_group.pk,
                    user_id=admin_a.pk,
                    expected_revision=link.revision,
                )
            assert last_admin.value.code == "last_administrator"
