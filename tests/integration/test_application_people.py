"""Who uses each app, from the page of the app (#1486), in PostgreSQL with the runtime role.

``example_notes`` offers the profile ``example_notes.reviewers`` (read on its own notes) and declares
one secret and one webhook, so the same app covers who uses it and how it is connected.
"""

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse

from skeleton.access.models import AccessGroup, GroupMember, MemberRole, Role
from skeleton.audit.models import AuditEvent
from skeleton.system.app_secrets import secret_states, secrets_version, write_secrets
from skeleton.system.applications import application_states, configure_application
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.tenancy.models import Membership
from skeleton.testing.applications import activation_revision, grant_table_actions
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person, make_role
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTES, NOTE = "example_notes", "example_notes.note"
PROFILE = "example_notes.reviewers"
TOKEN = "chave-do-provedor-9f3a"


def acting(user, organization):
    return tenant_context(organization_id=organization.pk, actor=user, source="test:application-people")


def switch(user, enabled):
    configure_application(NOTES, user=user, enabled=enabled, configuration={}, revision=activation_revision(NOTES))


@pytest.fixture
def org(settings):
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    admin = make_person(email="admin@uses.example.test")
    ana = make_person(email="ana@uses.example.test", first_name="Ana", last_name="Lima")
    bruno = make_person(email="bruno@uses.example.test", first_name="Bruno", last_name="Reis")
    organization = make_organization(owner=admin, slug="uses", name="Uso")
    members = {person: add_member(organization=organization, user=person) for person in (ana, bruno)}
    with acting(admin, organization):
        switch(admin, False)  # On again below, so the profile is reconciled as in a real activation.
    return organization, admin, ana, bruno, members


def client_of(person):
    return login(person, password=FIXTURE_PASSWORD, csrf=False)


def url(name, organization, app_label=NOTES):
    kwargs = {"organization_id": organization.pk}
    return reverse(name, kwargs={**kwargs, "app_label": app_label} if app_label else kwargs)


def with_capabilities(organization, person, *codes):
    """Give the built-in roles ``codes`` to the person, besides ``member``."""
    with system_context(reason="test:application-people", organization_id=organization.pk):
        membership = Membership.objects.get(user=person)
        for code in codes:
            role = Role.objects.get(code=code, is_builtin=True)
            MemberRole.objects.create(organization=organization, membership=membership, role=role)


def group_of(organization, admin):
    with acting(admin, organization):
        return AccessGroup.objects.get(profile_id=PROFILE)


def text(response):
    return " ".join(response.content.decode().split())


def test_activating_leads_to_who_uses_and_the_page_adds_the_people(org, subtests):
    organization, admin, ana, bruno, members = org
    client = client_of(admin)
    page, people = url("application-admin", organization), url("application-people", organization)
    listing = url("application-list", organization, None)

    with subtests.test("an app that is off offers to activate, and has nobody to choose"):
        assert reverse("application-activate", kwargs={"organization_id": organization.pk, "app_label": NOTES}) in text(
            client.get(listing)
        )
        assert client.get(people).status_code == client.post(people).status_code == 404

    with subtests.test("activating leads straight to who uses"):
        with acting(admin, organization):
            revision = activation_revision(NOTES)
        activate = url("application-activate", organization)
        response = client.post(activate, {"revision": revision}, follow=True)
        assert response.redirect_chain == [(people, 302)]
        html = text(response)
        assert "Anotações está ativo. Falta escolher quem usa." in html
        assert "Revisores de anotações" in html

    with subtests.test("the page of the app says nobody sees it yet"):
        html = text(client.get(page))
        assert "Quem usa" in html and "Ninguém ainda" in html
        assert people in html
        assert "Ninguém ainda" in text(client.get(listing))

    group = group_of(organization, admin)
    with subtests.test("two people at once, and the ones already there are only mentioned"):
        first = client.post(people, {"profile": str(group.pk), "people": [str(members[ana].pk)]}, follow=True)
        assert first.redirect_chain == [(page, 302)]
        assert "Ana Lima já pode usar Anotações." in text(first)
        second = client.post(
            people, {"profile": str(group.pk), "people": [str(members[ana].pk), str(members[bruno].pk)]}, follow=True
        )
        html = text(second)
        assert "Bruno Reis já pode usar Anotações." in html and "Já tinham esse acesso a Anotações: Ana Lima." in html
        with acting(admin, organization):
            assert set(GroupMember.objects.filter(group=group).values_list("membership_id", flat=True)) == {
                members[ana].pk,
                members[bruno].pk,
            }
            assert AuditEvent.objects.filter(model_label="sk_access.groupmember").count() == 2
        assert "2 pessoas" in text(client.get(listing))

    with subtests.test("switching again an app someone uses stays on its page"):
        with acting(admin, organization):
            switch(admin, False)
            revision = activation_revision(NOTES)
        assert client.post(url("application-activate", organization), {"revision": revision})["Location"] == page


def test_who_may_choose_the_people(org, subtests):
    organization, admin, ana, bruno, members = org
    with acting(admin, organization):
        switch(admin, True)
    group = group_of(organization, admin)
    people = url("application-people", organization)
    data = {"profile": str(group.pk), "people": [str(members[bruno].pk)]}
    other_admin = make_person(email="admin@other-uses.example.test")
    other = make_organization(owner=other_admin, slug="other-uses", name="Outra")

    def nobody_added():
        with acting(admin, organization):
            return not GroupMember.objects.filter(group=group).exists()

    with subtests.test("a member has neither the page nor the names"):
        client = client_of(ana)
        assert client.get(people).status_code == client.post(people, data).status_code
        assert client.post(people, data).status_code in (403, 404) and nobody_added()

    with subtests.test("who manages apps but not accesses sees no name and is refused"):
        with_capabilities(organization, ana, "app_manager")
        client = client_of(ana)
        assert client.get(people).status_code == client.post(people, data).status_code == 403
        html = text(client.get(url("application-admin", organization)))
        assert "Quem usa" not in html and people not in html
        assert nobody_added()
        # Activating keeps this person on the page of the app and says who goes on.
        with acting(admin, organization):
            switch(admin, False)
            revision = activation_revision(NOTES)
        response = client.post(url("application-activate", organization), {"revision": revision}, follow=True)
        assert response.redirect_chain == [(url("application-admin", organization), 302)]
        assert "Quem cuida dos acessos escolhe quem usa." in text(response)

    with subtests.test("another organization"):
        client = client_of(other_admin)
        assert client.get(people).status_code == client.post(people, data).status_code == 404
        # In their own organization, with a group and a person of this one.
        with acting(other_admin, other):
            switch(other_admin, False)
            switch(other_admin, True)
        assert client.post(url("application-people", other), data).status_code == 400
        assert nobody_added()

    client = client_of(admin)
    with subtests.test("only the groups of the profiles of this app"):
        with system_context(reason="test:application-people", organization_id=organization.pk):
            own = AccessGroup.objects.create(organization=organization, code="time", name="Time")
        refused = client.post(people, {**data, "profile": str(own.pk)})
        assert refused.status_code == 400
        with acting(admin, organization):
            assert not GroupMember.objects.exists()

    with subtests.test("nobody chosen"):
        assert client.post(people, {"profile": str(group.pk)}).status_code == 400

    with subtests.test("an app that is off, one that does not exist"):
        assert client.get(url("application-people", organization, "acme_unknown")).status_code == 404
        with acting(admin, organization):
            switch(admin, False)
        assert client.get(people).status_code == client.post(people, data).status_code == 404
        assert nobody_added()


def test_who_uses_counts_people_and_not_who_administers(org):
    from skeleton.access.app_users import app_use, people_counts

    organization, admin, ana, _, members = org
    with acting(admin, organization):
        switch(admin, True)
        assert app_use(NOTES).people == people_counts([NOTES])[NOTES] == 0  # The administrator opens every table.
    role = make_role(organization=organization, code="leitura", name="Leitura")
    with acting(admin, organization):
        MemberRole.objects.create(organization=organization, membership=members[ana], role=role)
    grant_table_actions(organization.pk, role_code="leitura", table_key=NOTE, actions=("read",))
    with acting(admin, organization):
        use = app_use(NOTES)
        assert [(item.name, item.people) for item in use.roles] == [("Leitura", 1)]
        assert use.people == people_counts([NOTES])[NOTES] == 1
        assert [(item.profile_id, item.people) for item in use.profiles] == [(PROFILE, 0)]


def test_the_number_of_queries_does_not_grow_with_the_people(org):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    organization, admin, ana, bruno, members = org
    with acting(admin, organization):
        switch(admin, True)
    group = group_of(organization, admin)
    client = client_of(admin)
    pages = (url("application-admin", organization), url("application-list", organization, None))

    def cost():
        totals = []
        for page in pages:
            with CaptureQueriesContext(connection) as found:
                assert client.get(page).status_code == 200
            totals.append(len(found))
        return totals

    cost()
    with acting(admin, organization):
        GroupMember.objects.create(organization=organization, group=group, membership=members[ana])
    one = cost()
    with acting(admin, organization):
        GroupMember.objects.create(organization=organization, group=group, membership=members[bruno])
    assert cost() == one


def test_the_connection_shows_the_state_and_never_the_key(org, subtests):
    organization, admin, ana, _, _ = org
    with acting(admin, organization):
        switch(admin, True)
        version = secrets_version(NOTES)
    client = client_of(admin)
    page, secrets = url("application-admin", organization), url("application-secrets", organization)

    with subtests.test("nothing set: the steps, the address and the field"):
        html = text(client.get(page))
        assert "Falta a chave" in html and "Token do provedor" in html
        assert f"/hooks/{organization.pk}/{NOTES}/provider/" in html

    with subtests.test("refused: get, no value, unknown field, stale version"):
        assert client.get(secrets).status_code == 405
        assert client.post(secrets, {"version": version}).status_code == 400
        extra = {"version": version, "secret_provider_token": TOKEN, "enabled": "0"}
        assert client.post(secrets, extra).status_code == 400
        stale = client.post(secrets, {"version": "0" * 64, "secret_provider_token": TOKEN})
        assert stale.status_code == 409 and TOKEN not in stale.content.decode()
        with acting(admin, organization):
            assert not secret_states(NOTES)["provider_token"]

    with subtests.test("set: the state changes and the value never comes back"):
        done = client.post(secrets, {"version": version, "secret_provider_token": TOKEN}, follow=True)
        assert done.redirect_chain == [(page, 302)]
        html = text(done)
        assert "Chave gravada" in html and "Falta a chave" not in html and TOKEN not in html
        with acting(admin, organization):
            assert secret_states(NOTES)["provider_token"]
        # The page open before that write is stale now.
        assert client.post(secrets, {"version": version, "secret_provider_token": "outra"}).status_code == 409

    with subtests.test("who does not manage apps, and another organization"):
        data = {"version": version, "secret_provider_token": "outra"}
        assert client_of(ana).post(secrets, data).status_code in (403, 404)
        stranger = make_person(email="admin@stranger.example.test")
        other = make_organization(owner=stranger, slug="stranger", name="Outra")
        foreign = client_of(stranger)
        assert foreign.post(secrets, data).status_code == 404
        with acting(stranger, other):
            assert not secret_states(NOTES)["provider_token"]

    with subtests.test("a write in between is not overwritten"):
        with acting(admin, organization):
            seen = secrets_version(NOTES)
            write_secrets(NOTES, user=admin, values={"provider_token": "terceira"})
        assert client.post(secrets, {"version": seen, "secret_provider_token": "quarta"}).status_code == 409


def test_an_app_the_platform_withdrew_takes_no_key(org):
    from skeleton.system.models import AppAvailability

    organization, admin, *_ = org
    with acting(admin, organization):
        switch(admin, True)
        version = secrets_version(NOTES)
    with system_context(reason="test:application-people"):
        for item in AppAvailability.objects.filter(app_label=NOTES):
            item.mode = "selected"
            item.save()
    with acting(admin, organization):
        assert not application_states()[NOTES]["available"]
    client = client_of(admin)
    data = {"version": version, "secret_provider_token": TOKEN}
    assert client.post(url("application-secrets", organization), data).status_code == 404
    assert client.get(url("application-people", organization)).status_code == 404


def test_the_service_says_what_the_members_may_already_do(org):
    """``AccessService.member_table_access``: for who sets up apps or accesses, never a table outside the gateway."""
    from skeleton.service_api.access import AccessService
    from skeleton.service_api.errors import Forbidden, InvalidInput

    organization, admin, ana, _, _ = org
    service = AccessService()
    with acting(admin, organization):
        assert service.member_table_access(actor=admin, table_key=NOTE) == ()
        assert service.grant_member_table_access(actor=admin, table_key=NOTE, actions=("read",)) == ("read",)
        assert service.member_table_access(actor=admin, table_key=NOTE) == ("read",)
        with pytest.raises(InvalidInput):
            service.member_table_access(actor=admin, table_key="sk_access.role")
    with acting(ana, organization), pytest.raises(Forbidden):
        service.member_table_access(actor=ana, table_key=NOTE)
    stranger = make_person(email="admin@service-b.example.test")
    other = make_organization(owner=stranger, slug="service-b", name="Outra")
    with acting(stranger, other):
        assert service.member_table_access(actor=stranger, table_key=NOTE) == ()  # What A gave stays in A.
