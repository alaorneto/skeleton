"""Access profiles declared by apps (#1059): managed roles and groups reconciled on activation.

PostgreSQL with the runtime role. ``example_notes`` offers ``example_notes.clerk`` (permissions on
its own ``example_notes.note``) and contributes ``read`` on that table to ``acme_base.reviewer``,
the profile of a test app with no tables of its own (it offers the role, the notes app fills it).
"""

import json
from dataclasses import replace

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.urls import reverse

from skeleton.access.models import AccessGroup, GroupMember, GroupRole, Role, TablePermission
from skeleton.access.profiles import reconcile_app_profiles
from skeleton.common.exceptions import ManagedRecord
from skeleton.system import app_registry
from skeleton.system.app_registry import AccessProfile, AppManifest, ProfileContribution, ProfilePermission
from skeleton.system.applications import configure_application
from skeleton.tenancy.context import tenant_context
from skeleton.testing.applications import activation_revision, open_app
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTE = "example_notes.note"
CLERK = AccessProfile(
    "example_notes.clerk",
    "Atendente",
    "Registra anotações",
    (ProfilePermission(NOTE, ("read", "create", "update")),),
)
REVIEWER = AccessProfile("acme_base.reviewer", "Revisor", "Revisa o que os outros registram", ())


@pytest.fixture
def profiles(monkeypatch):
    notes = app_registry.get_app("example_notes")
    monkeypatch.setitem(
        app_registry._manifests,
        "example_notes",
        replace(
            notes,
            access_profiles=(CLERK,),
            access_profile_contributions=(ProfileContribution(REVIEWER.id, (ProfilePermission(NOTE, ("read",)),)),),
        ),
    )
    base = AppManifest(
        app_label="acme_base",
        label="Base de teste",
        description="Test app that offers a profile filled by another app.",
        documentation_root=notes.documentation_root,
        default_enabled=False,
        access_profiles=(REVIEWER,),
    )
    app_registry.register_app(base)
    try:
        open_app("acme_base")
        yield
    finally:
        app_registry.unregister_app("acme_base")


@pytest.fixture
def org(profiles):
    admin = make_person(email="admin@profiles.example.test")
    member = make_person(email="member@profiles.example.test")
    organization = make_organization(owner=admin, slug="profiles", name="Perfis")
    add_member(organization=organization, user=member)
    return organization, admin, member


def acting(user, organization):
    return tenant_context(organization_id=organization.pk, actor=user, source="test:profiles")


def switch(user, app_label, enabled):
    configure_application(
        app_label, user=user, enabled=enabled, configuration={}, revision=activation_revision(app_label)
    )


def permissions(profile_id):
    return sorted(
        TablePermission.objects.filter(role__profile_id=profile_id).values_list("table__model_label", "action")
    )


def snapshot():
    return (
        sorted(Role.objects.filter(profile_id__isnull=False).values_list("profile_id", "code", "name", "revision")),
        sorted(AccessGroup.objects.filter(profile_id__isnull=False).values_list("profile_id", "name", "revision")),
        sorted(GroupRole.objects.values_list("group__code", "role__code")),
        sorted(TablePermission.objects.values_list("pk", flat=True)),
    )


def test_activation_creates_the_managed_role_and_group_once(org):
    organization, admin, _ = org
    with acting(admin, organization):
        # Notes was active before the profiles existed (apps_open_by_default): nothing yet.
        assert not Role.objects.filter(profile_id__isnull=False).exists()
        switch(admin, "example_notes", False)
        switch(admin, "example_notes", True)
        role = Role.objects.get(profile_id=CLERK.id)
        group = AccessGroup.objects.get(profile_id=CLERK.id)
        assert (role.code, role.name, role.managed_by_app, role.is_builtin) == (
            "example-notes-clerk",
            "Atendente",
            "example_notes",
            False,
        )
        assert (group.name, group.description, group.managed_by_app) == (
            "Atendente",
            "Registra anotações",
            "example_notes",
        )
        assert GroupRole.objects.filter(group=group, role=role).exists()
        assert permissions(CLERK.id) == [(NOTE, "create"), (NOTE, "read"), (NOTE, "update")]
        # acme_base is not active: its profile has no role, and the contribution stays inert.
        assert not Role.objects.filter(profile_id=REVIEWER.id).exists()
        before = snapshot()
        assert reconcile_app_profiles(organization_id=organization.pk) == []
        assert snapshot() == before  # Idempotent: nothing written, no revision moved.


def test_contribution_follows_the_contributing_app_in_the_same_transaction(org):
    organization, admin, _ = org
    with acting(admin, organization):
        switch(admin, "acme_base", True)  # Notes is already active: its contribution arrives with it.
        assert Role.objects.get(profile_id=REVIEWER.id).managed_by_app == "acme_base"
        assert permissions(REVIEWER.id) == [(NOTE, "read")]
        switch(admin, "example_notes", False)  # The contributor leaves: its permission goes too.
        assert permissions(REVIEWER.id) == []
        assert permissions(CLERK.id) == []  # The owner of clerk left as well.
        switch(admin, "example_notes", True)
        assert permissions(REVIEWER.id) == [(NOTE, "read")]
        switch(admin, "acme_base", False)  # The owner leaves: the contribution has nowhere to go.
        assert permissions(REVIEWER.id) == []
        assert AccessGroup.objects.filter(profile_id=REVIEWER.id).exists()


def test_owner_deactivation_keeps_the_group_and_its_members(org):
    from skeleton.access.capabilities import capabilities_for
    from skeleton.access.policies import authorized_queryset
    from skeleton.access.services import add_group_member, revoke_link
    from skeleton.tenancy.models import Membership

    organization, admin, member = org
    from skeleton.system.registry import get_spec

    model = get_spec(NOTE).model
    with acting(admin, organization):
        reconcile_app_profiles(organization_id=organization.pk)
        group = AccessGroup.objects.get(profile_id=CLERK.id)
        membership = Membership.objects.get(user=member)
        link = add_group_member(user=admin, data={"group": group, "membership": membership})
    with acting(member, organization):
        authorized_queryset(model, user=member, action="create")  # The profile's permission works.
        assert capabilities_for(member) == frozenset()  # A profile never gives administrative power.
    with acting(admin, organization):
        switch(admin, "example_notes", False)
        assert permissions(CLERK.id) == []
        assert GroupMember.objects.filter(pk=link.pk).exists() and AccessGroup.objects.filter(pk=group.pk).exists()
        switch(admin, "example_notes", True)
        assert permissions(CLERK.id) == [(NOTE, "create"), (NOTE, "read"), (NOTE, "update")]
        assert GroupMember.objects.filter(pk=link.pk).exists()
        revoke_link(GroupMember.objects.get(pk=link.pk), user=admin)  # The administrator manages the people.
        assert not GroupMember.objects.filter(group=group).exists()


def test_an_updated_profile_grants_and_revokes_the_difference(org, monkeypatch):
    organization, admin, _ = org
    with acting(admin, organization):
        reconcile_app_profiles(organization_id=organization.pk)
        notes = app_registry.get_app("example_notes")
        changed = replace(CLERK, label="Atendimento", table_permissions=(ProfilePermission(NOTE, ("read", "delete")),))
        monkeypatch.setitem(app_registry._manifests, "example_notes", replace(notes, access_profiles=(changed,)))
        reconcile_app_profiles(organization_id=organization.pk)
        assert permissions(CLERK.id) == [(NOTE, "delete"), (NOTE, "read")]
        assert Role.objects.get(profile_id=CLERK.id).name == "Atendimento"
        assert AccessGroup.objects.get(profile_id=CLERK.id).name == "Atendimento"
        assert permissions(REVIEWER.id) == []  # The contribution left with the new version.


def test_the_administrators_group_with_the_same_name_is_never_taken(org):
    from skeleton.access.services import create_group

    organization, admin, _ = org
    with acting(admin, organization):
        own = create_group(user=admin, data={"code": "atendente", "name": "Atendente", "description": "Nosso"})
        notes = reconcile_app_profiles(organization_id=organization.pk)
        assert len(notes) == 1 and "Atendente (app)" in notes[0]
        managed = AccessGroup.objects.get(profile_id=CLERK.id)
        assert (managed.name, managed.code) == ("Atendente (app)", "example-notes-clerk")
        own.refresh_from_db()
        assert (own.name, own.description, own.revision, own.managed_by_app) == ("Atendente", "Nosso", 1, None)
        assert not GroupRole.objects.filter(group=own).exists()
        assert reconcile_app_profiles(organization_id=organization.pk) == []  # Reported once.


def test_managed_records_refuse_every_change_but_membership(org, subtests):
    from skeleton.access import assignments, services
    from skeleton.access.models import Action
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    organization, admin, member = org
    with acting(admin, organization):
        reconcile_app_profiles(organization_id=organization.pk)
        role, group = Role.objects.get(profile_id=CLERK.id), AccessGroup.objects.get(profile_id=CLERK.id)
        permission = TablePermission.objects.filter(role=role).first()
        group_role = GroupRole.objects.get(group=group)
        table = TableDefinition.objects.get(model_label=NOTE)
        other = services.create_role(user=admin, data={"code": "outro", "name": "Outro"})
        before = snapshot()
        for case, call in (
            ("rename role", lambda: services.update_role(role, user=admin, data={"name": "X"})),
            ("delete role", lambda: services.delete_role(role, user=admin)),
            ("rename group", lambda: services.update_group(group, user=admin, data={"name": "X"})),
            ("delete group", lambda: services.delete_group(group, user=admin)),
            (
                "grant to role",
                lambda: services.grant_table_permission(
                    user=admin, data={"role": role, "table": table, "action": Action.DELETE}
                ),
            ),
            ("revoke from role", lambda: services.revoke_link(permission, user=admin)),
            ("role to group", lambda: services.assign_group_role(user=admin, data={"group": group, "role": other})),
            ("revoke group role", lambda: services.revoke_link(group_role, user=admin)),
        ):
            with subtests.test(case), pytest.raises(ManagedRecord):
                call()
        assert snapshot() == before  # Nothing written by a refused change.
        with subtests.test("the managed role may still be given"):
            membership = Membership.objects.get(user=member)
            services.assign_member_role(user=admin, data={"membership": membership, "role": role})
    with subtests.test("surfaces answer 409"):
        client = login(admin, password=FIXTURE_PASSWORD)
        delete_url = reverse(
            "web:access-delete", kwargs={"organization_id": organization.pk, "resource": "roles", "sysid": role.pk}
        )
        page = client.post(
            delete_url, {"revision": role.revision, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
        )
        assert page.status_code == 409 and "Oferecido por um aplicativo" in page.content.decode()
        api_url = reverse(
            "api:access-detail", kwargs={"organization_id": organization.pk, "resource": "groups", "sysid": group.pk}
        )
        headers = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value, "HTTP_IF_MATCH": f'"{group.revision}"'}
        response = client.patch(api_url, data=json.dumps({"name": "X"}), content_type="application/json", **headers)
        assert response.status_code == 409 and response.json()["code"] == "managed_by_app"
        response = client.delete(api_url, content_type="application/json", **headers)
        assert response.status_code == 409 and response.json()["code"] == "managed_by_app"
        with acting(admin, organization):
            assert snapshot()[:2] == before[:2]
    with subtests.test("the pages of the role and of the group save nothing (#1485)"):
        with acting(admin, organization):  # The current versions: what refuses is the app's ownership.
            versions = (
                assignments.role_version(role, assignments.role_tables(role)),
                assignments.group_version(group),
            )
        for resource, record, extra in (
            ("roles", role, {"permissions": [f"{table.pk}:delete"], "version": versions[0]}),
            ("groups", group, {"roles": [str(other.pk)], "version": versions[1]}),
        ):
            url = reverse(
                "web:access-edit",
                kwargs={"organization_id": organization.pk, "resource": resource, "sysid": record.pk},
            )
            page = client.get(url)
            assert page.status_code == 200 and 'name="name"' not in page.content.decode(), resource
            token = client.cookies["csrftoken"].value
            data = {"name": "X", "description": "", "csrfmiddlewaretoken": token, **extra}
            assert client.post(url, data).status_code == 409, resource
            with acting(admin, organization):
                assert snapshot()[:2] == before[:2], resource


def test_reconciliation_isolates_organizations_and_the_command_is_idempotent(org, capsys):
    organization, admin, _ = org
    other_admin = make_person(email="other@profiles.example.test")
    other = make_organization(owner=other_admin, slug="profiles-other", name="Outra")
    call_command("reconcile_app_profiles", organization="profiles")
    with acting(other_admin, other):
        assert not Role.objects.filter(profile_id__isnull=False).exists()  # B untouched by A's run.
    with acting(admin, organization):
        assert permissions(CLERK.id) == [(NOTE, "create"), (NOTE, "read"), (NOTE, "update")]
        before = snapshot()
    call_command("reconcile_app_profiles")
    call_command("reconcile_app_profiles")
    assert "Organizações reconciliadas" in capsys.readouterr().out
    with acting(admin, organization):
        assert snapshot() == before
    with acting(other_admin, other):
        assert Role.objects.filter(profile_id=CLERK.id).exists()
        assert AccessGroup.objects.get(profile_id=CLERK.id).organization_id == other.pk
    with acting(admin, organization), pytest.raises(PermissionDenied, match="own context"):
        reconcile_app_profiles(organization_id=other.pk)  # One transaction per organization.


def test_profile_group_service_and_the_pages_that_show_profiles(org):
    from skeleton.service_api import errors
    from skeleton.service_api.access import AccessService
    from skeleton.testing.service_api import assert_service_contract

    assert_service_contract(AccessService)
    organization, admin, member = org
    with acting(member, organization):
        assert AccessService().profile_group(actor=member, profile_id=CLERK.id) is None  # Not reconciled yet.
    with acting(admin, organization):
        reconcile_app_profiles(organization_id=organization.pk)
    with acting(member, organization):
        group = AccessService().profile_group(actor=member, profile_id=CLERK.id)
        assert (group.code, group.name) == ("example-notes-clerk", "Atendente")
        assert AccessService().profile_group(actor=member, profile_id="acme_base.unknown") is None
        with pytest.raises(errors.InvalidInput):
            AccessService().profile_group(actor=member, profile_id="not a profile")
    client = login(admin, password=FIXTURE_PASSWORD)
    for resource in ("roles", "groups", "table-permissions", "group-roles"):
        page = client.get(reverse("web:access-list", kwargs={"organization_id": organization.pk, "resource": resource}))
        origin = "Aplicativo Anotações" if resource in ("roles", "groups") else "Oferecido por Anotações"
        assert page.status_code == 200 and origin in page.content.decode(), resource
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:profiles-platform"):
        admin.refresh_from_db()
        admin.is_staff = admin.is_superuser = True
        admin.save(update_fields=["is_staff", "is_superuser"])
    client = login(admin, password=FIXTURE_PASSWORD)
    page = client.get(reverse("platform:app", kwargs={"app_label": "example_notes"})).content.decode()
    assert 'id="app-profiles"' in page and CLERK.id in page and "Atendente" in page
    assert "Contribui para" in page and REVIEWER.id in page and "Revisor" in page
