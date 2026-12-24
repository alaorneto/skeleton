"""The confirmation of identity never runs the action it was asked for (#1116).

The confirmation page only confirms and goes back to the page of the action, which sends it again
with a single-use token. Runs on PostgreSQL with the runtime role.
"""

import json
import re
import time
from urllib.parse import urlencode

import pytest
from allauth.account.models import EmailAddress
from cryptography.fernet import Fernet
from django.test import Client, override_settings
from django.urls import reverse

from skeleton.accounts.reauthentication import PENDING_SESSION_KEY, RESUME_FIELD
from skeleton.accounts.services import create_identity
from skeleton.tenancy.context import system_context

PASSWORD = "Resume-after-confirmation!61"
EMAIL_PAGE = "/accounts/email/"
pytestmark = pytest.mark.usefixtures("skeleton_db")


def identity(email, *, extra=()):
    with system_context(reason="test:reauthentication-resume"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
        for address in extra:
            EmailAddress.objects.create(user=user, email=address, verified=True)
    return user


def login(user, client=None):
    client = client or Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


def addresses(user):
    with system_context(reason="test:reauthentication-resume"):
        return set(EmailAddress.objects.filter(user=user).values_list("email", flat=True))


def removal_url(user, email):
    with system_context(reason="test:reauthentication-resume"):
        return reverse("account_email_remove", args=[EmailAddress.objects.get(user=user, email=email).pk])


def post_form(client, url, data=None, **extra):
    """A POST as a browser sends a form without files (the test client defaults to multipart)."""
    return client.post(url, urlencode(data or {}), content_type="application/x-www-form-urlencoded", **extra)


def resume_form(html):
    """The action and token of the resume form on a page, or ``None``."""
    match = re.search(
        r'<form method="post" action="([^"]+)"[^>]*data-resume-action[^>]*>.*?name="'
        + RESUME_FIELD
        + r'" value="([^"]+)"',
        html,
        re.S,
    )
    return match.groups() if match else None


def expire(client):
    """Make every login and confirmation of this session older than the reauthentication timeout."""
    session = client.session
    for record in session["account_authentication_methods"]:
        record["at"] = 0
    session.save()


def ask_and_confirm(client, url, *, referer=f"http://testserver{EMAIL_PAGE}"):
    """Post the action, which asks for the password, and confirm it; the confirmation's response."""
    expire(client)
    extra = {"HTTP_REFERER": referer} if referer else {}
    asked = post_form(client, url, **extra)
    assert asked.status_code == 302 and asked["Location"].startswith(reverse("account_reauthenticate"))
    return client.post(asked["Location"], {"password": PASSWORD})


def test_confirming_goes_back_to_the_page_and_the_page_sends_the_action_once(subtests):
    user = identity("resume@example.test", extra=("old@example.test",))
    client = login(user)
    url = removal_url(user, "old@example.test")
    confirmed = ask_and_confirm(client, url)
    with subtests.test("the confirmation runs nothing and goes back to the page of the action"):
        assert confirmed.status_code == 302 and confirmed["Location"] == EMAIL_PAGE
        assert addresses(user) == {"resume@example.test", "old@example.test"}
    page = client.get(EMAIL_PAGE).content.decode()
    form = resume_form(page)
    with subtests.test("the page shows the action under way, with only the token"):
        assert form is not None and form[0] == url
        assert "Concluindo a ação" in page
        assert "old@example.test" not in page.split("data-resume-action", 1)[1].split("</form>", 1)[0]
    with subtests.test("another page does not send it"):
        assert resume_form(client.get(reverse("web:profile")).content.decode()) is None
    with subtests.test("the page sends it and it runs"):
        response = post_form(client, url, {RESUME_FIELD: form[1]})
        assert response.status_code == 302 and response["Location"] == EMAIL_PAGE
        assert addresses(user) == {"resume@example.test"}
    with subtests.test("used once: the token again runs nothing and the page no longer sends it"):
        assert PENDING_SESSION_KEY not in client.session
        assert post_form(client, url, {RESUME_FIELD: form[1]}).status_code in (302, 404)
        assert resume_form(client.get(EMAIL_PAGE).content.decode()) is None


def test_without_a_same_site_referer_the_continue_page_sends_it():
    user = identity("continue@example.test", extra=("spare@example.test",))
    client = login(user)
    url = removal_url(user, "spare@example.test")
    for referer in (None, "https://evil.example/accounts/email/"):
        confirmed = ask_and_confirm(client, url, referer=referer)
        assert confirmed["Location"] == reverse("account_reauthenticate_continue")
        form = resume_form(client.get(confirmed["Location"]).content.decode())
        assert form is not None and form[0] == url
    assert addresses(user) == {"continue@example.test", "spare@example.test"}
    assert post_form(client, url, {RESUME_FIELD: form[1]}).status_code == 302
    assert addresses(user) == {"continue@example.test"}


def test_a_wrong_expired_foreign_or_misdirected_token_runs_nothing(subtests):
    user = identity("refused@example.test", extra=("keep@example.test", "other-row@example.test"))
    other = identity("refused-other@example.test")
    client = login(user)
    url = removal_url(user, "keep@example.test")

    def pending():
        ask_and_confirm(client, url)
        return client.session[PENDING_SESSION_KEY]

    def tamper(**changes):
        session = client.session
        session[PENDING_SESSION_KEY] = {**session[PENDING_SESSION_KEY], **changes}
        session.save()

    def refused(token, target=url):
        response = post_form(client, target, {RESUME_FIELD: token})
        assert response.status_code == 302
        assert PENDING_SESSION_KEY not in client.session
        assert addresses(user) == {"refused@example.test", "keep@example.test", "other-row@example.test"}

    with subtests.test("another token"):
        pending()
        refused("x" * 43)
    with subtests.test("expired"):
        token = pending()["token"]
        tamper(at=time.time() - 3600)
        refused(token)
    with subtests.test("another person"):
        token = pending()["token"]
        tamper(user=str(other.pk))
        refused(token)
    with subtests.test("another path"):
        token = pending()["token"]
        refused(token, removal_url(user, "other-row@example.test"))
    with subtests.test("no pending action at all"):
        refused("y" * 43)


def test_the_resume_form_is_checked_for_csrf():
    user = identity("csrf-resume@example.test", extra=("csrf-old@example.test",))
    plain = login(user)
    url = removal_url(user, "csrf-old@example.test")
    ask_and_confirm(plain, url)
    token = plain.session[PENDING_SESSION_KEY]["token"]
    client = Client(enforce_csrf_checks=True)
    client.cookies = plain.cookies
    assert post_form(client, url, {RESUME_FIELD: token}).status_code == 403
    assert addresses(user) == {"csrf-resume@example.test", "csrf-old@example.test"}


def test_a_form_with_a_file_goes_back_without_running_and_asks_to_send_it_again():
    from django.core.files.uploadedfile import SimpleUploadedFile

    from skeleton.accounts.services import bootstrap_identity

    admin, _ = bootstrap_identity(
        email="resume-upload@example.test", organization="resume-upload", name="Resume", password=PASSWORD
    )
    client = login(admin)
    session = client.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    page = "http://testserver/platform/updates/upload/"
    with override_settings(SKELETON_PACKAGE_MAX_BYTES=8):
        asked = client.post(
            "/platform/updates/upload/",
            {"package": SimpleUploadedFile("app.skapp", b"123456789")},
            HTTP_REFERER=page,
        )
        assert asked["Location"].startswith(reverse("account_reauthenticate"))
        confirmed = client.post(asked["Location"], {"password": PASSWORD})
    assert confirmed.status_code == 302 and confirmed["Location"] == "/platform/updates/upload/"
    assert PENDING_SESSION_KEY not in client.session
    assert "Envie o formulário de novo" in client.get(confirmed["Location"]).content.decode()


def test_mfa_confirmation_also_goes_back_without_running(subtests):
    from allauth.mfa import app_settings
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal.auth import TOTP, format_hotp_value, hotp_value
    from cryptography.fernet import Fernet

    secret = "JBSWY3DPEHPK3PXP"
    user = identity("resume-mfa@example.test", extra=("mfa-old@example.test",))
    with override_settings(MFA_ENCRYPTION_KEYS=[Fernet.generate_key()]):
        with system_context(reason="test:reauthentication-resume-mfa"):
            TOTP.activate(user, secret)
            recovery = RecoveryCodes.activate(user).generate_codes()
        client = Client()
        challenge = client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD})["Location"]
        # A recovery code at login, so the authenticator code below is not refused as already used.
        assert client.post(challenge, {"code": recovery[0]}).status_code == 302
        url = removal_url(user, "mfa-old@example.test")
        asked = post_form(client, url, HTTP_REFERER=f"http://testserver{EMAIL_PAGE}")
        assert asked["Location"].startswith(reverse("mfa_reauthenticate"))
        code = format_hotp_value(hotp_value(secret, int(time.time()) // app_settings.TOTP_PERIOD))
        confirmed = client.post(asked["Location"], {"code": code})
        with subtests.test("the code page confirms and goes back, running nothing"):
            assert confirmed.status_code == 302 and confirmed["Location"] == EMAIL_PAGE
            assert addresses(user) == {"resume-mfa@example.test", "mfa-old@example.test"}
        form = resume_form(client.get(EMAIL_PAGE).content.decode())
        with subtests.test("the page sends it"):
            assert post_form(client, form[0], {RESUME_FIELD: form[1]}).status_code == 302
            assert addresses(user) == {"resume-mfa@example.test"}


SECRET = "s3cret-typed-by-the-operator"
CONNECTIONS = "/platform/remote-instances/"
STATE_KEY = "account_reauthentication_state"


@pytest.fixture
def keyrings(settings):
    settings.MFA_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.REMOTE_INSTANCE_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    return settings


def stored_session(client):
    """The session as anyone who reads the table, or a backup, gets it: decoded, without any key."""
    from django.contrib.sessions.models import Session

    with system_context(reason="test:reauthentication-resume"):
        return json.dumps(Session.objects.get(pk=client.session.session_key).get_decoded())


def connections():
    from skeleton.integrations.remote_instances.models import RemoteInstanceConnection

    with system_context(reason="test:reauthentication-resume"):
        return [(row.label, row.token.reveal()) for row in RemoteInstanceConnection.objects.all()]


def operator(slug):
    from skeleton.accounts.services import bootstrap_identity

    admin, _ = bootstrap_identity(email=f"{slug}@example.test", organization=slug, name="Resume", password=PASSWORD)
    client = login(admin)
    expire(client)
    return client


def ask_with_a_secret(client):
    """Post a form with a secret; the address of the confirmation it asks for."""
    fields = {"label": "Outra", "base_url": "https://other.example.test", "token": SECRET, "expected_revision": "0"}
    asked = post_form(client, CONNECTIONS, fields, HTTP_REFERER=f"http://testserver{CONNECTIONS}")
    assert asked.status_code == 302 and asked["Location"].startswith(reverse("account_reauthenticate"))
    return asked["Location"]


def confirm(client, url):
    confirmed = client.post(url, {"password": PASSWORD})
    assert confirmed.status_code == 302 and confirmed["Location"] == CONNECTIONS
    return confirmed


def test_a_secret_never_reaches_the_stored_session_and_the_action_still_runs(keyrings, subtests):
    client = operator("resume-secret")
    url = ask_with_a_secret(client)
    with subtests.test("while the confirmation is asked, with no cookie or CSRF token kept either"):
        stored = stored_session(client)
        assert STATE_KEY in stored
        assert SECRET not in stored and "HTTP_COOKIE" not in stored and "other.example.test" not in stored
    confirm(client, url)
    with subtests.test("after it, while the action is pending"):
        stored = stored_session(client)
        assert PENDING_SESSION_KEY in stored and STATE_KEY not in stored
        assert SECRET not in stored and "other.example.test" not in stored
    with subtests.test("the page sends the action and it runs with what was typed"):
        page = client.get(CONNECTIONS).content.decode()
        assert SECRET not in page
        action, token = resume_form(page)
        assert connections() == []
        assert post_form(client, action, {RESUME_FIELD: token}).status_code == 302
        assert connections() == [("Outra", SECRET)]


def test_without_a_keyring_the_form_is_not_kept_and_is_asked_again(keyrings):
    keyrings.MFA_ENCRYPTION_KEYS = []
    client = operator("resume-keyless")
    url = ask_with_a_secret(client)
    assert SECRET not in stored_session(client)
    confirm(client, url)
    assert SECRET not in stored_session(client) and PENDING_SESSION_KEY not in client.session
    page = client.get(CONNECTIONS).content.decode()
    assert "Envie o formulário de novo" in page and resume_form(page) is None
    assert connections() == []


def test_a_form_no_key_opens_runs_nothing(keyrings):
    client = operator("resume-lost-key")
    confirm(client, ask_with_a_secret(client))
    token = client.session[PENDING_SESSION_KEY]["token"]
    keyrings.MFA_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    response = post_form(client, CONNECTIONS, {RESUME_FIELD: token})
    assert response.status_code == 302 and response["Location"] == CONNECTIONS
    assert PENDING_SESSION_KEY not in client.session
    assert "A confirmação de identidade expirou" in client.get(CONNECTIONS).content.decode()
    assert connections() == []


def test_a_new_first_key_still_opens_the_form(keyrings):
    client = operator("resume-new-key")
    confirm(client, ask_with_a_secret(client))
    token = client.session[PENDING_SESSION_KEY]["token"]
    keyrings.MFA_ENCRYPTION_KEYS = [Fernet.generate_key().decode(), *keyrings.MFA_ENCRYPTION_KEYS]
    assert post_form(client, CONNECTIONS, {RESUME_FIELD: token}).status_code == 302
    assert connections() == [("Outra", SECRET)]


def test_what_an_earlier_version_left_in_the_clear_is_dropped_and_runs_nothing(keyrings, subtests):
    client = operator("resume-earlier")
    form = urlencode({"label": "Outra", "token": SECRET})

    def store(key, value):
        session = client.session
        session[key] = value
        session.save()

    with subtests.test("a suspended request"):
        meta = {"HTTP_REFERER": f"http://testserver{CONNECTIONS}", "CONTENT_TYPE": "application/x-www-form-urlencoded"}
        store(STATE_KEY, {"request": json.dumps({"path": CONNECTIONS, "method": "POST", "POST": form, "META": meta})})
        confirm(client, f"{reverse('account_reauthenticate')}?{urlencode({'next': CONNECTIONS})}")
        assert SECRET not in stored_session(client) and PENDING_SESSION_KEY not in client.session
        assert "Envie o formulário de novo" in client.get(CONNECTIONS).content.decode()
    with subtests.test("a pending action"):
        user, now = client.session["_auth_user_id"], time.time()
        pending = {"token": "t" * 43, "path": CONNECTIONS, "post": form, "user": user, "at": now, "back": CONNECTIONS}
        store(PENDING_SESSION_KEY, pending)
        assert post_form(client, CONNECTIONS, {RESUME_FIELD: "t" * 43}).status_code == 302
        assert SECRET not in stored_session(client)
    assert connections() == []
