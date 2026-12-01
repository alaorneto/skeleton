"""Record grants picked and listed by the record's display name, and "Atualizar" with "Ler" (#1075)."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = pytest.mark.needs_example_app

PASSWORD = "Fixture-only-password-2026!"  # noqa: S105 - disposable password of the local test fixture


@pytest.fixture
def fixture(skeleton_db):
    return build_security_fixture()


def _client(user):
    return support.login(user, password=PASSWORD)


def _create(client, organization, data):
    url = reverse("web:access-create", kwargs={"organization_id": organization.pk, "resource": "record-grants"})
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def _grants(fixture):
    from skeleton.access.models import RecordGrant

    with actor_tenant(fixture.admin, fixture.a):
        return sorted(
            (
                (str(grant.record_sysid), grant.action, grant.membership_id, grant.group_id)
                for grant in RecordGrant.objects.all()
            ),
            key=str,
        )


def test_search_finds_only_readable_rows_of_the_organization(fixture, subtests):
    from skeleton.access.record_targets import find_grant_records, grant_record_labels

    with subtests.test("administrator of A: a part of the name finds the note, never B's note"):
        with actor_tenant(fixture.admin, fixture.a):
            assert find_grant_records(fixture.table, "Priv", user=fixture.admin) == [(fixture.private.pk, "Private")]
            assert find_grant_records(fixture.table, "ivat", user=fixture.admin) == [(fixture.private.pk, "Private")]
            assert find_grant_records(fixture.table, "Foreign", user=fixture.admin) == []
            labels = grant_record_labels(
                [(fixture.table, fixture.private.pk), (fixture.table, fixture.foreign.pk)], user=fixture.admin
            )
            assert labels == {(fixture.table.pk, fixture.private.pk): "Private"}
    with subtests.test("a member finds only what they read: Alice's private note stays out for Bob"):
        with actor_tenant(fixture.bob, fixture.a):
            assert find_grant_records(fixture.table, "Private", user=fixture.bob) == []
            assert [label for _, label in find_grant_records(fixture.table, "Shared", user=fixture.bob)] == ["Shared"]
            assert grant_record_labels([(fixture.table, fixture.private.pk)], user=fixture.bob) == {}
    with subtests.test("default deny: a member of B without the table permission searches nothing"):
        with actor_tenant(fixture.alice, fixture.b), pytest.raises(PermissionDenied):
            find_grant_records(fixture.table, "Foreign", user=fixture.alice)
    with subtests.test("a term too short is refused"):
        with actor_tenant(fixture.admin, fixture.a), pytest.raises(ValidationError):
            find_grant_records(fixture.table, "P", user=fixture.admin)


def test_table_not_eligible_for_grants_is_refused(fixture):
    from skeleton.access.record_targets import find_grant_records
    from skeleton.system.models import TableDefinition

    with actor_tenant(fixture.admin, fixture.a):
        technical = TableDefinition.objects.filter(model_label="sk_access.role").first()
        assert technical is not None
        with pytest.raises(ValidationError):
            find_grant_records(technical, "Admin", user=fixture.admin)


def test_html_grant_created_by_name_and_listed_by_name(fixture):
    client = _client(fixture.admin)
    created = _create(
        client,
        fixture.a,
        {
            "table": str(fixture.table.pk),
            "record_sysid": "Priv",
            "grantee": "membership",
            "membership": str(fixture.bob_membership.pk),
            "action": "read",
        },
    )
    assert created.status_code == 302, created.content
    assert _grants(fixture) == [(str(fixture.private.pk), "read", fixture.bob_membership.pk, None)]
    page = client.get(created["Location"])
    html = page.content.decode()
    assert "Acesso concedido a bob@security.example.test: Ler em Private (Anotações)." in html
    row = page.context["rows"].object_list[0]
    assert row["cells"][0]["value"] == "Private"
    assert row["secondary"] == fixture.private.pk
    assert fixture.table.label in [cell["value"] for cell in row["cells"]]
    assert "Ler" in [cell["value"] for cell in row["cells"]]
    assert "Foreign" not in html


def test_html_grant_by_name_asks_to_choose_among_rows_with_the_same_name(fixture):
    from examples.notes.models import Note
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:homonym", organization_id=fixture.a.pk):
        copy = Note(organization=fixture.a, owner=fixture.alice, code="private-2", title="Private copy", body="x")
        copy.save()
    client = _client(fixture.admin)
    data = {
        "table": str(fixture.table.pk),
        "record_sysid": "Private",
        "grantee": "group",
        "group": str(fixture.group.pk),
        "action": "read",
    }
    ambiguous = _create(client, fixture.a, data)
    assert ambiguous.status_code == 400
    field = ambiguous.context["form"].fields["record_sysid"]
    assert {value for value, _ in field.widget.choices if value} == {str(fixture.private.pk), str(copy.pk)}
    assert ambiguous.context["form"].errors["record_sysid"] == [
        "Mais de um registro tem esse nome. Escolha um na lista."
    ]
    assert str(fixture.foreign.pk) not in ambiguous.content.decode()
    assert _grants(fixture) == []
    chosen = _create(client, fixture.a, {**data, "record_sysid": str(copy.pk)})
    assert chosen.status_code == 302
    assert _grants(fixture) == [(str(copy.pk), "read", None, fixture.group.pk)]


def test_html_grant_by_name_never_reaches_another_organization(fixture):
    client = _client(fixture.admin)
    base = {"table": str(fixture.table.pk), "grantee": "group", "group": str(fixture.group.pk), "action": "read"}
    by_name = _create(client, fixture.a, {**base, "record_sysid": "Foreign"})
    assert by_name.status_code == 400
    assert by_name.context["form"].errors["record_sysid"] == ["Nenhum registro com esse nome nesta tabela."]
    by_uuid = _create(client, fixture.a, {**base, "record_sysid": str(fixture.foreign.pk)})
    assert by_uuid.status_code == 400
    for response in (by_name, by_uuid):
        assert "secret body foreign" not in response.content.decode()
    assert _grants(fixture) == []


def test_record_without_readable_name_is_listed_by_uuid(fixture):
    """A grant whose record is gone from the reader's view shows its UUID, without error."""
    from skeleton.access.services import create_record_grant

    with actor_tenant(fixture.admin, fixture.a):
        create_record_grant(
            user=fixture.admin,
            data={
                "table": fixture.table,
                "record_sysid": fixture.private.pk,
                "membership": fixture.bob_membership,
                "action": "read",
            },
        )
        fixture.private.delete()
    page = _client(fixture.admin).get(
        reverse("web:access-list", kwargs={"organization_id": fixture.a.pk, "resource": "record-grants"})
    )
    assert page.status_code == 200
    assert page.context["rows"].object_list[0]["cells"][0]["value"] == str(fixture.private.pk)


def test_update_grant_does_not_read_and_the_form_grants_read_too(fixture, subtests):
    """The rule stays: "Atualizar" grants only itself; the screen offers "Ler" with it (#1075)."""
    from examples.notes.models import Note
    from skeleton.access.policies import authorized_queryset
    from skeleton.access.services import create_record_grant

    with subtests.test("policy: update alone does not give read"):
        with actor_tenant(fixture.admin, fixture.a):
            create_record_grant(
                user=fixture.admin,
                data={
                    "table": fixture.table,
                    "record_sysid": fixture.private.pk,
                    "membership": fixture.bob_membership,
                    "action": "update",
                },
            )
        with actor_tenant(fixture.bob, fixture.a):
            assert authorized_queryset(Note, user=fixture.bob, action="update").filter(pk=fixture.private.pk).exists()
            assert not authorized_queryset(Note, user=fixture.bob).filter(pk=fixture.private.pk).exists()
    client = _client(fixture.admin)
    data = {
        "table": str(fixture.table.pk),
        "record_sysid": "Private",
        "grantee": "membership",
        "membership": str(fixture.bob_membership.pk),
        "action": "delete",
        "include_read": "on",
    }
    with subtests.test("the form grants Ler with Excluir, once"):
        response = _create(client, fixture.a, data)
        assert response.status_code == 302, response.content
        actions = sorted(action for record, action, _, _ in _grants(fixture) if record == str(fixture.private.pk))
        assert actions == ["delete", "read", "update"]
        with actor_tenant(fixture.bob, fixture.a):
            assert authorized_queryset(Note, user=fixture.bob).filter(pk=fixture.private.pk).exists()
    group = {**data, "grantee": "group", "group": str(fixture.group.pk)}
    del group["membership"]

    def group_actions():
        return sorted(action for _, action, _, group_id in _grants(fixture) if group_id == fixture.group.pk)

    with subtests.test("without the box only the chosen action is granted"):
        response = _create(client, fixture.a, {**group, "action": "update", "include_read": ""})
        assert response.status_code == 302
        assert group_actions() == ["update"]
    with subtests.test("Ler already granted is not repeated"):
        assert _create(client, fixture.a, {**group, "action": "read"}).status_code == 302
        response = _create(client, fixture.a, {**group, "action": "delete", "include_read": "on"})
        assert response.status_code == 302
        assert group_actions() == ["delete", "read", "update"]


def test_form_says_what_each_action_grants(fixture):
    client = _client(fixture.admin)
    page = client.get(
        reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "record-grants"})
    )
    html = page.content.decode()
    assert "Alterar o registro. Para vê-lo, é preciso também Ler." in html
    assert 'name="include_read"' in html and 'data-show-when="action=update|delete"' in html
    assert "Ver e alterar o registro." not in html


def test_linked_tables_note_is_empty_without_references(fixture):
    from skeleton.access.record_targets import linked_tables

    with actor_tenant(fixture.admin, fixture.a):
        assert linked_tables(fixture.table, fixture.private.pk, user=fixture.admin) == []
