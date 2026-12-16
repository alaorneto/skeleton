"""Consumer-visible identity transitions through real allauth views and mail links."""

import re
from urllib.parse import urlsplit

import pytest
from django.core import mail
from django.test import Client, RequestFactory, override_settings

from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.tenancy.invitations import issue_invitation

PASSWORD = "Fixture-account-password-2026!493"
NEW_PASSWORD = "Fixture-replacement-password-2026!821"


@pytest.fixture
def local_user(skeleton_db):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:account-flow"):
        user = create_identity(email="flow-user@example.test", password=PASSWORD)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
    return user


def mail_path(fragment, email):
    messages = [message for message in mail.outbox if email in message.to and fragment in message.body]
    assert messages, "The real mail backend must receive a materialized message."
    links = re.findall(r"https?://[^\s<>\"]+", messages[-1].body)
    return urlsplit(next(link for link in links if fragment in link).rstrip(".,)")).path


def test_invitation_signup_uses_fixed_email_verified_proof_and_single_membership(skeleton_db):
    from allauth.account.models import EmailAddress

    from skeleton.access.models import Role
    from skeleton.accounts.models import User, UserProfile
    from skeleton.tenancy.models import Membership

    admin, organization = bootstrap_identity(
        email="invite-owner@example.test", organization="invite-flow", name="Invitation flow", password=PASSWORD
    )
    request = RequestFactory().get("/", HTTP_HOST="testserver")
    with tenant_context(organization_id=organization.pk, actor=admin, source="test:invite-flow"):
        invitation = issue_invitation(
            user=admin, email="invited-flow@example.test", role=Role.objects.get(code="member"), request=request
        )
    path = mail_path("/invite/", invitation.email)
    client = Client()
    assert client.get(path).status_code == 200
    reference = client.session["skeleton_invitation"]
    assert set(reference) == {"organization", "invitation", "digest"}
    response = client.post(
        "/accounts/signup/", {"email": "mass-assignment@example.test", "password1": PASSWORD, "password2": PASSWORD}
    )
    assert response.status_code == 302
    user = User.objects.get(email=invitation.email)
    assert not User.objects.filter(email="mass-assignment@example.test").exists()
    assert EmailAddress.objects.get(user=user, email=user.email).verified
    assert UserProfile.objects.filter(user=user).count() == 1
    assert client.get("/api/v1/me/").status_code == 200
    with tenant_context(organization_id=organization.pk, actor=user, source="test:invite-result"):
        assert Membership.objects.filter(user=user).count() == 1
    assert client.get(path).status_code == 400


def test_public_signup_requires_email_confirmation_and_has_no_organization(skeleton_db):
    from allauth.account.models import EmailAddress

    from skeleton.accounts.models import User
    from skeleton.tenancy.models import Membership

    client = Client()
    with override_settings(SKELETON_PUBLIC_SIGNUP=True):
        response = client.post(
            "/accounts/signup/", {"email": "public-flow@example.test", "password1": PASSWORD, "password2": PASSWORD}
        )
    assert response.status_code == 302
    user = User.objects.get(email="public-flow@example.test")
    address = EmailAddress.objects.get(user=user)
    assert not address.verified
    assert client.get("/api/v1/me/").status_code == 403
    path = mail_path("/accounts/confirm-email/", user.email)
    assert client.get(path).status_code == 200
    # Opening the link confirms nothing and signs nobody in.
    assert client.get("/api/v1/me/").status_code == 403
    confirmed = client.post(path)
    assert confirmed.status_code == 302
    address.refresh_from_db()
    assert address.verified
    assert not Membership.all_objects.filter(user=user).exists()
    # Same browser as the signup: the pending login finishes, no second login (#1117).
    assert not confirmed["Location"].startswith("/accounts/login/")
    assert client.get("/api/v1/me/").status_code == 200


def test_confirming_in_another_browser_verifies_but_does_not_sign_in(skeleton_db):
    """#1117: only the session that signed up is signed in; the link alone never authenticates."""
    from allauth.account.models import EmailAddress

    from skeleton.accounts.models import User

    with override_settings(SKELETON_PUBLIC_SIGNUP=True):
        signup = Client().post(
            "/accounts/signup/", {"email": "other-browser@example.test", "password1": PASSWORD, "password2": PASSWORD}
        )
    assert signup.status_code == 302
    user = User.objects.get(email="other-browser@example.test")
    other = Client()
    path = mail_path("/accounts/confirm-email/", user.email)
    assert other.post(path).status_code == 302
    assert EmailAddress.objects.get(user=user).verified
    assert other.get("/api/v1/me/").status_code == 403


def reset_key_path(client, email):
    assert client.post("/accounts/password/reset/", {"email": email}).status_code == 302
    path = mail_path("/accounts/password/reset/key/", email)
    # allauth exchanges the key-bearing URL for a server-side session reference.
    response = client.get(path)
    return response["Location"] if response.status_code == 302 else path


def test_account_mail_names_the_site_it_was_sent_from(local_user):
    """#508: the adapter keeps allauth's base context, so the greeting is not "Olá da !"."""
    assert Client().post("/accounts/password/reset/", {"email": local_user.email}).status_code == 302
    body = [message for message in mail.outbox if local_user.email in message.to][-1].body
    assert body.startswith("Olá da testserver!")
    assert body.rstrip().endswith("Obrigado por usar testserver!\ntestserver")


def test_account_mail_still_waits_for_the_commit_and_keeps_the_callers_site(local_user):
    from types import SimpleNamespace

    from allauth.core.context import request_context
    from django.db import transaction

    from skeleton.accounts.adapters import AccountAdapter

    adapter, before = AccountAdapter(), len(mail.outbox)
    context = {"user": local_user, "password_reset_url": "https://testserver/reset/"}
    with request_context(RequestFactory().get("/")):
        with pytest.raises(RuntimeError), transaction.atomic():
            adapter.send_mail("account/email/password_reset_key", local_user.email, context)
            raise RuntimeError
        assert len(mail.outbox) == before  # Rolled back: nothing is sent.
        with transaction.atomic():
            site = SimpleNamespace(name="Caller", domain="caller.example.test")
            adapter.send_mail("account/email/password_reset_key", local_user.email, {**context, "current_site": site})
            assert len(mail.outbox) == before  # Sent only on commit.
    assert mail.outbox[-1].body.startswith("Olá da Caller!")


def test_password_reset_real_mail_token_is_single_use_and_revokes_old_session(local_user):
    old = Client()
    assert old.post("/accounts/login/", {"login": local_user.email, "password": PASSWORD}).status_code == 302
    reset = Client()
    path = reset_key_path(reset, local_user.email)
    assert reset.post(path, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD}).status_code == 302
    local_user.refresh_from_db()
    assert local_user.check_password(NEW_PASSWORD)
    assert old.get("/api/v1/me/").status_code == 403
    assert reset.get("/api/v1/me/").status_code == 403  # reset is not a login bypass
    replay = reset.post(path, {"password1": PASSWORD, "password2": PASSWORD})
    assert replay.status_code in {200, 302, 400}
    local_user.refresh_from_db()
    assert local_user.check_password(NEW_PASSWORD)


@pytest.mark.parametrize("state", ["sso_only", "inactive", "deleted"])
def test_issued_reset_token_cannot_create_password_after_policy_revocation(local_user, state):
    from skeleton.accounts.services import deactivate_user

    reset = Client()
    path = reset_key_path(reset, local_user.email)
    if state == "sso_only":
        with system_context(reason="test:reset-policy"):
            local_user.local_password_allowed = False
            local_user.save(update_fields=["local_password_allowed"])
    else:
        from uuid import uuid4

        from skeleton.tenancy.context import request_context

        # Deactivation runs on the platform plane: the PostgreSQL guard demands its GUC.
        platform, _ = bootstrap_identity(
            email="reset-platform@example.test", organization="reset-platform", name="Platform", password=PASSWORD
        )
        with request_context(actor=platform, request_id=uuid4(), source="test:reset-policy"):
            deactivate_user(local_user, actor=platform, delete=state == "deleted")
    response = reset.post(path, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD})
    assert response.status_code in {200, 302, 400, 403}
    local_user.refresh_from_db()
    assert not local_user.check_password(NEW_PASSWORD)
    before = len(mail.outbox)
    assert Client().post("/accounts/password/reset/", {"email": local_user.email}).status_code == 302
    assert len(mail.outbox) == before


def test_platform_has_no_parallel_login_or_mfa_bypass(skeleton_db):
    admin, organization = bootstrap_identity(
        email="mfa-owner@example.test", organization="mfa-flow", name="MFA flow", password=PASSWORD
    )
    client = Client()
    # The Django admin login is gone: there is no parallel password form.
    assert client.post("/admin/login/", {"username": admin.email, "password": PASSWORD}).status_code == 404
    assert client.get("/api/v1/me/").status_code == 403
    assert client.post("/accounts/login/", {"login": admin.email, "password": PASSWORD}).status_code == 302
    with override_settings(SKELETON_REQUIRE_ADMIN_MFA=True):
        response = client.get(f"/api/v1/o/{organization.pk}/roles/")
        assert response.status_code == 403 and response.json()["code"] == "mfa_required"
        # Until the enrolment ends, only the MFA pages answer (#740).
        response = client.get("/profile/")
        assert response.status_code == 302 and "/accounts/2fa/" in response["Location"]
        assert client.get("/accounts/2fa/").status_code == 200
        response = client.get("/platform/")
        assert response.status_code == 302 and "/accounts/2fa/" in response["Location"]


def test_real_mfa_login_after_rotation_and_recovery_single_use(local_user):
    import time

    from allauth.mfa import app_settings
    from allauth.mfa.models import Authenticator
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal.auth import TOTP, format_hotp_value, hotp_value, validate_totp_code
    from cryptography.fernet import Fernet
    from django.core.management import call_command

    old_key, new_key = Fernet.generate_key(), Fernet.generate_key()
    secret = "JBSWY3DPEHPK3PXP"
    with override_settings(MFA_ENCRYPTION_KEYS=[old_key]), system_context(reason="test:mfa-enrollment"):
        TOTP.activate(local_user, secret)
        recovery = RecoveryCodes.activate(local_user)
        codes = recovery.generate_codes()
    with override_settings(MFA_ENCRYPTION_KEYS=[new_key, old_key]):
        call_command("rotate_mfa_keys")
    with override_settings(MFA_ENCRYPTION_KEYS=[new_key]):
        stored = Authenticator.objects.get(user=local_user, type=Authenticator.Type.TOTP)
        assert secret not in str(stored.data)
        client = Client()
        response = client.post("/accounts/login/", {"login": local_user.email, "password": PASSWORD})
        assert response.status_code == 302 and "/accounts/2fa/" in response["Location"]
        challenge = response["Location"]
        assert client.get("/api/v1/me/").status_code == 403
        invalid = "000000"
        while validate_totp_code(secret, invalid):
            invalid = f"{(int(invalid) + 1) % 1000000:06d}"
        assert client.post(challenge, {"code": invalid}).status_code == 200
        assert client.get("/api/v1/me/").status_code == 403
        code = format_hotp_value(hotp_value(secret, int(time.time()) // app_settings.TOTP_PERIOD))
        assert client.post(challenge, {"code": code}).status_code == 302
        assert client.get("/api/v1/me/").status_code == 200
        assert client.post("/accounts/logout/").status_code == 302
        challenge = client.post("/accounts/login/", {"login": local_user.email, "password": PASSWORD})["Location"]
        assert client.post(challenge, {"code": codes[0]}).status_code == 302
        assert client.get("/api/v1/me/").status_code == 200
        assert client.post("/accounts/logout/").status_code == 302
        challenge = client.post("/accounts/login/", {"login": local_user.email, "password": PASSWORD})["Location"]
        assert client.post(challenge, {"code": codes[0]}).status_code == 200
        assert client.get("/api/v1/me/").status_code == 403


def test_recovery_codes_page_finishes_only_after_the_saved_confirmation(local_user):
    import time

    from allauth.mfa import app_settings
    from allauth.mfa.models import Authenticator
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal.auth import TOTP, format_hotp_value, hotp_value
    from cryptography.fernet import Fernet
    from django.urls import reverse

    secret = "JBSWY3DPEHPK3PXP"
    with override_settings(MFA_ENCRYPTION_KEYS=[Fernet.generate_key()]):
        with system_context(reason="test:mfa-enrollment"):
            TOTP.activate(local_user, secret)
            codes = RecoveryCodes.activate(local_user).generate_codes()
        client = Client()
        challenge = client.post("/accounts/login/", {"login": local_user.email, "password": PASSWORD})["Location"]
        code = format_hotp_value(hotp_value(secret, int(time.time()) // app_settings.TOTP_PERIOD))
        assert client.post(challenge, {"code": code}).status_code == 302
        url = reverse("mfa_view_recovery_codes")
        # With MFA enrolled, reauthentication is by MFA only (#818). The login code may not be reused,
        # so its "used" mark is dropped to confirm with the same period.
        from django.core.cache import cache

        cache.delete(TOTP(Authenticator.objects.get(user=local_user, type="totp"))._get_used_cache_key(code))
        assert client.post(reverse("account_reauthenticate"), {"password": PASSWORD})["Location"].startswith(
            reverse("mfa_reauthenticate")
        )
        assert client.post(reverse("mfa_reauthenticate"), {"code": code}).status_code == 302

        # First view (#734): the codes, and a GET form back to mfa_index that the browser only
        # submits with the required, unnamed confirmation checked.
        first = client.get(url)
        assert first.status_code == 200
        html = first.content.decode()
        assert all(code in html for code in codes)
        form = re.search(r'<form method="get" action="([^"]+)"[^>]*>(.*?)</form>', html, re.S)
        assert form and form[1] == reverse("mfa_index")
        checkbox = re.search(r'<input [^>]*id="codes_saved"[^>]*>', form[2])
        assert checkbox and "required" in checkbox[0] and 'type="checkbox"' in checkbox[0]
        assert "name=" not in checkbox[0]
        assert re.search(r'<button [^>]*type="submit"[^>]*>\s*<svg[^>]*>[\s\S]*?</svg>\s*Concluir\s*</button>', form[2])
        assert client.get(form[1]).status_code == 200

        # Shown once: the second view masks the codes, has no confirmation and offers new codes.
        second = client.get(url).content.decode()
        assert not any(code in second for code in codes)
        assert 'id="codes_saved"' not in second and "Concluir" not in second
        assert reverse("mfa_generate_recovery_codes") in second


def test_mfa_screens_show_only_the_card_without_header_or_footer(local_user):
    """#1136: MFA code screens keep the entrance background and card, without the shell bars."""
    import time

    from allauth.mfa import app_settings
    from allauth.mfa.totp.internal.auth import TOTP, format_hotp_value, hotp_value
    from cryptography.fernet import Fernet
    from django.urls import reverse

    def shell(response):
        assert response.status_code == 200
        html = response.content.decode()
        assert '<main id="conteudo"' in html and 'class="card' in html
        return 'class="app-header"' in html, 'class="app-footer' in html

    secret = "JBSWY3DPEHPK3PXP"
    with override_settings(MFA_ENCRYPTION_KEYS=[Fernet.generate_key()]):
        with system_context(reason="test:mfa-enrollment"):
            TOTP.activate(local_user, secret)
        client = Client()
        assert shell(client.get(reverse("account_login"))) == (True, True)
        challenge = client.post(reverse("account_login"), {"login": local_user.email, "password": PASSWORD})["Location"]
        assert shell(client.get(challenge)) == (False, False)
        code = format_hotp_value(hotp_value(secret, int(time.time()) // app_settings.TOTP_PERIOD))
        assert client.post(challenge, {"code": code}).status_code == 302
        assert shell(client.get(reverse("mfa_reauthenticate"))) == (False, False)


def test_platform_admin_lifecycle_conflicts_and_logical_delete(local_user):
    from django.urls import reverse

    from skeleton.accounts.models import User, UserProfile

    admin, _ = bootstrap_identity(
        email="lifecycle-owner@example.test", organization="admin-lifecycle", name="Admin lifecycle", password=PASSWORD
    )
    client = Client()
    assert client.post("/accounts/login/", {"login": admin.email, "password": PASSWORD}).status_code == 302
    revision = client.get(reverse("platform:user", args=[admin.pk])).context["form"]["expected_revision"].value()
    # Omitting is_active deactivates the only administrator of its organization: refused.
    changed = client.post(
        reverse("platform:user", args=[admin.pk]),
        {"first_name": "", "last_name": "", "is_staff": "on", "is_superuser": "on", "expected_revision": revision},
    )
    assert changed.status_code == 409
    removed = client.post(
        reverse("platform:user-delete", args=[admin.pk]),
        {"expected_revision": User.all_objects.get(pk=admin.pk).revision},
    )
    assert removed.status_code == 409
    admin.refresh_from_db()
    assert admin.is_active and admin.deleted_at is None
    profile_id = local_user.profile.pk
    removed = client.post(
        reverse("platform:user-delete", args=[local_user.pk]),
        {"expected_revision": User.all_objects.get(pk=local_user.pk).revision},
    )
    assert removed.status_code == 302
    retained = User.all_objects.get(pk=local_user.pk)
    assert not retained.is_active and retained.deleted_at is not None
    assert UserProfile.objects.get(pk=profile_id).user_id == retained.pk
    assert client.get("/api/v1/me/").status_code == 200
