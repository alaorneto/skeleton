"""The core's step "Equipe" of the setup wizard (#1486): several invitations, each with its own result."""

import pytest
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import clear_url_caches, path, reverse

from skeleton.access.capabilities import APPS_MANAGE
from skeleton.access.models import MemberRole, Role
from skeleton.system.setup_wizard import SetupStep, register_setup_step
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.tenancy.models import Invitation
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from skeleton.testing.registries import isolated_setup_steps
from skeleton.web.setup_wizard import setup_step_context
from skeleton.web.views import tenant_page
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]


@pytest.fixture
def rooms_step(monkeypatch):
    """One step of the example app, so the wizard exists; ``state`` says whether it is done."""
    import sys
    import types

    from django.test import override_settings

    import examples.notes.urls as notes_urls
    from skeleton.conf.urls import application_urls

    @tenant_page(capability=APPS_MANAGE)
    def rooms(request, organization_id):
        frame = setup_step_context(request, organization_id, "example_notes.rooms")
        if isinstance(frame, HttpResponseRedirect):
            return frame
        return render(request, "skeleton/web/setup_wizard_step.html", frame)

    monkeypatch.setattr(
        notes_urls, "urlpatterns", [*notes_urls.urlpatterns, path("setup/rooms/", rooms, name="setup-rooms")]
    )
    urlconf = types.ModuleType("_test_setup_team_urlconf")
    urlconf.urlpatterns = application_urls("config.urls_project")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, urlconf.__name__, urlconf)
    state = {"done": False}
    clear_url_caches()
    with override_settings(ROOT_URLCONF=urlconf.__name__), isolated_setup_steps():
        register_setup_step(
            SetupStep(
                code="example_notes.rooms",
                label="Salas",
                description="Cadastre ao menos uma sala.",
                order=10,
                url_name="example_notes:setup-rooms",
                is_done=lambda actor: state["done"],
                owner_app="example_notes",
            )
        )
        try:
            yield state
        finally:
            clear_url_caches()


def acting(user, organization):
    return tenant_context(organization_id=organization.pk, actor=user, source="test:setup-team")


def lines(*rows, **extra):
    data = {"team-TOTAL_FORMS": str(len(rows)), "team-INITIAL_FORMS": "0", **extra}
    for index, (email, role) in enumerate(rows):
        data[f"team-{index}-email"], data[f"team-{index}-role"] = email, str(role)
    return data


def test_the_team_step_invites_several_people_and_tells_each_result(rooms_step, subtests):
    admin = make_person(email="admin@team.example.test")
    organization = make_organization(owner=admin, slug="team", name="Equipe de teste")
    here = {"organization_id": organization.pk}
    team, setup = reverse("web:setup-team", kwargs=here), reverse("web:organization-setup", kwargs=here)
    home, rooms = reverse("web:dashboard", kwargs=here), reverse("example_notes:setup-rooms", kwargs=here)
    client = login(admin, password=FIXTURE_PASSWORD, csrf=False)
    with acting(admin, organization):
        role = Role.objects.get(code="member", is_builtin=True).pk

    def invited():
        with acting(admin, organization):
            return sorted(Invitation.objects.values_list("email", flat=True))

    with subtests.test("it is the last step, optional, and never blocks nor is blocked"):
        html = client.get(rooms).content.decode()
        assert "Passo 1 de 2" in html and "Fazer depois" in html
        assert client.get(setup)["Location"] == rooms
        assert client.get(team).status_code == 200
        rooms_step["done"] = True
        assert client.get(setup)["Location"] == team
        assert "Passo 2 de 2" in client.get(team).content.decode()

    with subtests.test("one more line keeps what was typed and invites nobody"):
        page = client.post(team, lines(("ana@team.example.test", role), ("", ""), add="1"))
        assert page.status_code == 200 and "ana@team.example.test" in page.content.decode()
        assert page.content.decode().count('type="email"') == 2 and invited() == []

    with subtests.test("nothing written, a wrong address, the same address twice: nothing is sent"):
        assert client.post(team, lines(("", ""), ("", ""))).status_code == 400
        assert client.post(team, lines(("ana", role), ("bia@team.example.test", role))).status_code == 400
        twice = client.post(team, lines(("ana@team.example.test", role), ("ANA@team.example.test", role)))
        assert twice.status_code == 400 and "Este e-mail está em outra linha." in twice.content.decode()
        assert invited() == []

    with subtests.test("a refused line comes back with the reason, the others are sent"):
        page = client.post(team, lines(("ana@team.example.test", role), ("admin@team.example.test", role)))
        html = page.content.decode()
        # 200, never 400: an error answer undoes the whole request, and this one invited somebody.
        assert page.status_code == 200 and invited() == ["ana@team.example.test"]
        assert "Convite enviado para ana@team.example.test." in html
        assert "Esta pessoa já faz parte da organização." in html
        assert 'value="admin@team.example.test"' in html and 'value="ana@team.example.test"' not in html

    with subtests.test("a pending invitation is not repeated in silence"):
        page = client.post(team, lines(("ana@team.example.test", role)))
        assert page.status_code == 400 and invited() == ["ana@team.example.test"]

    with subtests.test("all sent: no address in the URL, and the wizard goes on"):
        done = client.post(team, lines(("bia@team.example.test", role), ("caio@team.example.test", role)))
        assert done.status_code == 302 and done["Location"] == home
        assert invited() == [f"{name}@team.example.test" for name in ("ana", "bia", "caio")]

    with subtests.test("a role nobody offered"):
        assert client.post(team, lines(("davi@team.example.test", organization.pk))).status_code == 400
        assert len(invited()) == 3

    with subtests.test("more lines than allowed"):
        many = [(f"p{number}@team.example.test", role) for number in range(21)]
        assert client.post(team, lines(*many)).status_code == 400 and len(invited()) == 3


def test_the_seats_are_checked_on_each_line(rooms_step, settings):
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = 2
    rooms_step["done"] = True
    admin = make_person(email="admin@seats.example.test")
    organization = make_organization(owner=admin, slug="seats", name="Vagas")
    client = login(admin, password=FIXTURE_PASSWORD, csrf=False)
    with acting(admin, organization):
        role = Role.objects.get(code="member", is_builtin=True).pk
    page = client.post(
        reverse("web:setup-team", kwargs={"organization_id": organization.pk}),
        lines(("ana@seats.example.test", role), ("bia@seats.example.test", role)),
    )
    assert page.status_code == 200 and 'value="bia@seats.example.test"' in page.content.decode()
    with acting(admin, organization):
        assert list(Invitation.objects.values_list("email", flat=True)) == ["ana@seats.example.test"]


def test_who_opens_the_team_step(rooms_step, subtests):
    admin = make_person(email="admin@gate.example.test")
    manager = make_person(email="manager@gate.example.test")
    member = make_person(email="member@gate.example.test")
    organization = make_organization(owner=admin, slug="gate", name="Porta")
    membership = add_member(organization=organization, user=manager)
    add_member(organization=organization, user=member)
    with system_context(reason="test:setup-team", organization_id=organization.pk):
        role = Role.objects.get(code="app_manager", is_builtin=True)
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
    stranger = make_person(email="admin@gate-b.example.test")
    make_organization(owner=stranger, slug="gate-b", name="Outra")
    here = {"organization_id": organization.pk}
    team, rooms = reverse("web:setup-team", kwargs=here), reverse("example_notes:setup-rooms", kwargs=here)
    data = lines(("ana@gate.example.test", role.pk))

    with subtests.test("who may not invite does not see the step"):
        client = login(manager, password=FIXTURE_PASSWORD, csrf=False)
        assert "Passo 1 de 1" in client.get(rooms).content.decode()
        assert client.get(team).status_code == client.post(team, data).status_code == 403

    with subtests.test("a member"):
        assert login(member, password=FIXTURE_PASSWORD, csrf=False).post(team, data).status_code == 403

    with subtests.test("another organization"):
        assert login(stranger, password=FIXTURE_PASSWORD, csrf=False).post(team, data).status_code == 404

    with acting(admin, organization):
        assert not Invitation.objects.exists()


def test_no_app_with_steps_means_no_team_step():
    admin = make_person(email="admin@nosteps.example.test")
    organization = make_organization(owner=admin, slug="nosteps", name="Sem passos")
    client = login(admin, password=FIXTURE_PASSWORD, csrf=False)
    with isolated_setup_steps():
        assert client.get(reverse("web:setup-team", kwargs={"organization_id": organization.pk})).status_code == 404
