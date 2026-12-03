"""The account's email page (#945): actions per row and the removal behind a confirmation.

Runs on PostgreSQL with the runtime role.
"""

import pytest
from allauth.account.models import EmailAddress
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import create_identity
from skeleton.tenancy.context import system_context

PASSWORD = "Email-page-password!93"
pytestmark = pytest.mark.usefixtures("skeleton_db")


def identity(email, *, extra=()):
    with system_context(reason="test:email-page"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
        for address, verified in extra:
            EmailAddress.objects.create(user=user, email=address, verified=verified)
    return user


def login(user):
    client = Client()
    assert client.post("/accounts/login/", {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


def addresses(user):
    with system_context(reason="test:email-page"):
        return set(EmailAddress.objects.filter(user=user).values_list("email", flat=True))


def address(user, email):
    with system_context(reason="test:email-page"):
        return EmailAddress.objects.get(user=user, email=email)


def test_the_page_lists_actions_per_row_and_one_primary_action(subtests):
    user = identity("rows@example.test", extra=(("second@example.test", True), ("new@example.test", False)))
    client = login(user)
    html = client.get(reverse("account_email")).content.decode()
    primary, second, new = (
        address(user, email) for email in ("rows@example.test", "second@example.test", "new@example.test")
    )
    with subtests.test("one primary button, add email"):
        assert html.count("btn-primary") == 1 and "Adicionar e-mail" in html
    with subtests.test("the primary address cannot be removed"):
        assert reverse("account_email_remove", args=[primary.pk]) not in html
    with subtests.test("removal is a link to the confirmation, never a POST of this page"):
        assert reverse("account_email_remove", args=[second.pk]) in html
        assert reverse("account_email_remove", args=[new.pk]) in html
        assert "action_remove" not in html
    with subtests.test("make primary only for a confirmed address, resend only for an unconfirmed one"):
        assert html.count('name="action_primary"') == 1 and html.count('name="action_send"') == 1
    with subtests.test("the email field has an example, not the label"):
        assert 'placeholder="nome@empresa.com.br"' in html


def test_removing_an_address_asks_first_and_the_confirmation_removes_it():
    user = identity("remove@example.test", extra=(("old@example.test", True),))
    client = login(user)
    target = address(user, "old@example.test")
    url = reverse("account_email_remove", args=[target.pk])
    page = client.get(url)
    assert page.status_code == 200
    html = page.content.decode()
    assert "old@example.test" in html and "btn-danger" in html and "Remover e-mail" in html
    assert addresses(user) == {"remove@example.test", "old@example.test"}  # GET removes nothing.
    form = {"data": "", "content_type": "application/x-www-form-urlencoded"}
    response = client.post(url, **form)
    if response["Location"].startswith(reverse("account_reauthenticate")):
        # allauth asks for the password again; the confirmation comes back and the page of the
        # action sends it again with its single-use token (#1116).
        from skeleton.accounts.reauthentication import PENDING_SESSION_KEY, RESUME_FIELD

        assert client.post(response["Location"], {"password": PASSWORD}).status_code == 302
        token = client.session[PENDING_SESSION_KEY]["token"]
        response = client.post(url, data=f"{RESUME_FIELD}={token}", content_type=form["content_type"])
    assert response.status_code == 302
    assert addresses(user) == {"remove@example.test"}


def test_a_removal_posted_to_the_page_without_the_confirmation_removes_nothing():
    user = identity("direct@example.test", extra=(("kept@example.test", True),))
    client = login(user)
    target = address(user, "kept@example.test")
    response = client.post(reverse("account_email"), {"email": "kept@example.test", "action_remove": ""})
    assert response.status_code == 302 and response["Location"] == reverse("account_email_remove", args=[target.pk])
    assert addresses(user) == {"direct@example.test", "kept@example.test"}


def test_the_primary_address_and_another_persons_address_are_never_removed():
    user = identity("owner@example.test", extra=(("spare@example.test", True),))
    other = identity("other@example.test", extra=(("other-spare@example.test", True),))
    client = login(user)
    primary = address(user, "owner@example.test")
    for method in ("get", "post"):
        response = getattr(client, method)(reverse("account_email_remove", args=[primary.pk]))
        assert response.status_code == 302 and response["Location"] == reverse("account_email")
    foreign = address(other, "other-spare@example.test")
    assert client.get(reverse("account_email_remove", args=[foreign.pk])).status_code == 404
    assert client.post(reverse("account_email_remove", args=[foreign.pk])).status_code == 404
    assert addresses(user) == {"owner@example.test", "spare@example.test"}
    assert addresses(other) == {"other@example.test", "other-spare@example.test"}


def test_an_invalid_address_to_add_answers_400_with_the_typed_value():
    user = identity("add@example.test")
    client = login(user)
    response = client.post(reverse("account_email"), {"email": "not-an-email", "action_add": ""})
    assert response.status_code == 400
    assert 'value="not-an-email"' in response.content.decode()
