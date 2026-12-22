"""First steps of an organization without apps, one-click activation and readable names (#1077)."""

from dataclasses import replace

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.common import limits as common_limits
from skeleton.system import app_registry
from skeleton.system.administration import application_identity
from skeleton.system.applications import application_state
from skeleton.system.limits import metric_label
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.testing.applications import activate_app, activation_revision, open_app

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app, pytest.mark.closed_app_defaults]
PASSWORD = "First-steps-Password!77"
NOTES = "example_notes"


def _login(user):
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


@pytest.fixture
def admin():
    user, organization = bootstrap_identity(
        email="first-steps@example.test", organization="first-steps", name="First steps", password=PASSWORD
    )
    with system_context(reason="test:first-steps-not-platform"):
        user.is_staff = user.is_superuser = False
        user.save(update_fields=["is_staff", "is_superuser"])
    return user, organization, _login(user)


@pytest.fixture
def member(admin):
    from skeleton.access.models import MemberRole, Role
    from skeleton.tenancy.models import Membership

    owner, organization, _ = admin
    person, _ = bootstrap_identity(
        email="first-steps-member@example.test", organization="first-steps-other", name="Member", password=PASSWORD
    )
    with system_context(reason="test:first-steps-member-not-platform"):
        person.is_staff = person.is_superuser = False
        person.save(update_fields=["is_staff", "is_superuser"])
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:first-steps-member"):
        membership = Membership.objects.create(organization=organization, user=person)
        MemberRole.objects.create(
            organization=organization, membership=membership, role=Role.objects.get(code="member")
        )
    return _login(person)


def _make_platform_admin(user):
    with system_context(reason="test:first-steps-platform"):
        user.refresh_from_db()
        user.is_staff = user.is_superuser = True
        user.save(update_fields=["is_staff", "is_superuser"])


def test_empty_organization_shows_the_first_steps_to_its_administrator(admin, subtests):
    user, organization, client = admin
    home = client.get(reverse("web:dashboard", kwargs={"organization_id": organization.pk})).content.decode()
    apps_url = reverse("application-list", kwargs={"organization_id": organization.pk})
    with subtests.test("steps and links"):
        assert "Comece por aqui" in home
        assert f'href="{apps_url}"' in home
        assert (
            reverse("web:access-list", kwargs={"organization_id": organization.pk, "resource": "invitations"}) in home
        )
    with subtests.test("no platform link for an organization administrator only"):
        assert "/platform/" not in home.split('id="apps-getting-started"', 1)[1].split("</section>", 1)[0]
    with subtests.test("the apps page shows the same steps"):
        assert "Comece por aqui" in client.get(apps_url).content.decode()
    with subtests.test("platform administrator gets the link to release the apps"):
        _make_platform_admin(user)
        again = client.get(reverse("web:dashboard", kwargs={"organization_id": organization.pk})).content.decode()
        assert reverse("platform:organization", kwargs={"sysid": organization.pk}) in again


def test_member_is_told_to_ask_and_an_organization_with_apps_has_no_card(admin, member):
    _, organization, client = admin
    home_url = reverse("web:dashboard", kwargs={"organization_id": organization.pk})
    member_home = member.get(home_url).content.decode().split("<main", 1)[1]
    assert "Peça a quem administra a organização para liberar os aplicativos." in member_home
    assert "Comece por aqui" not in member_home and "/platform/" not in member_home
    open_app(NOTES)
    activate_app(NOTES, organization.pk)
    assert "Comece por aqui" not in client.get(home_url).content.decode()


def test_one_click_activation_confirms_with_the_app_name(admin):
    user, organization, client = admin
    open_app(NOTES)
    apps_url = reverse("application-list", kwargs={"organization_id": organization.pk})
    page = client.get(apps_url).content.decode()
    activate_url = reverse("application-activate", kwargs={"organization_id": organization.pk, "app_label": NOTES})
    assert f'action="{activate_url}"' in page
    with tenant_context(organization_id=organization.pk, actor=user, source="test:first-steps-revision"):
        revision = activation_revision(NOTES)
    label = app_registry.get_app(NOTES).label
    stale = client.post(activate_url, {"revision": str(revision + 1)}, follow=True)
    assert "mudou em outra aba" in stale.content.decode()
    with tenant_context(organization_id=organization.pk, actor=user, source="test:first-steps-stale"):
        assert application_state(NOTES)["enabled"] is False
    response = client.post(activate_url, {"revision": str(revision)}, follow=True)
    assert f"{label} está ativo." in response.content.decode()
    with tenant_context(organization_id=organization.pk, actor=user, source="test:first-steps-enabled"):
        assert application_state(NOTES)["enabled"] is True
    assert client.get(activate_url).status_code == 405


def test_activation_needs_the_apps_capability(admin, member):
    _, organization, _ = admin
    open_app(NOTES)
    url = reverse("application-activate", kwargs={"organization_id": organization.pk, "app_label": NOTES})
    assert member.post(url, {"revision": "0"}).status_code == 404


def test_dependencies_and_metrics_use_display_names(monkeypatch):
    notes = app_registry.get_app(NOTES)
    identity = application_identity(replace(notes, dependencies=(NOTES, "not_installed_app")))
    assert identity["dependency_labels"] == [notes.label, "not_installed_app"]
    monkeypatch.setattr(common_limits, "_metrics", dict(common_limits._metrics))
    common_limits.register_limit_metric(f"{NOTES}.shared_boards", lambda organization_id: 0)
    common_limits.register_limit_metric(f"{NOTES}.named", lambda organization_id: 0, label="Quadros")
    common_limits.register_limit_metric("missing_app.things", lambda organization_id: 0)
    assert metric_label(f"{NOTES}.shared_boards") == f"{notes.label}: shared boards"
    assert metric_label(f"{NOTES}.named") == "Quadros"
    assert metric_label("missing_app.things") == "missing_app.things"
    assert metric_label("members")  # the core's own metric keeps its label


def test_platform_organization_page_offers_to_release_an_app(admin):
    user, organization, client = admin
    _make_platform_admin(user)
    page = client.get(reverse("platform:organization", kwargs={"sysid": organization.pk})).content.decode()
    assert reverse("platform:app-availability", kwargs={"app_label": NOTES}) in page
    assert "Liberar" in page
