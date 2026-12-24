"""The account pages follow the form guide (#956): sections, controls, autocomplete and labels.

Runs on PostgreSQL with the runtime role.
"""

import re

import pytest
from allauth.account.models import EmailAddress
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import create_identity
from skeleton.tenancy.context import system_context

PASSWORD = "Account-forms-password!956"
pytestmark = pytest.mark.usefixtures("skeleton_db")


def identity(email):
    with system_context(reason="test:account-forms"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
    return user


def login(user):
    client = Client()
    assert client.post("/accounts/login/", {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


def tag(html, name):
    """The opening tag of the control named ``name``."""
    found = re.search(rf'<(?:input|select|textarea)[^>]*name="{name}"[^>]*>', html)
    assert found, name
    return found.group(0)


def test_the_login_page(subtests):
    html = Client().get(reverse("account_login")).content.decode()
    login_field, password = tag(html, "login"), tag(html, "password")
    with subtests.test("the email identifies the account and shows an example"):
        assert 'autocomplete="username"' in login_field and 'placeholder="nome@empresa.com.br"' in login_field
    with subtests.test("the password is the current one, with the reveal button and no placeholder"):
        assert 'autocomplete="current-password"' in password and "data-reveal" in password
        assert "placeholder" not in password


def test_the_password_pages(subtests):
    user = identity("passwords@example.test")
    client = login(user)
    html = client.get(reverse("account_change_password")).content.decode()
    with subtests.test("change: the current and the new passwords"):
        assert 'autocomplete="current-password"' in tag(html, "oldpassword")
        for name in ("password1", "password2"):
            assert 'autocomplete="new-password"' in tag(html, name) and "placeholder" not in tag(html, name)
    html = Client().get(reverse("account_reset_password")).content.decode()
    with subtests.test("reset: the email with an example"):
        assert 'placeholder="nome@empresa.com.br"' in tag(html, "email")
    html = client.get(reverse("account_reauthenticate")).content.decode()
    with subtests.test("reauthenticate: the button says what it does"):
        assert "Confirmar senha" in html and 'autocomplete="current-password"' in tag(html, "password")


def test_the_totp_activation(subtests):
    user = identity("totp@example.test")
    client = login(user)
    response = client.get(reverse("mfa_activate_totp"))
    if response.status_code == 302:  # allauth asks for the password again first.
        client.post(reverse("account_reauthenticate"), {"password": PASSWORD})
        response = client.get(reverse("mfa_activate_totp"))
    html = response.content.decode()
    code = tag(html, "code")
    with subtests.test("the code on a numeric keypad, drawn as six places (#1118)"):
        assert 'inputmode="numeric"' in code and 'autocomplete="one-time-code"' in code
        assert 'placeholder="___ ___"' in code and 'data-otp="6"' in code and 'class="otp-input"' in code
        assert 'maxlength="6"' in code and "data-otp-recovery" not in code  # only the app's code (#1523)
    with subtests.test("the secret can be focused and copied"):
        secret = re.search(r'<input[^>]*id="authenticator_secret"[^>]*>', html).group(0)
        assert "readonly" in secret and "disabled" not in secret


def test_the_profile_page(subtests):
    user = identity("profile-guide@example.test")
    client = login(user)
    html = client.get(reverse("web:profile")).content.decode()
    with subtests.test("two sections"):
        assert re.search(r"<legend>\s*Identificação\s*</legend>", html) and re.search(
            r"<legend>\s*Preferências\s*</legend>", html
        )
    with subtests.test("name and surname side by side, with autocomplete"):
        assert 'autocomplete="given-name"' in tag(html, "first_name")
        assert 'autocomplete="family-name"' in tag(html, "last_name")
        assert html.count("field-span-6") >= 2
    with subtests.test("the time zone filters as one types; the theme is in cards"):
        assert "data-combobox" in tag(html, "timezone")
        assert html.count('type="radio" name="color_scheme"') == 3 and "choice-card" in html
    with subtests.test("one language: nothing to choose on the page"):
        assert 'type="hidden" name="language"' in html and '<select name="language"' not in html
    with subtests.test("the button says what it saves"):
        assert "Salvar perfil" in html and "data-warn-unsaved" in html


def test_an_invalid_profile_answers_400_with_the_typed_values():
    user = identity("profile-invalid@example.test")
    client = login(user)
    html = client.get(reverse("web:profile")).content.decode()
    revisions = dict(re.findall(r'name="(user_revision|profile_revision)" value="(\d+)"', html))
    response = client.post(
        reverse("web:profile"),
        {
            "first_name": "Ana",
            "last_name": "Lima",
            "display_name": "",
            "timezone": "Not/AZone",
            "language": "",
            "color_scheme": "",
            **revisions,
        },
    )
    assert response.status_code == 400
    page = response.content.decode()
    assert 'value="Ana"' in page and 'value="Lima"' in page and "errorlist" in page
