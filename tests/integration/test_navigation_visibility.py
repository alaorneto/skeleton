"""An app hides its menu entries from whom has nothing to use in it (#1078); hiding never changes access."""

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.system import navigation_visibility
from skeleton.tenancy.context import system_context, tenant_context

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PASSWORD = "Navigation-visibility-Password!78"
NOTES = "example_notes"


def _login(user):
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


@pytest.fixture
def people():
    from skeleton.access.models import MemberRole, Role, TablePermission
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    owner, organization = bootstrap_identity(
        email="visibility-owner@example.test", organization="visibility", name="Owner", password=PASSWORD
    )
    member, _ = bootstrap_identity(
        email="visibility-member@example.test", organization="visibility-other", name="Member", password=PASSWORD
    )
    with system_context(reason="test:visibility-not-platform"):
        for user in (owner, member):
            user.is_staff = user.is_superuser = False
            user.save(update_fields=["is_staff", "is_superuser"])
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:visibility-member"):
        membership = Membership.objects.create(organization=organization, user=member)
        role = Role.objects.get(code="member")
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
        TablePermission.objects.create(
            organization=organization,
            role=role,
            table=TableDefinition.objects.get(model_label="example_notes.note"),
            action="read",
        )
    return organization, owner, _login(owner), member, _login(member)


def _shows_notes(client, organization):
    """Whether the menu and the home's apps block link to the notes app."""
    html = client.get(reverse("web:dashboard", kwargs={"organization_id": organization.pk})).content.decode()
    url = f'href="/o/{organization.pk}/apps/{NOTES}/"'
    sidebar = html.split('id="org-sidebar"', 1)[1].split("</nav>", 1)[0]
    main = html.split("<main", 1)[1]
    return url in sidebar, url in main


def test_predicate_hides_the_entries_only_from_whom_it_says(people, monkeypatch, subtests):
    organization, owner, owner_client, member, member_client = people
    notes_url = f"/o/{organization.pk}/apps/{NOTES}/"
    before = member_client.get(notes_url).status_code
    with subtests.test("without a predicate the member sees the entry"):
        assert _shows_notes(member_client, organization) == (True, True)
    seen = []

    def only_the_owner(*, actor):
        seen.append(actor.pk)
        return actor.pk == owner.pk

    monkeypatch.setitem(navigation_visibility._predicates, NOTES, only_the_owner)
    with subtests.test("hidden from the member in the menu and the home"):
        assert _shows_notes(member_client, organization) == (False, False)
    with subtests.test("shown to the owner"):
        assert _shows_notes(owner_client, organization) == (True, True)
    with subtests.test("the direct URL answers as before"):
        assert member_client.get(notes_url).status_code == before
    with subtests.test("one evaluation per request"):
        seen.clear()
        _shows_notes(owner_client, organization)
        assert seen == [owner.pk]


@pytest.mark.parametrize("kind", ["raises", "not_boolean", "slow"])
def test_a_failing_or_slow_predicate_shows_the_entries(people, monkeypatch, kind):
    organization, _, _, _, member_client = people

    def predicate(*, actor):
        if kind == "raises":
            raise RuntimeError("app bug")
        if kind == "slow":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(2)")  # cancelled by the budget
            return False
        return None

    monkeypatch.setitem(navigation_visibility._predicates, NOTES, predicate)
    assert _shows_notes(member_client, organization) == (True, True)


def test_the_budget_does_not_leak_into_the_request(people, monkeypatch):
    organization, owner, *_ = people
    monkeypatch.setitem(navigation_visibility._predicates, NOTES, lambda *, actor: True)
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:visibility-timeout"):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('statement_timeout')")
            original = cursor.fetchone()[0]
        assert navigation_visibility.navigation_visible(NOTES, actor=owner) is True
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('statement_timeout')")
            assert cursor.fetchone()[0] == original


def test_registration_rules(monkeypatch):
    monkeypatch.setattr(navigation_visibility, "_predicates", {})

    def predicate(*, actor):
        return True

    navigation_visibility.register_navigation_visibility("acme_projects", predicate)
    navigation_visibility.register_navigation_visibility("acme_projects", predicate)  # the same one: no-op
    with pytest.raises(ImproperlyConfigured):
        navigation_visibility.register_navigation_visibility("acme_projects", lambda *, actor: False)
    with pytest.raises(ImproperlyConfigured):
        navigation_visibility.register_navigation_visibility("acme_other", "not callable")
    assert navigation_visibility.registered_navigation_visibility() == frozenset({"acme_projects"})
