"""The entry screens of #1490: what they say, and what they must not say about an account."""

import re

import pytest
from cryptography.fernet import Fernet
from django.core import mail
from django.test import Client, override_settings
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy.context import system_context

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Fixture-entry-password-2026!1490"
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture(autouse=True)
def mfa_keys():
    with override_settings(MFA_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
        yield


def person(email, *, codes=None):
    """An account with a verified address; ``codes`` adds the authenticator and that many recovery codes."""
    from allauth.account.models import EmailAddress
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal.auth import TOTP

    with system_context(reason="test:entry-person"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
        if codes is not None:
            TOTP.activate(user, SECRET)
        if codes:
            RecoveryCodes.activate(user)
    return user


def main_of(response):
    html = re.search(r"<main.*?</main>", response.content.decode(), re.S).group(0)
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "", html)


def second_step(user):
    client = Client()
    answer = client.post("/accounts/login/", {"login": user.email, "password": PASSWORD})
    assert answer["Location"] == reverse("mfa_authenticate")
    return client


def test_the_lost_phone_help_is_the_same_for_every_account():
    """Information only: no count of codes, no email, no name of who administers, no way around the factor."""
    with_codes, without = person("with-codes@entry.example.test", codes=10), person("none@entry.example.test", codes=0)
    first, second = second_step(with_codes), second_step(without)
    page = main_of(first.get(reverse("mfa_authenticate")))
    assert page == main_of(second.get(reverse("mfa_authenticate")))
    help_text = re.search(r"<details[^>]*data-lost-phone>.*?</details>", page, re.S).group(0)
    assert "Perdi o celular" in help_text and "<form" not in help_text and "<a " not in help_text
    assert "@" not in help_text and not re.search(r"\d", re.sub(r"<[^>]+>", "", help_text))
    # A refused code changes the error, never the help; and nobody got in.
    wrong = [client.post(reverse("mfa_authenticate"), {"code": "000000"}) for client in (first, second)]
    assert all(help_text in answer.content.decode() for answer in wrong)
    assert all("_auth_user_id" not in client.session for client in (first, second))
    # Without a login waiting for the second factor there is no page at all.
    assert Client().get(reverse("mfa_authenticate"))["Location"].startswith("/accounts/login/")


def test_a_recovery_code_is_a_choice_and_passes_both_second_factor_screens(subtests):
    """The field takes six digits; a button of site.js opens the eight of a recovery code (#1523)."""
    from allauth.mfa.models import Authenticator

    user = person("recovery@entry.example.test", codes=10)
    with system_context(reason="test:recovery-codes"):
        saved = Authenticator.objects.get(user=user, type=Authenticator.Type.RECOVERY_CODES)
        entry_code, confirmation_code = saved.wrap().get_unused_codes()[:2]
    client = second_step(user)
    for name, code in (("mfa_authenticate", entry_code), ("mfa_reauthenticate", confirmation_code)):
        with subtests.test(name):
            field = re.search(r'<input[^>]*name="code"[^>]*>', client.get(reverse(name)).content.decode()).group(0)
            assert 'data-otp="6"' in field and 'maxlength="8"' in field  # both lengths without JavaScript
            assert 'data-otp-recovery="Usar um código de recuperação"' in field
            assert 'data-otp-app="Usar o código do aplicativo"' in field
            assert len(code) == 8 and client.post(reverse(name), {"code": code}).status_code == 302
            assert "_auth_user_id" in client.session


def test_a_refused_code_shows_its_error_once_under_the_field(subtests):
    """One field, one message: no summary at the top, on both second factor screens (#1523)."""
    from allauth.mfa.models import Authenticator

    user = person("refused@entry.example.test", codes=10)
    with system_context(reason="test:recovery-codes"):
        saved = Authenticator.objects.get(user=user, type=Authenticator.Type.RECOVERY_CODES)
        entry_code = saved.wrap().get_unused_codes()[0]
    client = second_step(user)
    for name in ("mfa_authenticate", "mfa_reauthenticate"):
        with subtests.test(name):
            page = main_of(client.post(reverse(name), {"code": "00000000"}))
            field = re.search(r'<input[^>]*name="code"[^>]*>', page).group(0)
            assert 'aria-invalid="true"' in field and 'aria-describedby="id_code_error"' in field
            assert "data-error-summary" not in page
            assert page.count("Código incorreto.") == 1
            assert re.search(r'<ul class="errorlist" id="id_code_error"><li>Código incorreto\.</li></ul>', page)
        if name == "mfa_authenticate":
            assert client.post(reverse(name), {"code": entry_code}).status_code == 302


@override_settings(SKELETON_PUBLIC_SIGNUP=True)
def test_the_page_after_the_signup_shows_the_typed_address_for_a_new_and_for_an_existing_account():
    person("taken@entry.example.test")
    pages = []
    for email in ("taken@entry.example.test", "fresh@entry.example.test"):
        client = Client()
        data = {"email": email, "password1": PASSWORD, "password2": PASSWORD}
        answer = client.post("/accounts/signup/", data)
        assert answer["Location"] == reverse("account_email_verification_sent")
        html = main_of(client.get(answer["Location"]))
        assert email in html and mail.outbox[-1].to == [email]
        pages.append(html.replace(email, "EMAIL"))
        assert "_auth_user_id" not in client.session
    assert pages[0] == pages[1]
    # The address is only of the session that typed it.
    assert "@entry.example.test" not in Client().get(reverse("account_email_verification_sent")).content.decode()


def test_a_portal_reference_never_opens_the_social_signup_and_the_last_link_wins(rf, monkeypatch):
    """A provider's sign-up keeps its own admission; one invitation at a time stays in the session."""
    from types import SimpleNamespace
    from uuid import uuid4

    from skeleton.accounts import adapters
    from skeleton.accounts.models import User
    from skeleton.tenancy import external

    proof = external.ExternalProof(uuid4(), uuid4(), "x@entry.example.test", "app", uuid4(), "0" * 64)
    request = rf.get("/")
    request.session = {"skeleton_invitation": {"organization": "a member invitation"}}
    external.remember_invitation(request, proof)
    assert set(request.session) == {external.SESSION_KEY}
    phone = SimpleNamespace(email="", organization_id=uuid4(), sysid=uuid4(), token_digest="0" * 64)
    external.remember_invitation(request, phone)
    assert request.session == {}  # A phone link opened later leaves nothing to sign up with.
    # save_user(commit=False) is the provider's path: it must not look at the portal reference.
    external.remember_invitation(request, proof)
    called = []
    monkeypatch.setattr(adapters, "pending_external_invitation", called.append)
    form = SimpleNamespace(cleaned_data={"email": "y@entry.example.test"})
    adapters.AccountAdapter(request).save_user(request, User(), form, commit=False)
    assert called == []


def test_the_token_list_names_the_scopes():
    from skeleton.integrations.tokens.views import scope_labels
    from skeleton.system.registry import all_specs

    spec = next(iter(all_specs()))
    key = spec.model._meta.label_lower
    name = str(spec.label or spec.model._meta.verbose_name_plural)
    [label] = scope_labels([f"{key}:read", f"{key}:update"])
    assert label.startswith(f"{name}: ") and key not in label and label.count(",") == 1
    assert scope_labels(["unknown.scope"]) == ["unknown.scope"]  # Never hidden: an unknown one keeps its code.
    assert scope_labels([]) == []


def test_the_privacy_page_says_a_request_is_under_review_and_offers_only_to_withdraw():
    from uuid import uuid4

    from skeleton.accounts.erasure import request_erasure
    from skeleton.tenancy.context import request_context

    user, _ = bootstrap_identity(
        email="privacy@entry.example.test", organization="entry", name="Entry", password=PASSWORD
    )
    client = Client()
    client.force_login(user)
    html = client.get("/profile/privacy/").content.decode()
    assert "Baixar meus dados" in html and "Pedir a eliminação" in html and "Retirar o pedido" not in html
    with request_context(actor=user, request_id=uuid4(), source="test:erasure"):
        request_erasure(user)
    html = client.get("/profile/privacy/").content.decode()
    assert "Pedido em análise" in html and "Retirar o pedido" in html and "Pedir a eliminação" not in html
