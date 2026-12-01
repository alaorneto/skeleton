"""Invitations with a name, one pending invitation per e-mail, members by e-mail and readable group errors (#1076)."""

import re
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

PASSWORD = "Fixture-only-password-2026!"  # noqa: S105 - disposable password of the local test fixture


@pytest.fixture
def fixture(skeleton_db):
    return build_security_fixture()


def _client(user):
    return support.login(user, password=PASSWORD)


def _post(client, organization, resource, data):
    url = reverse("web:access-create", kwargs={"organization_id": organization.pk, "resource": resource})
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def _invite(fixture, email, *, name=""):
    from skeleton.access.models import Role
    from skeleton.tenancy.invitations import issue_invitation

    request = RequestFactory().get("/", HTTP_HOST="testserver")
    with actor_tenant(fixture.admin, fixture.a):
        return issue_invitation(
            user=fixture.admin, email=email, name=name, role=Role.objects.get(code="member"), request=request
        )


def _invitations(fixture, email):
    from skeleton.tenancy.models import Invitation

    with actor_tenant(fixture.admin, fixture.a):
        return Invitation.objects.filter(email=email).count()


def test_second_pending_invitation_is_refused_and_nothing_is_sent(fixture):
    _invite(fixture, "ana@example.test", name="Ana Souza")
    sent = len(mail.outbox)
    with pytest.raises(ValidationError) as refused:
        _invite(fixture, "ANA@example.test")
    assert refused.value.message_dict == {"email": ["Já existe um convite pendente para este e-mail."]}
    assert _invitations(fixture, "ana@example.test") == 1
    assert len(mail.outbox) == sent
    # The same address in another organization is another invitation.
    from skeleton.access.models import Role
    from skeleton.tenancy.invitations import issue_invitation

    with actor_tenant(fixture.bob, fixture.b):
        request = RequestFactory().get("/", HTTP_HOST="testserver")
        issue_invitation(
            user=fixture.bob, email="ana@example.test", role=Role.objects.get(code="member"), request=request
        )


def test_revoked_or_expired_invitation_does_not_block_a_new_one(fixture, subtests):
    from skeleton.access.models import Role
    from skeleton.tenancy.invitations import revoke_invitation
    from skeleton.tenancy.models import Invitation

    with subtests.test("revoked"):
        first = _invite(fixture, "revoked@example.test")
        with actor_tenant(fixture.admin, fixture.a):
            revoke_invitation(Invitation.objects.get(pk=first.pk), user=fixture.admin)
        _invite(fixture, "revoked@example.test")
        assert _invitations(fixture, "revoked@example.test") == 1  # The revoked one is soft-deleted.
    with subtests.test("expired"):
        with actor_tenant(fixture.admin, fixture.a):
            Invitation(
                organization=fixture.a,
                email="expired@example.test",
                role=Role.objects.get(code="member"),
                token_digest="e" * 64,
                expires_at=timezone.now() - timedelta(days=1),
            ).save()
        _invite(fixture, "expired@example.test")
        assert _invitations(fixture, "expired@example.test") == 2


def test_html_invitation_says_who_and_refuses_a_duplicate(fixture):
    from skeleton.access.models import Role

    with actor_tenant(fixture.admin, fixture.a):
        member = str(Role.objects.get(code="member").pk)
    client = _client(fixture.admin)
    data = {"email": "ana@example.test", "name": "Ana Souza", "role": member}
    sent = _post(client, fixture.a, "invitations", data)
    assert sent.status_code == 302
    listing = client.get(sent["Location"])
    html = listing.content.decode()
    assert "Convite enviado para ana@example.test." in html
    assert "Ana Souza (ana@example.test)" in html
    again = _post(client, fixture.a, "invitations", {**data, "name": ""})
    assert again.status_code == 400
    assert again.context["form"].errors["email"] == ["Já existe um convite pendente para este e-mail."]
    assert _invitations(fixture, "ana@example.test") == 1
    with actor_tenant(fixture.admin, fixture.a):
        from skeleton.tenancy.models import Invitation

        invitation = Invitation.objects.get(email="ana@example.test")
    url = reverse(
        "web:access-delete", kwargs={"organization_id": fixture.a.pk, "resource": "invitations", "sysid": invitation.pk}
    )
    confirm = client.get(url)
    assert "O link do convite para ana@example.test deixa de funcionar." in confirm.content.decode()


def test_invitation_name_fills_the_new_account_and_stays_out_of_the_audit(fixture):
    from skeleton.accounts.models import User
    from skeleton.audit.models import AuditEvent
    from skeleton.tenancy.context import system_context

    invitation = _invite(fixture, "bruno@example.test", name="Bruno  de Lima")
    assert invitation.name == "Bruno de Lima"
    with system_context(reason="test:invitation-audit", organization_id=fixture.a.pk):
        event = AuditEvent.objects.get(record_sysid=invitation.pk, operation="create")
        assert event.changes["name"]["new"] == "[REDACTED]"
        assert "Bruno" not in str(event.changes)
    message = [item for item in mail.outbox if invitation.email in item.to][-1]
    path = urlsplit(re.search(r"https?://[^\s<>\"]+/invite/[^\s<>\"]+", message.body).group(0).rstrip(".,)")).path
    client = Client()
    page = client.get(path)
    assert page.status_code == 200
    assert "Convite para Security A" in page.content.decode()
    assert "Bruno" not in path and "Bruno" not in str(client.session.items())
    signup = client.get("/accounts/signup/")
    assert signup.context["form"].fields["name"].initial == "Bruno de Lima"
    created = client.post(
        "/accounts/signup/",
        {"name": "Bruno de Lima", "email": invitation.email, "password1": PASSWORD, "password2": PASSWORD},
    )
    assert created.status_code == 302, created.content
    user = User.objects.get(email=invitation.email)
    assert (user.first_name, user.last_name) == ("Bruno", "de Lima")
    members = _client(fixture.admin).get(
        reverse("web:access-list", kwargs={"organization_id": fixture.a.pk, "resource": "memberships"})
    )
    assert "Bruno de Lima (bruno@example.test)" in members.content.decode()


def test_signup_keeps_the_name_the_person_typed(fixture):
    from skeleton.accounts.models import User

    invitation = _invite(fixture, "carla@example.test", name="Carla")
    message = [item for item in mail.outbox if invitation.email in item.to][-1]
    path = urlsplit(re.search(r"https?://[^\s<>\"]+/invite/[^\s<>\"]+", message.body).group(0).rstrip(".,)")).path
    client = Client()
    assert client.get(path).status_code == 200
    created = client.post(
        "/accounts/signup/",
        {"name": "Carla Mendes", "email": invitation.email, "password1": PASSWORD, "password2": PASSWORD},
    )
    assert created.status_code == 302
    user = User.objects.get(email=invitation.email)
    assert (user.first_name, user.last_name) == ("Carla", "Mendes")


def test_add_person_by_email_never_tells_whether_an_account_exists(fixture, subtests):
    """Uniform refusal: no account, inactive, service or never a member here answer the same."""
    from skeleton.access.services import delete_membership, member_by_email
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Membership

    with system_context(reason="test:members-by-email"):
        inactive = create_identity(email="inactive@example.test", password=PASSWORD)
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
    client = _client(fixture.admin)
    refusals = {}
    cases = {
        "no account": "nobody@example.test",
        "account elsewhere, never here": fixture.outsider.email,
        "inactive account": "inactive@example.test",
        "not an e-mail": "not-an-address",
    }
    for case, email in cases.items():
        with subtests.test(case):
            response = _post(client, fixture.a, "memberships", {"user": email})
            assert response.status_code == 400
            refusals[case] = (response.context["form"].errors.as_data()["user"][0].message, response.status_code)
            assert email not in response.context["form"].errors.as_text() or case == "not an e-mail"
    assert len(set(refusals.values())) == 1, refusals
    assert "envie um convite" in next(iter(refusals.values()))[0]
    with subtests.test("the page offers the invitation"):
        page = client.get(
            reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "memberships"})
        )
        assert (
            reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "invitations"})
            in page.content.decode()
        )
    with subtests.test("an active member is already here"):
        response = _post(client, fixture.a, "memberships", {"user": fixture.bob.email})
        assert response.status_code == 400
        assert response.context["form"].errors["user"] == ["Esta pessoa já faz parte da organização."]
    with subtests.test("a former member comes back by e-mail"):
        with actor_tenant(fixture.admin, fixture.a):
            delete_membership(Membership.objects.get(pk=fixture.bob_membership.pk), user=fixture.admin)
        response = _post(client, fixture.a, "memberships", {"user": fixture.bob.email.upper(), "is_active": "on"})
        assert response.status_code == 302, response.content
        listing = client.get(response["Location"]).content.decode()
        with actor_tenant(fixture.admin, fixture.a):
            rows = list(Membership.objects.with_deleted().filter(user=fixture.bob).values("is_active", "deleted_at"))
        assert "agora faz parte da organização" in listing, (response["Location"], rows)
        assert rows and rows[0]["is_active"] and rows[0]["deleted_at"] is None, rows
    with subtests.test("organization B's administrator cannot pull A's people either"):
        with actor_tenant(fixture.bob, fixture.b), pytest.raises(ValidationError) as refused:
            member_by_email(fixture.admin.email, user=fixture.bob)
        assert refused.value.message_dict["user"][0] == refusals["no account"][0]
    with subtests.test("default deny: a member without members.manage"):
        from django.core.exceptions import PermissionDenied

        with actor_tenant(fixture.alice, fixture.a), pytest.raises(PermissionDenied):
            member_by_email(fixture.outsider.email, user=fixture.alice)


def test_platform_admin_adds_an_existing_account_by_email(fixture):
    from skeleton.access.services import member_by_email
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:platform-admin"):
        fixture.admin.is_staff = fixture.admin.is_superuser = True
        fixture.admin.save(update_fields=["is_staff", "is_superuser"])
    with actor_tenant(fixture.admin, fixture.a):
        assert member_by_email(fixture.outsider.email, user=fixture.admin) == fixture.outsider


def test_lists_and_selectors_show_name_and_email(fixture):
    from skeleton.accounts.models import UserProfile
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:profile-name"):
        profile = UserProfile.objects.get(user=fixture.bob)
        profile.display_name = "Bob Silva"
        profile.save(update_fields=["display_name"])
    client = _client(fixture.admin)
    expected = "Bob Silva (bob@security.example.test)"
    for resource in ("memberships", "group-members"):
        page = client.get(reverse("web:access-list", kwargs={"organization_id": fixture.a.pk, "resource": resource}))
        assert expected in page.content.decode(), resource
    form = client.get(
        reverse("web:access-create", kwargs={"organization_id": fixture.a.pk, "resource": "group-members"})
    ).context["form"]
    labels = dict(form.fields["membership"].choices)
    assert labels[str(fixture.bob_membership.pk)] == expected


def test_same_person_twice_in_a_group_is_a_readable_conflict(fixture):
    client = _client(fixture.admin)
    data = {"group": str(fixture.group.pk), "membership": str(fixture.bob_membership.pk)}
    response = _post(client, fixture.a, "group-members", data)
    assert response.status_code == 409
    errors = response.context["form"].errors
    assert errors["membership"] == ["Esta pessoa já está no grupo Readers."]
    assert "sk_access" not in response.content.decode()
    added = _post(client, fixture.a, "group-members", {**data, "membership": str(fixture.alice_membership.pk)})
    assert added.status_code == 302
    assert "alice@security.example.test entrou no grupo Readers." in client.get(added["Location"]).content.decode()


def test_api_same_person_twice_in_a_group_answers_409_without_the_constraint(fixture):
    import json

    client = _client(fixture.admin)
    response = client.post(
        reverse("api:access-list", kwargs={"organization_id": fixture.a.pk, "resource": "group-members"}),
        data=json.dumps({"group": str(fixture.group.pk), "membership": str(fixture.bob_membership.pk)}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "integrity_conflict"
    assert body["fields"] == {"membership": ["Esta pessoa já está no grupo Readers."]}
    assert "sk_access" not in response.content.decode()
