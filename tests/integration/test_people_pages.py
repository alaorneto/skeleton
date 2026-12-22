"""The pages of people, invitations, groups, roles and record accesses (#1485), through HTTP."""

import re
from urllib.parse import quote

import pytest
from django.core import mail
from django.urls import reverse
from django.utils.html import escape

from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = pytest.mark.needs_example_app

PASSWORD = "Fixture-only-password-2026!"  # noqa: S105 - disposable password of the local test fixture


@pytest.fixture
def fixture(skeleton_db):
    return build_security_fixture()


class Browser:
    def __init__(self, user, organization):
        self.client, self.organization = support.login(user, password=PASSWORD), organization

    def url(self, name, **kwargs):
        return reverse(f"web:{name}", kwargs={"organization_id": self.organization.pk, **kwargs})

    def access(self, resource, page="list", sysid=None):
        return self.url(f"access-{page}", resource=resource, **({"sysid": sysid} if sysid else {}))

    def get(self, url):
        return self.client.get(url)

    def post(self, url, **data):
        return self.client.post(url, {**data, "csrfmiddlewaretoken": self.client.cookies["csrftoken"].value})


def _hidden(response, name):
    tag = re.search(rf'<input[^>]* name="{name}"[^>]*>', response.content.decode())
    assert tag, name
    return re.search(r'value="([^"]*)"', tag.group(0)).group(1)


def _rows(text):
    return text.split("<tbody>", 1)[1].split("<tr>")[1:]


def _text(response):
    return response.content.decode()


def _role(code):
    from skeleton.access.models import Role

    return Role.objects.get(code=code)


def _custom_role(fixture, name="Leitura", actions=("read",)):
    from skeleton.access.models import Role, TablePermission

    with actor_tenant(fixture.admin, fixture.a):
        role = Role(organization=fixture.a, code=name.lower(), name=name)
        role.save()
        for action in actions:
            TablePermission(organization=fixture.a, role=role, table=fixture.table, action=action).save()
        return role


def _people_manager(fixture):
    from skeleton.access.services import assign_member_role

    with actor_tenant(fixture.admin, fixture.a):
        assign_member_role(
            user=fixture.admin, data={"membership": fixture.alice_membership, "role": _role("people_manager")}
        )


def _admin(fixture):
    return Browser(fixture.admin, fixture.a)


def _former(fixture):
    """Bob leaves the organization; his membership stays, inactive."""
    from skeleton.access.services import delete_membership
    from skeleton.tenancy.models import Membership

    with actor_tenant(fixture.admin, fixture.a):
        delete_membership(Membership.objects.get(pk=fixture.bob_membership.pk), user=fixture.admin)


# --- Who may open and write ----------------------------------------------------------------------


def test_every_page_is_closed_to_who_may_not_open_it(fixture, subtests):
    role = _custom_role(fixture)
    bob = Browser(fixture.bob, fixture.a)
    pages = {
        "members": bob.access("memberships"),
        "person": bob.access("memberships", "edit", fixture.alice_membership.pk),
        "copy": bob.url("member-copy", sysid=fixture.alice_membership.pk),
        "tasks": bob.url("member-tasks", sysid=fixture.alice_membership.pk),
        "remove": bob.access("memberships", "delete", fixture.alice_membership.pk),
        "invitations": bob.access("invitations"),
        "invite": bob.access("invitations", "create"),
        "groups": bob.access("groups"),
        "group": bob.access("groups", "edit", fixture.group.pk),
        "group people": bob.url("group-people", sysid=fixture.group.pk),
        "roles": bob.access("roles"),
        "role": bob.access("roles", "edit", role.pk),
        "record accesses": bob.access("record-grants"),
    }
    for name, url in pages.items():
        with subtests.test(f"member without capability: {name}"):
            assert bob.get(url).status_code in (403, 404)
    with subtests.test("member without capability: search and taking someone out"):
        assert bob.post(bob.url("people-search"), q="alice").status_code in (403, 404)
        url = bob.url("group-person", sysid=fixture.group.pk, membership_id=fixture.bob_membership.pk)
        assert bob.post(url, revision=1).status_code in (403, 404)


def test_records_of_another_organization_are_not_found(fixture, subtests):
    from skeleton.tenancy.models import Membership

    with actor_tenant(fixture.bob, fixture.b):
        foreign_member = Membership.objects.get(user=fixture.alice)
        foreign_role = _role("member")
    admin = _admin(fixture)
    pages = {
        "person": admin.access("memberships", "edit", foreign_member.pk),
        "remove": admin.access("memberships", "delete", foreign_member.pk),
        "copy": admin.access("memberships", "edit", fixture.bob_membership.pk) + f"?copy={foreign_member.pk}",
        "bring back": admin.access("invitations", "create") + f"?member={foreign_member.pk}",
        "group": admin.access("groups", "edit", fixture.foreign_group.pk),
        "group people": admin.url("group-people", sysid=fixture.foreign_group.pk),
        "group delete": admin.access("groups", "delete", fixture.foreign_group.pk),
        "role": admin.access("roles", "edit", foreign_role.pk),
    }
    for name, url in pages.items():
        with subtests.test(name):
            assert admin.get(url).status_code == 404


# --- Members -------------------------------------------------------------------------------------


def test_the_member_list_shows_roles_groups_and_who_has_no_access(fixture, subtests):
    from skeleton.access.models import TablePermission

    role = _custom_role(fixture)
    admin = _admin(fixture)
    with actor_tenant(fixture.admin, fixture.a):
        TablePermission.objects.filter(role=fixture.member_role).delete()  # "Membro" opens nothing, as by default.
    text = _text(admin.get(admin.access("memberships")))
    with subtests.test("role, groups and the warning"):
        row = next(part for part in _rows(text) if "bob@security" in part)
        assert "Readers" in row and "Sem acesso ainda" in row and fixture.member_role.name in row
        admins = next(part for part in _rows(text) if "admin@security" in part)
        assert "Sem acesso ainda" not in admins
        assert "Convidar pessoa" in text
    with subtests.test("filters: without access, by group, by role"):
        found = _text(admin.get(admin.access("memberships") + "?state=no_access"))
        assert "bob@security" in found and "alice@security" in found and "admin@security.example.test</a>" not in found
        found = _text(admin.get(admin.access("memberships") + f"?group={fixture.group.pk}"))
        assert "bob@security" in found and "alice@security" not in found
        found = _text(admin.get(admin.access("memberships") + f"?role={role.pk}"))
        assert "Ninguém com esses filtros" in found
    with subtests.test("the search goes by POST and is not repeated in any address"):
        found = _text(admin.post(admin.access("memberships"), q="alice", state="active"))
        assert "alice@security" in found and "bob@security" not in found
        assert not re.search(r'(href|action)="[^"]*alice', found)
    with subtests.test("who left is apart, with the way back"):
        _former(fixture)
        assert "bob@security" not in _text(admin.get(admin.access("memberships")))
        found = _text(admin.get(admin.access("memberships") + "?state=left"))
        assert "bob@security" in found and f"member={fixture.bob_membership.pk}" in found


def test_adding_a_person_goes_to_the_invitation(fixture):
    admin = _admin(fixture)
    response = admin.get(admin.access("memberships", "create"))
    assert response.status_code == 302 and response.url == admin.access("invitations", "create")


# --- One person ----------------------------------------------------------------------------------


def test_the_person_page_explains_each_access(fixture, subtests):
    admin = _admin(fixture)
    with subtests.test("what the policies answer, and through what"):
        text = _text(admin.get(admin.access("memberships", "edit", fixture.bob_membership.pk)))
        assert "O que bob@security.example.test pode fazer" in text
        assert f"Papel {fixture.member_role.name}" in text and "Entrou no grupo Readers" in text
    with subtests.test("a people manager reads the names and changes nothing"):
        _people_manager(fixture)
        alice = Browser(fixture.alice, fixture.a)
        url = alice.access("memberships", "edit", fixture.bob_membership.pk)
        text = _text(alice.get(url))
        assert "Readers" in text and "O que bob" not in text and 'name="roles"' not in text
        assert "Copiar o acesso" not in text
        assert alice.post(url, roles=[], groups=[], version="x").status_code in (403, 404)


def test_a_change_is_shown_before_it_is_saved(fixture, subtests):
    from skeleton.access.models import GroupMember, MemberRole

    role = _custom_role(fixture)
    admin = _admin(fixture)
    url = admin.access("memberships", "edit", fixture.bob_membership.pk)
    page = admin.get(url)
    values = {"roles": [str(role.pk)], "groups": [], "version": _hidden(page, "version")}

    def held():
        with actor_tenant(fixture.admin, fixture.a):
            return (
                set(MemberRole.objects.filter(membership=fixture.bob_membership).values_list("role__code", flat=True)),
                GroupMember.objects.filter(membership=fixture.bob_membership).count(),
            )

    preview = admin.post(url, **values)
    with subtests.test("the first submit only shows the difference"):
        assert preview.status_code == 200 and "O que muda para" in _text(preview)
        assert "Deixa de" in _text(preview) and held() == ({"member"}, 1)
    confirm = _hidden(preview, "confirm")
    with subtests.test("the confirmation covers only the choice it showed"):
        other = admin.post(url, **{**values, "groups": [str(fixture.group.pk)]}, confirm=confirm)
        assert other.status_code == 200 and "O que muda para" in _text(other) and held() == ({"member"}, 1)
    with subtests.test("confirmed, the roles and groups change at once"):
        assert admin.post(url, **values, confirm=confirm).status_code == 302
        assert held() == ({"leitura"}, 0)
    with subtests.test("the same page sent again is stale"):
        response = admin.post(url, **values, confirm=confirm)
        assert response.status_code == 409 and held() == ({"leitura"}, 0)
    with subtests.test("a group of another organization is refused"):
        version = _hidden(admin.get(url), "version")
        response = admin.post(url, roles=[], groups=[str(fixture.foreign_group.pk)], version=version)
        assert response.status_code == 400 and held() == ({"leitura"}, 0)


def test_who_has_no_access_yet_goes_straight_to_the_choice(fixture, subtests):
    from skeleton.access.models import MemberRole, TablePermission

    role = _custom_role(fixture)
    with actor_tenant(fixture.admin, fixture.a):
        TablePermission.objects.filter(role=fixture.member_role).delete()
    admin = _admin(fixture)
    url = admin.access("memberships", "edit", fixture.alice_membership.pk)
    page = admin.get(url)
    text = _text(page)
    with subtests.test("the page says what is missing and offers the roles as cards"):
        assert "não vê nenhum aplicativo" in text and 'type="radio" name="role"' in text
        assert f'value="{fixture.member_role.pk}"' not in text
    version = _hidden(page, "version")
    with subtests.test("nothing chosen is refused"):
        assert admin.post(url, version=version).status_code == 400
    with subtests.test("the administration is never given without the preview"):
        with actor_tenant(fixture.admin, fixture.a):
            top = _role("organization_admin")
        response = admin.post(url, version=version, role=str(top.pk))
        assert response.status_code == 200 and "Passa a poder" in _text(response)
    with subtests.test("a common role is saved at once"):
        assert admin.post(url, version=version, role=str(role.pk)).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert MemberRole.objects.filter(membership=fixture.alice_membership, role=role).exists()


def test_the_last_administrator_keeps_the_role(fixture):
    from skeleton.access.models import MemberRole
    from skeleton.tenancy.models import Membership

    with actor_tenant(fixture.admin, fixture.a):
        me = Membership.objects.get(user=fixture.admin)
    admin = _admin(fixture)
    url = admin.access("memberships", "edit", me.pk)
    response = admin.post(url, roles=[], groups=[], version=_hidden(admin.get(url), "version"))
    assert response.status_code == 409 and "ao menos um administrador" in _text(response)
    remove = admin.access("memberships", "delete", me.pk)
    response = admin.post(remove, revision=_hidden(admin.get(remove), "revision"))
    assert response.status_code == 409 and "ao menos um administrador" in _text(response)
    with actor_tenant(fixture.admin, fixture.a):
        assert MemberRole.objects.filter(membership=me, role__code="organization_admin").exists()


def test_copying_fills_the_form_and_saves_nothing(fixture):
    from skeleton.access.models import GroupMember

    admin = _admin(fixture)
    url = admin.url("member-copy", sysid=fixture.alice_membership.pk)
    assert "Copiar o acesso" in _text(admin.get(url))
    response = admin.post(url, people=[str(fixture.bob_membership.pk)])
    assert response.status_code == 302 and response.url.endswith(f"?copy={fixture.bob_membership.pk}")
    text = _text(admin.get(response.url))
    assert "Nada muda até você salvar" in text
    assert re.search(rf'<option value="{fixture.group.pk}"\s+selected', text)
    with actor_tenant(fixture.admin, fixture.a):
        assert not GroupMember.objects.filter(membership=fixture.alice_membership).exists()


# --- Removal -------------------------------------------------------------------------------------


def test_removing_says_what_is_lost_and_revokes_at_once(fixture, subtests):
    from skeleton.tenancy.models import Membership

    admin = _admin(fixture)
    url = admin.access("memberships", "delete", fixture.bob_membership.pk)
    page = admin.get(url)
    bob = Browser(fixture.bob, fixture.a)
    assert bob.get(bob.url("dashboard")).status_code == 200
    with subtests.test("roles and groups by name, and that it can be undone"):
        text = _text(page)
        assert "Readers" in text and "trazê-la de volta" in text and "não se desfaz" not in text
    with subtests.test("a stale page changes nothing"):
        response = admin.post(url, revision=99)
        assert response.status_code == 409
        with actor_tenant(fixture.admin, fixture.a):
            assert Membership.objects.filter(pk=fixture.bob_membership.pk, is_active=True).exists()
    with subtests.test("removed: the open session stops on the next request"):
        assert admin.post(url, revision=_hidden(page, "revision")).status_code == 302
        assert bob.get(bob.url("dashboard")).status_code in (302, 403, 404)


def test_a_people_manager_does_not_remove_who_administers(fixture):
    from skeleton.tenancy.models import Membership

    _people_manager(fixture)
    alice = Browser(fixture.alice, fixture.a)
    with actor_tenant(fixture.admin, fixture.a):
        target = Membership.objects.get(user=fixture.admin)
    assert "Remover da organização" not in _text(alice.get(alice.access("memberships", "edit", target.pk)))
    url = alice.access("memberships", "delete", target.pk)
    response = alice.post(url, revision=target.revision)
    assert response.status_code in (400, 403)
    with actor_tenant(fixture.admin, fixture.a):
        assert Membership.objects.filter(pk=target.pk, is_active=True).exists()


# --- Invitations ---------------------------------------------------------------------------------


def test_the_invitation_carries_the_role_and_the_groups(fixture, subtests):
    from skeleton.tenancy.models import Invitation, InvitationGroup

    role = _custom_role(fixture)
    admin = _admin(fixture)
    url = admin.access("invitations", "create")
    text = _text(admin.get(url))
    with subtests.test("each role with a line of what it allows"):
        assert "Convida, aprova e remove pessoas" in text and "Acesso a " in text
    with subtests.test("sent"):
        response = admin.post(
            url, email="new@security.example.test", name="Nova", role=str(role.pk), groups=[str(fixture.group.pk)]
        )
        assert response.status_code == 302 and response.url == admin.access("invitations")
        with actor_tenant(fixture.admin, fixture.a):
            invitation = Invitation.objects.get()
            assert invitation.role_id == role.pk
            assert InvitationGroup.objects.filter(invitation=invitation, group=fixture.group).exists()
        assert len(mail.outbox) == 1
    with subtests.test("the list shows situation and never the link"):
        text = _text(admin.get(admin.access("invitations")))
        assert "Vale até" in text and "Readers" in text and "Reenviar" in text
        token = re.search(r"/invitations/[^\s\"]+", mail.outbox[0].body)
        assert token is None or token.group(0) not in text


def test_inviting_says_nothing_about_accounts_elsewhere(fixture):
    """An address with an account in other organizations gets the same answer as one without."""
    admin = _admin(fixture)
    role = _custom_role(fixture)
    url = admin.access("invitations", "create")
    answers = []
    for email in ("outsider@security.example.test", "nobody@security.example.test"):
        response = admin.post(url, email=email, name="", role=str(role.pk))
        page = _text(admin.get(response.url))
        answers.append((response.status_code, response.url, page.count("Convite enviado para " + escape(email))))
    assert answers[0] == answers[1] == (302, admin.access("invitations"), 1)


def test_the_address_of_a_former_member_brings_them_back(fixture, subtests):
    from skeleton.access.models import GroupMember, MemberRole
    from skeleton.tenancy.models import Invitation, Membership

    role = _custom_role(fixture)
    admin = _admin(fixture)
    url = admin.access("invitations", "create")
    with subtests.test("who is here already is told on the field"):
        response = admin.post(url, email="bob@security.example.test", name="", role=str(role.pk))
        assert response.status_code == 400 and "já faz parte da organização" in _text(response)
    _former(fixture)
    page = admin.post(
        url, email="bob@security.example.test", name="", role=str(role.pk), groups=[str(fixture.group.pk)]
    )
    with subtests.test("the same page offers the return, with the choice kept and no email in any address"):
        text = _text(page)
        assert page.status_code == 200 and "de volta" in text and "já fez parte da organização" in text
        assert f'value="{role.pk}"' in text and quote("bob@security.example.test") not in text
        assert not re.search(r'(href|action)="[^"]*bob', text)
        assert not mail.outbox
    with subtests.test("back with the same membership, the role and the group"):
        response = admin.post(
            url,
            member=_hidden(page, "member"),
            revision=_hidden(page, "revision"),
            role=str(role.pk),
            groups=[str(fixture.group.pk)],
        )
        assert response.status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            member = Membership.objects.get(user=fixture.bob)
            assert member.pk == fixture.bob_membership.pk and member.is_active
            assert set(MemberRole.objects.filter(membership=member).values_list("role__name", flat=True)) == {"Leitura"}
            assert GroupMember.objects.filter(membership=member, group=fixture.group).exists()
            assert not Invitation.objects.exists()


def test_a_people_manager_invites_without_groups_or_administration(fixture, subtests):
    from skeleton.tenancy.models import Invitation

    role = _custom_role(fixture)
    _people_manager(fixture)
    alice = Browser(fixture.alice, fixture.a)
    url = alice.access("invitations", "create")
    with actor_tenant(fixture.admin, fixture.a):
        top = _role("organization_admin")
    text = _text(alice.get(url))
    with subtests.test("not offered"):
        assert 'name="groups"' not in text and str(top.pk) not in text and str(role.pk) in text
    with subtests.test("not accepted when sent anyway"):
        email = "x@security.example.test"
        assert alice.post(url, email=email, name="", role=str(top.pk)).status_code == 400
        sent = alice.post(url, email=email, name="", role=str(role.pk), groups=[str(fixture.group.pk)])
        assert sent.status_code == 400
        with actor_tenant(fixture.admin, fixture.a):
            assert not Invitation.objects.exists()


def test_inviting_again_with_another_role_replaces_the_invitation(fixture):
    from skeleton.tenancy.models import Invitation

    first, second = _custom_role(fixture), _custom_role(fixture, name="Escrita", actions=("read", "update"))
    admin = _admin(fixture)
    url = admin.access("invitations", "create")
    admin.post(url, email="new@security.example.test", name="", role=str(first.pk))
    with actor_tenant(fixture.admin, fixture.a):
        old = Invitation.objects.get()
    page = admin.get(url + f"?replace={old.pk}")
    assert page.status_code == 200 and "outro papel" in _text(page)
    stale = admin.post(url, replace=str(old.pk), revision=99, role=str(second.pk))
    assert stale.status_code == 409
    response = admin.post(url, replace=str(old.pk), revision=_hidden(page, "revision"), role=str(second.pk))
    assert response.status_code == 302
    with actor_tenant(fixture.admin, fixture.a):
        invitation = Invitation.objects.get()
        assert invitation.role_id == second.pk and invitation.email == "new@security.example.test"


# --- Groups --------------------------------------------------------------------------------------


def test_a_group_is_born_with_people_and_role(fixture, subtests):
    from skeleton.access.models import AccessGroup, GroupMember, GroupRole

    role = _custom_role(fixture)
    admin = _admin(fixture)
    url = admin.access("groups", "create")
    with subtests.test("the code is not asked"):
        assert 'name="code"' not in _text(admin.get(url))
    response = admin.post(
        url, name="Atendimento", description="Recebe", roles=[str(role.pk)], people=[str(fixture.alice_membership.pk)]
    )
    with subtests.test("created on one page"):
        assert response.status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            group = AccessGroup.objects.get(name="Atendimento")
            assert group.code == "atendimento"
            assert GroupMember.objects.filter(group=group, membership=fixture.alice_membership).exists()
            assert GroupRole.objects.filter(group=group, role=role).exists()
    with subtests.test("the list counts people and names the roles"):
        text = _text(admin.get(admin.access("groups")))
        row = next(part for part in _rows(text) if "Atendimento" in part)
        assert "Leitura" in row and ">1<" in row and "Da organização" in row
    with subtests.test("the page shows people, roles and what it permits"):
        text = _text(admin.get(response.url))
        assert "alice@security" in text and "O que o grupo permite" in text and "Papel Leitura" in text


def test_the_page_of_a_group_changes_it_as_one(fixture, subtests):
    from skeleton.access.models import GroupMember, GroupRole

    role = _custom_role(fixture)
    admin = _admin(fixture)
    url = admin.access("groups", "edit", fixture.group.pk)
    version = _hidden(admin.get(url), "version")
    values = {"name": "Leitores", "description": "Leem", "roles": [str(role.pk)], "version": version}
    with subtests.test("saved"):
        assert admin.post(url, **values).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert GroupRole.objects.filter(group=fixture.group, role=role).exists()
    with subtests.test("stale"):
        assert admin.post(url, **values).status_code == 409
    people = admin.url("group-people", sysid=fixture.group.pk)
    with subtests.test("people enter together; who was there is told apart"):
        members = [str(fixture.alice_membership.pk), str(fixture.bob_membership.pk)]
        response = admin.post(people, people=members)
        assert response.status_code == 302
        text = _text(admin.get(response.url))
        assert "alice@security.example.test entrou no grupo Leitores." in text
        assert "Já no grupo: bob@security.example.test." in text
    with actor_tenant(fixture.admin, fixture.a):
        link = GroupMember.objects.get(group=fixture.group, membership=fixture.alice_membership)
    one = admin.url("group-person", sysid=fixture.group.pk, membership_id=fixture.alice_membership.pk)
    with subtests.test("taken out with the revision the page showed, and put back"):
        admin.post(one, revision=99)
        with actor_tenant(fixture.admin, fixture.a):
            assert GroupMember.objects.filter(pk=link.pk).exists()
        admin.post(one, revision=link.revision)
        with actor_tenant(fixture.admin, fixture.a):
            assert not GroupMember.objects.filter(group=fixture.group, membership=fixture.alice_membership).exists()
        admin.post(one, action="add")
        with actor_tenant(fixture.admin, fixture.a):
            assert GroupMember.objects.filter(group=fixture.group, membership=fixture.alice_membership).exists()


def test_a_group_goes_only_when_nobody_uses_it(fixture, subtests):
    from skeleton.access.models import AccessGroup, GroupMember
    from skeleton.records.services import change_record_access

    admin = _admin(fixture)
    url = admin.access("groups", "delete", fixture.group.pk)
    page = admin.get(url)
    with subtests.test("with people the page says what to do first and has no button"):
        assert "Tire todas as pessoas" in _text(page) and "btn-danger" not in _text(page).split("<form")[-1]
        assert admin.post(url, revision=_hidden(page, "revision")).status_code == 409
    with subtests.test("empty, it goes"):
        with actor_tenant(fixture.admin, fixture.a):
            GroupMember.objects.get(group=fixture.group).delete()
        assert "registros compartilhados com ele" in _text(admin.get(url))  # A note shown to the group.
        assert admin.post(url, revision=_hidden(admin.get(url), "revision")).status_code == 409
        with actor_tenant(fixture.admin, fixture.a):
            change_record_access(
                fixture.grouped, user=fixture.admin, data={"visibility": "private", "owning_group": None}
            )
        assert admin.post(url, revision=_hidden(admin.get(url), "revision")).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert not AccessGroup.objects.filter(pk=fixture.group.pk).exists()


# --- Roles ---------------------------------------------------------------------------------------


def test_a_role_is_a_grid(fixture, subtests):
    from skeleton.access.models import Role, TablePermission

    admin = _admin(fixture)
    url = admin.access("roles", "create")
    box = f"{fixture.table.pk}:"
    version = _hidden(admin.get(url), "version")
    response = admin.post(
        url, name="Atendente", description="", version=version, permissions=[box + "read", box + "audit"]
    )
    with subtests.test("created with its permissions"):
        assert response.status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            role = Role.objects.get(name="Atendente")
            assert set(TablePermission.objects.filter(role=role).values_list("action", flat=True)) == {"read", "audit"}
    page = admin.get(response.url)
    with subtests.test("the page shows what is checked"):
        assert re.search(rf'value="{box}read"[^>]* checked', _text(page))
        assert not re.search(rf'value="{box}delete"[^>]* checked', _text(page))
    values = {"name": "Atendente", "description": "Atende", "version": _hidden(page, "version")}
    with subtests.test("unknown boxes are refused"):
        for value in (box + "everything", "x:read"):
            assert admin.post(response.url, **values, permissions=[value]).status_code == 400
    with subtests.test("changed as a set, then stale"):
        assert admin.post(response.url, **values, permissions=[box + "update"]).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert list(TablePermission.objects.filter(role=role).values_list("action", flat=True)) == ["update"]
        assert admin.post(response.url, **values, permissions=[]).status_code == 409
    with subtests.test("the list says what each role allows and who has it"):
        text = _text(admin.get(admin.access("roles")))
        assert "Pode tudo, inclusive plano e segurança" in text and "Atende" in text and "Do sistema" in text
    with subtests.test("the administrator's role has nothing to check"):
        with actor_tenant(fixture.admin, fixture.a):
            top = _role("organization_admin")
        text = _text(admin.get(admin.access("roles", "edit", top.pk)))
        assert "pode tudo" in text and 'name="permissions"' not in text


# --- Accesses to one record ----------------------------------------------------------------------


def test_accesses_to_one_record_are_given_and_taken_together(fixture, subtests):
    from skeleton.access.models import RecordGrant

    admin = _admin(fixture)
    create = admin.access("record-grants", "create")
    response = admin.post(
        create,
        table=str(fixture.table.pk),
        record_sysid="Private",
        grantee="membership",
        membership=str(fixture.bob_membership.pk),
        action="update",
        include_read="on",
    )
    assert response.status_code == 302
    text = _text(admin.get(response.url))
    with subtests.test("one line: the record by name, for whom and what"):
        assert text.count("Retirar<span") == 1 and "Private" in text and "Ver e editar" in text
        assert str(fixture.private.pk) not in text
    with subtests.test("on the person's page too"):
        page = _text(admin.get(admin.access("memberships", "edit", fixture.bob_membership.pk)))
        assert "Só este registro" in page and "Private" in page
    with actor_tenant(fixture.admin, fixture.a):
        grant = RecordGrant.objects.first()
    url = admin.access("record-grants", "delete", grant.pk)
    with subtests.test("a stale page takes nothing"):
        assert admin.post(url, revisions=f"{grant.pk}:{grant.revision}").status_code == 409
        with actor_tenant(fixture.admin, fixture.a):
            assert RecordGrant.objects.count() == 2
    with subtests.test("taken back at once"):
        assert admin.post(url, revisions=_hidden(admin.get(url), "revisions")).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert not RecordGrant.objects.exists()


def test_people_are_found_only_in_this_organization(fixture):
    admin = _admin(fixture)
    found = admin.post(admin.url("people-search"), q="alice")
    assert found.status_code == 200 and str(fixture.alice_membership.pk) in _text(found)
    assert "outsider" not in _text(admin.post(admin.url("people-search"), q="outsider"))


# --- Seats, tasks and pending items ---------------------------------------------------------------


def test_without_seats_the_page_says_the_two_ways_out(fixture, settings):
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = 3
    admin = _admin(fixture)
    text = _text(admin.get(admin.access("invitations", "create")))
    assert "em uso" in text and admin.access("memberships") in text and 'name="email"' not in text
    response = admin.post(
        admin.access("invitations", "create"), email="late@security.example.test", role=str(fixture.member_role.pk)
    )
    assert response.status_code == 409 and not mail.outbox


def test_an_app_says_what_stays_pending_when_someone_leaves(fixture):
    from skeleton.system.app_registry import AppManifest, register_app, unregister_app
    from skeleton.system.slots import Notice, SlotContribution, contribute
    from skeleton.testing.applications import activate_app, open_app
    from skeleton.testing.slots import isolated_slots

    seen = {}
    label = "acme_rooms"

    def pending(*, request, actor, membership_id, user_id):
        seen.update(membership_id=membership_id, user_id=user_id, actor=actor.pk)
        return Notice(tone="warning", title="2 salas reservadas", text="As reservas continuam no nome da pessoa.")

    with isolated_slots():
        register_app(AppManifest(app_label=label, label="Salas", description="Fixture of the people pages"))
        try:
            open_app(label)
            activate_app(label, fixture.a.pk)
            contribute(SlotContribution("skeleton.member_leaving", f"{label}.leaving", label, "Salas", context=pending))
            admin = _admin(fixture)
            text = _text(admin.get(admin.access("memberships", "delete", fixture.bob_membership.pk)))
        finally:
            unregister_app(label)
    assert "2 salas reservadas" in text
    assert seen == {"membership_id": fixture.bob_membership.pk, "user_id": fixture.bob.pk, "actor": fixture.admin.pk}
