"""Roles, groups and invitations changed as one set (#1485): services, versions and refusals."""

import re
from urllib.parse import urlsplit

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory

from tools.security_fixtures import actor_tenant, build_security_fixture


@pytest.fixture
def fixture(skeleton_db):
    return build_security_fixture()


def _role(code):
    from skeleton.access.models import Role

    return Role.objects.get(code=code)


def _custom_role(fixture, code="readers-role", actions=("read",)):
    from skeleton.access.models import Role, TablePermission

    role = Role(organization=fixture.a, code=code, name=code.title())
    role.save()
    for action in actions:
        TablePermission(organization=fixture.a, role=role, table=fixture.table, action=action).save()
    return role


def _people_manager(fixture):
    """Alice becomes a people manager: she administers people, never roles nor groups."""
    from skeleton.access.services import assign_member_role

    with actor_tenant(fixture.admin, fixture.a):
        assign_member_role(
            user=fixture.admin, data={"membership": fixture.alice_membership, "role": _role("people_manager")}
        )


def _set(fixture, membership, *, user=None, roles=(), groups=(), version=None):
    from skeleton.access.assignments import member_access_version, set_member_access

    return set_member_access(
        membership,
        user=user or fixture.admin,
        roles=roles,
        groups=groups,
        expected_version=version or member_access_version(membership),
    )


def test_roles_and_groups_of_a_person_change_together(fixture, subtests):
    from skeleton.access.assignments import member_access_version
    from skeleton.access.models import GroupMember, MemberRole
    from skeleton.access.policies import table_permissions
    from skeleton.common.exceptions import ConcurrentUpdate

    bob = fixture.bob_membership
    with actor_tenant(fixture.admin, fixture.a):
        stale = member_access_version(bob)
        role = _custom_role(fixture)
        with subtests.test("the set replaces what was there"):
            assert _set(fixture, bob, roles=[role]) is True
            assert list(MemberRole.objects.filter(membership=bob).values_list("role__code", flat=True)) == [role.code]
            assert not GroupMember.objects.filter(membership=bob).exists()
            assert table_permissions(fixture.bob) == {(fixture.table.model_label, "read")}
        with subtests.test("the same set writes nothing"):
            before = member_access_version(bob)
            assert _set(fixture, bob, roles=[role]) is False
            assert member_access_version(bob) == before
        with subtests.test("a page opened before the change is refused"):
            with pytest.raises(ConcurrentUpdate):
                _set(fixture, bob, roles=[], version=stale)
            assert MemberRole.objects.filter(membership=bob).count() == 1


def test_who_does_not_manage_access_changes_no_role_nor_group(fixture, subtests):
    from skeleton.access.assignments import add_group_members, save_group, save_role

    _people_manager(fixture)
    with actor_tenant(fixture.alice, fixture.a):
        calls = {
            "person": lambda: _set(fixture, fixture.bob_membership, user=fixture.alice),
            "group": lambda: save_group(None, user=fixture.alice, name="X", description="", roles=()),
            "members": lambda: add_group_members(
                fixture.group, user=fixture.alice, memberships=[fixture.alice_membership]
            ),
            "role": lambda: save_role(
                None, user=fixture.alice, name="X", description="", permissions={}, expected_version=""
            ),
        }
        for name, call in calls.items():
            with subtests.test(name), pytest.raises(PermissionDenied):
                call()


def test_another_organization_reaches_nothing(fixture, subtests):
    from skeleton.access.assignments import member_access_version

    with actor_tenant(fixture.admin, fixture.a):
        version = member_access_version(fixture.bob_membership)
        with subtests.test("a group of B on a person of A"), pytest.raises(ValidationError):
            _set(fixture, fixture.bob_membership, groups=[fixture.foreign_group])
    with actor_tenant(fixture.bob, fixture.b):
        with subtests.test("a person of A from B"), pytest.raises(ValidationError):
            _set(fixture, fixture.bob_membership, user=fixture.bob, version=version)


def test_the_last_administrator_stays(fixture):
    from skeleton.access.models import MemberRole
    from skeleton.access.services import LastAdministrator
    from skeleton.tenancy.models import Membership

    with actor_tenant(fixture.admin, fixture.a):
        admin = Membership.objects.get(user=fixture.admin)
        with pytest.raises(LastAdministrator):
            _set(fixture, admin, roles=[_role("member")])
        assert MemberRole.objects.filter(membership=admin, role__code="organization_admin").exists()


def test_the_preview_answers_with_the_policies_and_leaves_no_trace(fixture):
    from skeleton.access.assignments import member_access_version, preview_member_access
    from skeleton.access.models import MemberRole
    from skeleton.access.overview import compare_access
    from skeleton.audit.models import AuditEvent
    from skeleton.tenancy.context import system_context

    bob = fixture.bob_membership

    def events():
        with system_context(reason="test:preview", organization_id=fixture.a.pk):
            return AuditEvent.objects.count()

    with actor_tenant(fixture.admin, fixture.a):
        role = _custom_role(fixture)
    counted = events()
    with actor_tenant(fixture.admin, fixture.a):
        version = member_access_version(bob)
        preview = preview_member_access(
            bob, user=fixture.admin, roles=[role], groups=[fixture.group], expected_version=version
        )
        changes = compare_access(preview.before, preview.after)
        texts = {(change.kind, change.text) for change in changes}
        assert any(kind == "lose" and "criar" in text for kind, text in texts), texts
        assert not any(kind == "gain" for kind, _ in texts)
        assert member_access_version(bob) == version
        assert list(MemberRole.objects.filter(membership=bob).values_list("role__code", flat=True)) == ["member"]
    assert events() == counted


def test_who_has_no_access_is_told_apart_by_what_the_roles_open(fixture, subtests):
    from skeleton.access.overview import member_access, useful_roles, with_access
    from skeleton.tenancy.models import Membership

    with actor_tenant(fixture.admin, fixture.a):
        empty = _custom_role(fixture, "empty", actions=())
        _set(fixture, fixture.bob_membership, roles=[empty])
        reach = set(Membership.objects.filter(with_access(useful_roles())).values_list("user__email", flat=True))
        with subtests.test("list"):
            assert fixture.admin.email in reach and fixture.alice.email in reach
            assert fixture.bob.email not in reach
        with subtests.test("page"):
            row = next(row for row in member_access(fixture.bob_membership) if fixture.table.model_label in row.keys)
            assert row.blocked and row.access == "Não vê"
            row = next(row for row in member_access(fixture.alice_membership) if fixture.table.model_label in row.keys)
            assert not row.blocked and row.sources_text == "Papel Membro"


def test_a_group_is_born_with_people_and_roles(fixture, subtests):
    from skeleton.access.assignments import add_group_members, group_version, save_group
    from skeleton.access.models import AccessGroup, GroupMember, GroupRole
    from skeleton.common.exceptions import ConcurrentUpdate

    with actor_tenant(fixture.admin, fixture.a):
        role = _custom_role(fixture)
        first = save_group(
            None,
            user=fixture.admin,
            name="Eventos do ano",
            description="",
            roles=[role],
            members=[fixture.bob_membership],
        )
        with subtests.test("code from the name"):
            assert first.code == "eventos-do-ano"
            again = save_group(None, user=fixture.admin, name="Eventos do ano", description="", roles=())
            assert again.code == "eventos-do-ano-2"
        assert GroupMember.objects.filter(group=first).count() == 1
        with subtests.test("roles change by the difference, with a version"):
            version = group_version(first)
            save_group(first, user=fixture.admin, name="Eventos", description="x", roles=(), expected_version=version)
            assert not GroupRole.objects.filter(group=first).exists()
            assert AccessGroup.objects.get(pk=first.pk).name == "Eventos"
            with pytest.raises(ConcurrentUpdate):
                save_group(first, user=fixture.admin, name="Y", description="", roles=[role], expected_version=version)
        with subtests.test("a batch keeps who could enter and says who did not"):
            result = add_group_members(
                first, user=fixture.admin, memberships=[fixture.bob_membership, fixture.alice_membership]
            )
            assert result.done == [fixture.alice_membership]
            assert result.refused == [(fixture.bob_membership, "Esta pessoa já está no grupo Eventos.")]


def test_a_role_keeps_what_its_grid_says(fixture, subtests):
    from skeleton.access.assignments import role_tables, role_version, save_role
    from skeleton.access.models import TablePermission
    from skeleton.common.exceptions import ConcurrentUpdate

    with actor_tenant(fixture.admin, fixture.a):
        tables = role_tables(None)
        assert fixture.table in tables
        role = save_role(
            None,
            user=fixture.admin,
            name="Atendente",
            description="",
            permissions={fixture.table.pk: ["read", "create"]},
            expected_version=role_version(None, tables),
        )

        def held():
            return set(TablePermission.objects.filter(role=role).values_list("action", flat=True))

        assert role.code == "atendente" and held() == {"read", "create"}
        version = role_version(role, role_tables(role))
        with subtests.test("difference"):
            save_role(
                role,
                user=fixture.admin,
                name="Atendente",
                description="",
                permissions={fixture.table.pk: ["read", "audit"]},
                expected_version=version,
            )
            assert held() == {"read", "audit"}
        with subtests.test("stale"), pytest.raises(ConcurrentUpdate):
            save_role(role, user=fixture.admin, name="A", description="", permissions={}, expected_version=version)
        with subtests.test("a table outside the grid"), pytest.raises(ValidationError):
            save_role(
                role,
                user=fixture.admin,
                name="A",
                description="",
                permissions={fixture.group.pk: ["read"]},
                expected_version=role_version(role, role_tables(role)),
            )
        with subtests.test("the administrator's permissions do not change here"):
            admin = _role("organization_admin")
            with pytest.raises(ValidationError):
                save_role(
                    admin,
                    user=fixture.admin,
                    name=admin.name,
                    description="",
                    permissions={fixture.table.pk: ["read"]},
                    expected_version=role_version(admin, role_tables(admin)),
                )


def _invite(fixture, email, *, user=None, role=None, groups=()):
    from skeleton.tenancy.invitations import issue_invitation

    return issue_invitation(
        user=user or fixture.admin,
        email=email,
        role=role or _role("member"),
        groups=groups,
        request=RequestFactory().get("/", HTTP_HOST="testserver"),
    )


def _token(email):
    message = [item for item in mail.outbox if email in item.to][-1]
    path = urlsplit(re.search(r"https?://[^\s<>\"]+/invite/[^\s<>\"]+", message.body).group(0).rstrip(".,)")).path
    return path.rstrip("/").rsplit("/", 1)[-1]


def test_an_invitation_carries_groups_that_apply_on_acceptance(fixture):
    from skeleton.access.models import GroupMember
    from skeleton.tenancy.invitations import accept_invitation
    from skeleton.tenancy.models import InvitationGroup

    with actor_tenant(fixture.admin, fixture.a):
        _invite(fixture, fixture.outsider.email, groups=[fixture.group])
    membership = accept_invitation(
        user=fixture.outsider, organization_id=fixture.a.pk, token=_token(fixture.outsider.email)
    )
    with actor_tenant(fixture.admin, fixture.a):
        assert GroupMember.objects.filter(group=fixture.group, membership=membership).exists()
        assert not InvitationGroup.objects.exists()


def test_a_group_that_became_administrative_is_not_handed_out(fixture):
    from skeleton.access.models import GroupMember
    from skeleton.access.services import assign_group_role
    from skeleton.tenancy.invitations import accept_invitation

    with actor_tenant(fixture.admin, fixture.a):
        _invite(fixture, fixture.outsider.email, groups=[fixture.group])
        assign_group_role(user=fixture.admin, data={"group": fixture.group, "role": _role("people_manager")})
    membership = accept_invitation(
        user=fixture.outsider, organization_id=fixture.a.pk, token=_token(fixture.outsider.email)
    )
    with actor_tenant(fixture.admin, fixture.a):
        assert not GroupMember.objects.filter(membership=membership).exists()


def test_groups_of_an_invitation_are_for_who_manages_access(fixture, subtests):
    from skeleton.access.models import AccessGroup
    from skeleton.access.services import assign_group_role, delete_group
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.invitations import replace_invitation, resend_invitation, revoke_invitation
    from skeleton.tenancy.models import Invitation, InvitationGroup

    _people_manager(fixture)
    request = RequestFactory().get("/", HTTP_HOST="testserver")
    with actor_tenant(fixture.alice, fixture.a):
        with subtests.test("a people manager chooses none"), pytest.raises(PermissionDenied):
            _invite(fixture, "ana@example.test", user=fixture.alice, groups=[fixture.group])
    with actor_tenant(fixture.admin, fixture.a):
        with subtests.test("a group of another organization"), pytest.raises(ValidationError):
            _invite(fixture, "ana@example.test", groups=[fixture.foreign_group])
        invitation = _invite(fixture, "ana@example.test", groups=[fixture.group])
    with actor_tenant(fixture.alice, fixture.a):
        with subtests.test("nor renews one that carries them"), pytest.raises(PermissionDenied):
            resend_invitation(invitation, user=fixture.alice, revision=invitation.revision, request=request)
    with actor_tenant(fixture.admin, fixture.a):
        with subtests.test("resending keeps the groups"):
            again = resend_invitation(invitation, user=fixture.admin, revision=invitation.revision, request=request)
            assert list(InvitationGroup.objects.values_list("invitation_id", flat=True)) == [again.pk]
        with subtests.test("another role replaces the invitation"):
            with pytest.raises(ConcurrentUpdate):
                replace_invitation(again, user=fixture.admin, revision=again.revision + 1, role=_role("member"))
            other = replace_invitation(
                again, user=fixture.admin, revision=again.revision, role=_custom_role(fixture), request=request
            )
            assert list(Invitation.objects.filter(email="ana@example.test")) == [other]
            assert not InvitationGroup.objects.exists()
        with subtests.test("revoking lets the group go"):
            open_one = _invite(fixture, "bia@example.test", groups=[fixture.group])
            revoke_invitation(open_one, user=fixture.admin)
            assert not InvitationGroup.objects.exists()
        with subtests.test("a group may be removed with an invitation open"):
            _invite(fixture, "caio@example.test", groups=[fixture.group])
            empty = AccessGroup(organization=fixture.a, code="empty", name="Empty")
            empty.save()
            _invite(fixture, "davi@example.test", groups=[empty])
            delete_group(empty, user=fixture.admin)
            assert not InvitationGroup.objects.filter(group=empty).exists()
        with subtests.test("an administrative group is never offered to a link"):
            assign_group_role(user=fixture.admin, data={"group": fixture.group, "role": _role("people_manager")})
            with pytest.raises(ValidationError):
                _invite(fixture, "eva@example.test", groups=[fixture.group])


def test_a_former_member_comes_back_with_a_new_role(fixture, subtests):
    from skeleton.access.assignments import bring_back_member
    from skeleton.access.models import GroupMember, MemberRole
    from skeleton.access.services import delete_membership
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.invitations import former_member

    _people_manager(fixture)
    with actor_tenant(fixture.admin, fixture.a):
        delete_membership(fixture.bob_membership, user=fixture.admin)
        with subtests.test("an address never seen here gives nothing"):
            assert former_member(fixture.outsider.email, user=fixture.admin) is None
            assert former_member("nobody@example.test", user=fixture.admin) is None
        former = former_member(fixture.bob.email.upper(), user=fixture.admin)
        assert former.pk == fixture.bob_membership.pk
    with actor_tenant(fixture.bob, fixture.b), subtests.test("organization B does not learn about A"):
        assert former_member(fixture.admin.email, user=fixture.bob) is None
    with actor_tenant(fixture.alice, fixture.a):
        found = former_member(fixture.bob.email, user=fixture.alice)
        with subtests.test("a people manager gives no administrative role"), pytest.raises(PermissionDenied):
            bring_back_member(found, user=fixture.alice, role=_role("people_manager"), expected_revision=found.revision)
        with subtests.test("nor a group"), pytest.raises(PermissionDenied):
            bring_back_member(
                found,
                user=fixture.alice,
                role=_role("member"),
                groups=[fixture.group],
                expected_revision=found.revision,
            )
        with subtests.test("stale"), pytest.raises(ConcurrentUpdate):
            bring_back_member(found, user=fixture.alice, role=_role("member"), expected_revision=1)
    with actor_tenant(fixture.admin, fixture.a):
        role = _custom_role(fixture)
        back = bring_back_member(
            former, user=fixture.admin, role=role, groups=[fixture.group], expected_revision=former.revision
        )
        assert back.is_active and back.deleted_at is None
        assert list(MemberRole.objects.filter(membership=back).values_list("role__code", flat=True)) == [role.code]
        assert GroupMember.objects.filter(membership=back, group=fixture.group).exists()
        with subtests.test("who is here does not come back"), pytest.raises(ValidationError):
            bring_back_member(back, user=fixture.admin, role=role, expected_revision=back.revision)
