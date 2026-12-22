"""Access administration of organization A never reads or links identifiers of organization B (#263)."""

import json

import pytest
from django.db import connection
from django.urls import reverse

from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

PASSWORD = "Fixture-only-password-2026!"


@pytest.fixture
def access(skeleton_db):
    from skeleton.access.models import Role
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Membership

    assert connection.vendor == "postgresql"
    fixture = build_security_fixture()
    with system_context(reason="test:foreign-ids", organization_id=fixture.b.pk):
        foreign_role = Role.objects.get(code="member")
        foreign_membership = Membership.objects.get(user=fixture.alice)
    return fixture, foreign_role, foreign_membership


def login(user):
    return support.login(user, password=PASSWORD)


def post(client, url, data):
    headers = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
    return client.post(url, data=json.dumps(data), content_type="application/json", **headers)


def link_counts(fixture):
    from skeleton.access.models import GroupMember, GroupRole, MemberRole, RecordGrant, TablePermission
    from skeleton.tenancy.context import system_context

    models = (MemberRole, GroupMember, GroupRole, TablePermission, RecordGrant)
    with actor_tenant(fixture.admin, fixture.a):
        in_a = [model.objects.count() for model in models]
    with system_context(reason="test:foreign-counts", organization_id=fixture.b.pk):
        in_b = [model.objects.count() for model in models]
    return in_a, in_b


def test_detail_of_foreign_role_and_group_is_not_found(access):
    fixture, foreign_role, _ = access
    client = login(fixture.admin)
    for resource, sysid in (("roles", foreign_role.pk), ("groups", fixture.foreign_group.pk)):
        url = reverse(
            "api:access-detail", kwargs={"organization_id": fixture.a.pk, "resource": resource, "sysid": sysid}
        )
        assert client.get(url).status_code == 404, resource


def _bodies(fixture, foreign_role, foreign_membership):
    with actor_tenant(fixture.admin, fixture.a):
        from skeleton.access.models import Role

        own_role = Role.objects.get(code="member")
    bob, group, table = str(fixture.bob_membership.pk), str(fixture.group.pk), str(fixture.table.pk)
    role_b, membership_b, group_b = str(foreign_role.pk), str(foreign_membership.pk), str(fixture.foreign_group.pk)
    return [
        ("member-roles", {"membership": bob, "role": role_b}),
        ("member-roles", {"membership": membership_b, "role": str(own_role.pk)}),
        ("group-members", {"group": group_b, "membership": bob}),
        ("group-roles", {"group": group_b, "role": str(own_role.pk)}),
        ("group-roles", {"group": group, "role": role_b}),
        ("table-permissions", {"role": role_b, "table": table, "action": "read"}),
        (
            "record-grants",
            {"table": table, "record_sysid": str(fixture.foreign.pk), "membership": bob, "action": "read"},
        ),
    ]


def test_links_never_accept_foreign_identifiers(access):
    fixture, foreign_role, foreign_membership = access
    before = link_counts(fixture)
    client = login(fixture.admin)
    # B's role shares the builtin code and name with A's; the group and the note are B's alone.
    leaked = (fixture.foreign_group.code, fixture.foreign_group.name, fixture.foreign.title)
    for resource, body in _bodies(fixture, foreign_role, foreign_membership):
        url = reverse("api:access-list", kwargs={"organization_id": fixture.a.pk, "resource": resource})
        response = post(client, url, body)
        assert response.status_code == 400, (resource, body, response.content)
        text = response.content.decode()
        assert not any(value in text for value in leaked), (resource, text)
    assert link_counts(fixture) == before


def test_html_access_form_rejects_foreign_identifier(access):
    fixture, foreign_role, _ = access
    before = link_counts(fixture)
    client = login(fixture.admin)
    url = reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "member-roles"})
    response = client.post(
        url,
        {
            "membership": str(fixture.bob_membership.pk),
            "role": str(foreign_role.pk),
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assert response.status_code == 400  # The form is shown again with the error, not a success redirect.
    assert link_counts(fixture) == before


def _form_post(client, resource, data, organization):
    url = reverse("web:access-create", kwargs={"organization_id": organization.pk, "resource": resource})
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def _option_values(form, name):
    return {str(value) for value, _ in form.fields[name].choices if value != ""}


def test_html_access_forms_list_only_the_organization_items(access, subtests):
    """The access forms offer roles, groups, people and tables of A only (#948), never a typed UUID."""
    from skeleton.access.models import AccessGroup, Role
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Membership

    fixture, foreign_role, foreign_membership = access
    with actor_tenant(fixture.admin, fixture.a):
        own = {
            "role": {str(pk) for pk in Role.objects.values_list("pk", flat=True)},
            "group": {str(pk) for pk in AccessGroup.objects.values_list("pk", flat=True)},
            "membership": {str(pk) for pk in Membership.objects.filter(is_active=True).values_list("pk", flat=True)},
        }
    with system_context(reason="test:foreign-options", organization_id=fixture.b.pk):
        foreign = {str(pk) for pk in Role.objects.values_list("pk", flat=True)}
        foreign |= {str(pk) for pk in AccessGroup.objects.values_list("pk", flat=True)}
        foreign |= {str(pk) for pk in Membership.objects.values_list("pk", flat=True)}
    client = login(fixture.admin)
    cases = {
        "invitations": ("role",),
        "member-roles": ("membership", "role"),
        "group-members": ("group", "membership"),
        "group-roles": ("group", "role"),
        "table-permissions": ("role", "table"),
        "record-grants": ("table", "membership", "group", "role"),
    }
    for resource, names in cases.items():
        with subtests.test(resource=resource):
            url = reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": resource})
            page = client.get(url)
            assert page.status_code == 200
            form = page.context["form"]
            html = page.content.decode()
            for name in names:
                values = _option_values(form, name)
                assert values, (resource, name)
                if name == "table":
                    assert str(fixture.table.pk) in values
                else:
                    assert values <= own[name], (resource, name)
                    assert values & own[name]
                assert not values & foreign
            assert not any(sysid in html for sysid in foreign), resource
            assert page.context["submit_label"] != "Salvar"


def test_html_access_forms_refuse_a_forged_foreign_identifier(access, subtests):
    """A UUID of organization B typed into a list field is refused at the form, nothing is written."""
    fixture, foreign_role, foreign_membership = access
    before = link_counts(fixture)
    client = login(fixture.admin)
    bob, table, note = str(fixture.bob_membership.pk), str(fixture.table.pk), str(fixture.private.pk)
    cases = [
        ("member-roles", {"membership": bob, "role": str(foreign_role.pk)}, "role"),
        ("member-roles", {"membership": str(foreign_membership.pk), "role": str(foreign_role.pk)}, "membership"),
        ("group-members", {"group": str(fixture.foreign_group.pk), "membership": bob}, "group"),
        ("table-permissions", {"role": str(foreign_role.pk), "table": table, "action": "read"}, "role"),
        (
            "record-grants",
            {
                "table": table,
                "record_sysid": note,
                "grantee": "group",
                "group": str(fixture.foreign_group.pk),
                "action": "read",
            },
            "group",
        ),
        ("invitations", {"email": "forged@security.example.test", "role": str(foreign_role.pk)}, "role"),
    ]
    for resource, data, field in cases:
        with subtests.test(resource=resource, field=field):
            response = _form_post(client, resource, data, fixture.a)
            assert response.status_code == 400, (resource, response.status_code)
            assert response.context["form"].errors.get(field), resource
            # What was typed comes back (#957): the e-mail of the invitation stays in the form.
            if "email" in data:
                assert data["email"] in response.content.decode()
    assert link_counts(fixture) == before


def test_html_record_grant_asks_for_one_grantee(access):
    """ "Conceder a" keeps only the chosen target; the chosen one is required (#948)."""
    from skeleton.access.models import RecordGrant

    fixture, _, _ = access
    before = link_counts(fixture)
    client = login(fixture.admin)
    base = {"table": str(fixture.table.pk), "record_sysid": str(fixture.private.pk), "action": "read"}
    page = client.get(
        reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "record-grants"})
    )
    html = page.content.decode()
    assert 'name="grantee"' in html and 'data-show-when="grantee=group"' in html
    missing = _form_post(client, "record-grants", {**base, "grantee": "group"}, fixture.a)
    assert missing.status_code == 400 and missing.context["form"].errors["group"]
    assert link_counts(fixture) == before
    # Without JavaScript every target field is sent: the person typed in is dropped for "Grupo".
    created = _form_post(
        client,
        "record-grants",
        {**base, "grantee": "group", "group": str(fixture.group.pk), "membership": str(fixture.bob_membership.pk)},
        fixture.a,
    )
    assert created.status_code == 302
    with actor_tenant(fixture.admin, fixture.a):
        grant = RecordGrant.objects.get(record_sysid=fixture.private.pk)
        assert (grant.group_id, grant.membership_id, grant.role_id) == (fixture.group.pk, None, None)


@pytest.mark.needs_example_app
def test_record_access_page_speaks_portuguese_and_shows_the_group_for_group(access):
    """ "Gerenciar acesso": translated labels, visibility as cards, the group only for "Grupo" (#945)."""
    fixture, _, _ = access
    client = login(fixture.admin)
    kwargs = {"organization_id": fixture.a.pk, "table_key": "example_notes.note", "sysid": fixture.private.pk}
    page = client.get(reverse("web:record-access", kwargs=kwargs))
    assert page.status_code == 200
    html = page.content.decode()
    for label in ("Responsável", "Visibilidade", "Grupo responsável"):
        assert label in html
    for english in (">Owner", ">Visibility", ">Owning group"):
        assert english not in html
    assert html.count('class="choice-card"') == 3
    assert 'data-show-when="visibility=group"' in html
