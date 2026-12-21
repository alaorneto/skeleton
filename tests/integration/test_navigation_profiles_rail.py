"""What each person sees in the organization's rail (#1483): gates, variants and numbers, never permissions."""

from dataclasses import replace

import pytest
from django.db import connection
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.system import navigation_counts, navigation_visibility
from skeleton.system.app_registry import MenuVariant, _manifests
from skeleton.tenancy.context import system_context, tenant_context

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PASSWORD = "Navigation-profiles-Password!83"
NOTES = "example_notes"
ROUTE = "example_notes:home"


@pytest.fixture
def people():
    from skeleton.access.models import MemberRole, Role, TablePermission
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    owner, organization = bootstrap_identity(
        email="profiles-owner@example.test", organization="profiles", name="Owner", password=PASSWORD
    )
    member, other = bootstrap_identity(
        email="profiles-member@example.test", organization="profiles-other", name="Member", password=PASSWORD
    )
    with system_context(reason="test:profiles-not-platform"):
        for user in (owner, member):
            user.is_staff = user.is_superuser = False
            user.save(update_fields=["is_staff", "is_superuser"])
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:profiles-member"):
        membership = Membership.objects.create(organization=organization, user=member)
        role = Role.objects.get(code="member")
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
        TablePermission.objects.create(
            organization=organization,
            role=role,
            table=TableDefinition.objects.get(model_label="example_notes.note"),
            action="read",
        )
    clients = []
    for user in (owner, member):
        client = Client()
        assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
        clients.append(client)
    return organization, other, clients[0], clients[1], owner, member


@pytest.fixture
def notes_entry(monkeypatch):
    manifest = _manifests[NOTES]

    def change(**values):
        monkeypatch.setitem(
            _manifests, NOTES, replace(manifest, navigation=(replace(manifest.navigation[0], **values),))
        )

    return change


def rail(client, organization):
    response = client.get(reverse("web:dashboard", kwargs={"organization_id": organization.pk}))
    assert response.status_code == 200
    return response.content.decode().split('id="org-sidebar"', 1)[1].split("</nav>", 1)[0]


def test_a_gate_hides_and_a_variant_renames_the_entry(people, notes_entry, subtests):
    organization, _, owner_client, member_client, *_ = people
    notes_url = f"/o/{organization.pk}/apps/{NOTES}/"
    with subtests.test("the gate hides the entry, and the page answers as before"):
        before = member_client.get(notes_url).status_code
        notes_entry(permission="example_notes.note:update")
        assert notes_url in rail(owner_client, organization)
        assert notes_url not in rail(member_client, organization)
        assert member_client.get(notes_url).status_code == before
    with subtests.test("a capability hides it too"):
        notes_entry(capability="members.view")
        assert notes_url in rail(owner_client, organization)
        assert notes_url not in rail(member_client, organization)
    with subtests.test("who manages and who only reads see different names"):
        notes_entry(
            label="Minhas anotações",
            variants=(MenuVariant(permission="example_notes.note:update", label="Todas as anotações"),),
        )
        assert "Todas as anotações" in rail(owner_client, organization)
        shown = rail(member_client, organization)
        assert "Minhas anotações" in shown and "Todas as anotações" not in shown


def test_a_predicate_may_hide_one_route(people, monkeypatch):
    organization, _, owner_client, member_client, owner, _ = people
    monkeypatch.setitem(navigation_visibility._predicates, ROUTE, lambda *, actor: actor.pk == owner.pk)
    assert f"/apps/{NOTES}/" in rail(owner_client, organization)
    assert f"/apps/{NOTES}/" not in rail(member_client, organization)


def test_the_number_of_an_entry_is_computed_as_the_person_in_the_organization(people, monkeypatch):
    from skeleton.tenancy.context import current_context

    organization, _, owner_client, member_client, owner, _ = people
    seen = []

    def count(*, actor):
        seen.append((actor.pk, current_context().organization_id, current_context().system))
        return 7 if actor.pk == owner.pk else 0

    monkeypatch.setitem(navigation_counts._counts, ROUTE, count)
    assert '<span class="counter" aria-hidden="true">7</span>' in rail(owner_client, organization)
    assert 'class="counter"' not in rail(member_client, organization)  # Zero draws nothing.
    assert seen[0] == (owner.pk, organization.pk, False)


@pytest.mark.parametrize("kind", ["raises", "refuses", "not_a_number", "broken_sql", "slow"])
def test_a_failing_or_slow_count_costs_only_its_number(people, monkeypatch, kind):
    from django.core.exceptions import PermissionDenied

    organization, _, owner_client, *_ = people

    def count(*, actor):
        if kind == "raises":
            raise RuntimeError("app bug")
        if kind == "refuses":
            raise PermissionDenied
        if kind == "not_a_number":
            return "9"
        with connection.cursor() as cursor:
            cursor.execute("SELECT nothing FROM nowhere" if kind == "broken_sql" else "SELECT pg_sleep(2)")
        return 9

    monkeypatch.setitem(navigation_counts._counts, ROUTE, count)
    shown = rail(owner_client, organization)
    assert f"/apps/{NOTES}/" in shown
    assert 'class="counter"' not in shown


def test_counts_share_one_budget_and_leave_the_request_timeout(people, monkeypatch):
    from django.core.exceptions import PermissionDenied

    organization, _, _, _, owner, _ = people

    def refused(*, actor):
        raise PermissionDenied

    monkeypatch.setattr(
        navigation_counts,
        "_counts",
        {"a:refused": refused, "a:good": lambda *, actor: 4, "a:none": lambda *, actor: None},
    )

    def timeout():
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('statement_timeout')")
            return cursor.fetchone()[0]

    with tenant_context(organization_id=organization.pk, actor=owner, source="test:counts"):
        original = timeout()
        names = ["a:refused", "a:good", "a:none", "a:unknown"]
        assert navigation_counts.navigation_counts(names, actor=owner) == {"a:good": 4}
        assert timeout() == original
        monkeypatch.setattr(navigation_counts, "NAVIGATION_COUNTS_BUDGET_MS", 0)
        assert navigation_counts.navigation_counts(["a:good"], actor=owner) == {}
    assert navigation_counts.navigation_counts(["a:good"], actor=owner) == {}  # No organization: no number.


def test_tasks_are_in_the_rail_with_the_number_of_this_organization(people, settings):
    organization, *_ = people
    client = people[3]
    url = reverse("flows:tasks", kwargs={"organization_id": organization.pk})
    assert url in rail(client, organization)
    settings.SKELETON_NAVIGATION_TASKS = False
    assert url not in rail(client, organization)
