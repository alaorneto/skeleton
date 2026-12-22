"""A portal invitation by email as the permission to create the account of its address (#1490).

Public sign-up is off in every test. What must hold: only the invited email, only while the
invitation is live, once, and the address counts as verified only because the link went to it.
Runs on PostgreSQL with the runtime role.
"""

import re
import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse

from skeleton.service_api.external import ExternalAccessService
from skeleton.tenancy import external
from skeleton.tenancy.context import system_context
from skeleton.testing.external import enable_portal, external_scenario
from skeleton.testing.service_api import acting_as

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "example_notes"
INVITED = "new-person@ext-signup.example.test"
PASSWORD = "Fixture-signup-password-2026!77"
SIGNUP = "/accounts/signup/"


@pytest.fixture
def scenario(settings):
    from skeleton.testing.applications import activate_app, open_app

    settings.SKELETON_PUBLIC_SIGNUP = False
    settings.SKELETON_PUBLIC_URL = "https://portal.example.test"
    found = external_scenario("ext-signup")
    open_app(APP)
    activate_app(APP, found.a.pk)
    return found


@pytest.fixture
def invited(scenario, django_capture_on_commit_callbacks):
    """``invited(email)`` issues the invitation and gives ``(info, path)`` of the link in the message."""

    def issue(email=INVITED, subject=1):
        with django_capture_on_commit_callbacks(execute=True):
            with acting_as(scenario.admin_a, scenario.a) as actor:
                info = ExternalAccessService().invite(
                    actor=actor,
                    email=email,
                    app_label=APP,
                    subject_ref=uuid.UUID(int=subject),
                    idempotency_key=uuid.uuid4().hex,
                )
        return info, re.search(r"/portal/invite/[0-9a-f-]+/[A-Za-z0-9_-]+/", mail.outbox[-1].body).group(0)

    return issue


def sign_up(client, email=INVITED, **data):
    return client.post(SIGNUP, {"email": email, "password1": PASSWORD, "password2": PASSWORD, **data})


def user_of(email):
    from skeleton.accounts.models import User

    with system_context(reason="test:read"):
        return User.objects.filter(email=email).first()


def closed(client):
    return "Cadastro por convite" in client.get(SIGNUP).content.decode()


def test_the_invited_person_creates_the_account_and_lands_on_the_portal(scenario, invited, monkeypatch):
    from allauth.account.models import EmailAddress

    from skeleton.tenancy.models import ExternalAccess, Membership

    calls = []
    monkeypatch.setitem(external._handlers, APP, lambda access, user, subject: calls.append((user, subject)))
    visitor = Client()
    assert closed(visitor)  # Before the link, no sign-up.
    _, path = invited()
    html = visitor.get(path).content.decode()
    assert scenario.a.name in html and INVITED in html and "Criar conta" in html and "Entrar" in html
    reference = visitor.session[external.SESSION_KEY]
    assert set(reference) == {"organization", "invitation", "digest"}
    token = path.rstrip("/").rsplit("/", 1)[1]
    assert token not in str(dict(visitor.session)) and INVITED not in str(dict(visitor.session))
    form = visitor.get(SIGNUP).content.decode()
    assert INVITED in form and scenario.a.name in form and token not in form
    sent = len(mail.outbox)
    created = sign_up(visitor, name="Pessoa Nova")
    portal = reverse("web:portal-organization", kwargs={"organization_id": scenario.a.pk})
    assert created.status_code == 302 and created["Location"] == portal
    assert visitor.get(portal).status_code == 200
    user = user_of(INVITED)
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        assert ExternalAccess.objects.get(user=user).is_active
        assert not Membership.objects.filter(user=user).exists()  # A portal is never a membership.
        assert EmailAddress.objects.get(user=user, email=INVITED).verified
    assert calls == [(user.pk, uuid.UUID(int=1))]
    assert len(mail.outbox) == sent  # The link was the proof: no second confirmation to open.
    # Spent: the reference is gone, the link is dead and the sign-up is closed again.
    assert external.SESSION_KEY not in visitor.session
    another = Client()
    assert another.get(path).status_code == 400 and closed(another)


def test_only_the_invited_email_can_be_created(scenario, invited):
    _, path = invited()
    visitor = Client()
    visitor.get(path)
    assert sign_up(visitor, email="someone-else@ext-signup.example.test").status_code == 302
    assert user_of("someone-else@ext-signup.example.test") is None
    assert user_of(INVITED) is not None  # The typed address is ignored: the invitation fixes it.
    # The same browser cannot create a second account with the invitation it already spent.
    visitor.post("/accounts/logout/")
    assert closed(visitor)
    sign_up(visitor, email="second@ext-signup.example.test")
    assert user_of("second@ext-signup.example.test") is None


@pytest.mark.parametrize("ended", ["expired", "revoked", "replaced", "portal_off", "accepted", "tampered"])
def test_an_invitation_that_ended_closes_the_sign_up(scenario, invited, monkeypatch, ended):
    """The reference is validated again at every use, with the link opened while it was live."""
    from django.utils import timezone

    from skeleton.tenancy.models import ExternalInvitation

    info, path = invited()
    visitor = Client()
    visitor.get(path)
    assert not closed(visitor)
    if ended == "expired":
        later = timezone.now() + timedelta(hours=73)
        monkeypatch.setattr(external.timezone, "now", lambda: later)
    elif ended == "revoked":
        with acting_as(scenario.admin_a, scenario.a) as actor:
            ExternalAccessService().revoke_invitation(
                actor=actor, invitation_id=info.sysid, expected_revision=info.revision
            )
    elif ended == "replaced":
        invited()
    elif ended == "portal_off":
        enable_portal(scenario.a, enabled=False)
    elif ended == "accepted":
        winner = Client()
        winner.get(path)
        assert sign_up(winner).status_code == 302
    else:
        session = visitor.session
        session[external.SESSION_KEY] = {**session[external.SESSION_KEY], "digest": "0" * 64}
        session.save()
    before = user_of(INVITED)
    assert "Cadastro por convite" in sign_up(visitor).content.decode()
    assert closed(visitor) and external.SESSION_KEY not in visitor.session
    assert user_of(INVITED) == before
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        assert ExternalInvitation.objects.filter(accepted_at__isnull=False).count() == (ended == "accepted")


def test_an_unknown_or_foreign_token_opens_nothing(scenario, invited):
    _, path = invited()
    token = path.rstrip("/").rsplit("/", 1)[1]
    for organization, value in ((scenario.a, "x" * 43), (scenario.b, token), (scenario.a, "short")):
        visitor = Client()
        url = reverse("external-invitation", kwargs={"organization_id": organization.pk, "token": value})
        assert visitor.get(url).status_code == 400
        assert external.SESSION_KEY not in visitor.session and closed(visitor)


def test_the_page_does_not_tell_whether_the_address_has_an_account(scenario, invited):
    """The link shows the same page for both; only the mailbox of the address learns the difference."""

    def page(path, email):
        html = re.search(r"<main.*?</main>", Client().get(path).content.decode(), re.S).group(0)
        return re.sub(r'\?next=[^"]+', "", html).replace(email, "EMAIL")

    _, new = invited()
    _, existing = invited(email=scenario.outsider.email, subject=2)
    assert page(new, INVITED) == page(existing, scenario.outsider.email)
    visitor = Client()
    visitor.get(existing)
    sent = len(mail.outbox)
    answer = sign_up(visitor, email=scenario.outsider.email)
    # allauth's answer to an address in use: the "check your email" page, no login, no new account.
    assert answer.status_code == 302 and answer["Location"] == reverse("account_email_verification_sent")
    assert "_auth_user_id" not in visitor.session and len(mail.outbox) == sent + 1
    assert mail.outbox[-1].to == [scenario.outsider.email]
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        from skeleton.tenancy.models import ExternalAccess

        assert not ExternalAccess.objects.filter(user=scenario.outsider).exists()


def test_a_full_plan_keeps_the_account_and_the_invitation(scenario, invited, monkeypatch):
    from skeleton.common import entitlements
    from skeleton.common.exceptions import QuotaLimitExceeded
    from skeleton.tenancy.models import ExternalAccess

    def full(organization_id, metric, increment):
        if metric == "external_people":
            raise QuotaLimitExceeded(metric, 0)

    _, path = invited()
    visitor = Client()
    visitor.get(path)
    with monkeypatch.context() as limits:
        limits.setattr(entitlements, "check_limit", full)
        assert sign_up(visitor).status_code == 302
    user = user_of(INVITED)
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        assert user is not None and not ExternalAccess.objects.filter(user=user).exists()
    accepted = visitor.post(path)  # The same link still works, signed in.
    assert accepted.status_code == 200 and "Convite aceito" in accepted.content.decode()


def test_an_app_that_refuses_undoes_the_account(scenario, invited, monkeypatch):
    def broken(access, user, subject):
        raise RuntimeError("the app refused")

    monkeypatch.setitem(external._handlers, APP, broken)
    _, path = invited()
    visitor = Client()
    visitor.get(path)
    with pytest.raises(RuntimeError):
        sign_up(visitor)
    assert user_of(INVITED) is None


def test_an_invitation_that_ends_during_the_sign_up_undoes_it(scenario, invited, monkeypatch):
    _, path = invited()
    visitor = Client()
    visitor.get(path)
    monkeypatch.setattr(external, "_live_invitation", lambda proof: None)  # Taken by another request meanwhile.
    answer = sign_up(visitor)
    assert answer.status_code == 400 and "Convite indisponível" in answer.content.decode()
    assert user_of(INVITED) is None and "_auth_user_id" not in visitor.session


def test_a_signed_in_person_with_another_email_is_told_and_admitted_nowhere(scenario, invited):
    from allauth.account.models import EmailAddress

    from tests import support

    _, path = invited()
    with system_context(reason="test:verified-email"):
        EmailAddress.objects.create(user=scenario.outsider, email=scenario.outsider.email, verified=True, primary=True)
    person = support.login(scenario.outsider, password=scenario.password)
    html = person.get(path).content.decode()
    assert "Você entrou como" in html and scenario.outsider.email in html and "Aceitar convite" not in html
    assert external.SESSION_KEY not in person.session  # Signed in, there is no account to create.
    refused = person.post(path, {"csrfmiddlewaretoken": person.cookies["csrftoken"].value})
    assert refused.status_code == 400 and "Convite indisponível" in refused.content.decode()


def test_someone_with_only_a_portal_lands_on_it(scenario):
    """The login and /portal/ go straight to the only portal; a member keeps the organizations."""
    from allauth.account.models import EmailAddress

    from skeleton.testing.external import grant_external_access

    with system_context(reason="test:verified-email"):
        for user in (scenario.external, scenario.member):
            EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)

    def sign_in(user):
        client = Client()
        return client, client.post("/accounts/login/", {"login": user.email, "password": scenario.password})

    assert sign_in(scenario.member)[1]["Location"] == "/"
    client, answer = sign_in(scenario.external)
    assert answer["Location"] == reverse("web:portal")
    home = reverse("web:portal-organization", kwargs={"organization_id": scenario.a.pk})
    assert client.get(reverse("web:portal"))["Location"] == home
    page = client.get(home).content.decode()
    assert "Meus dados" in page and reverse("web:privacy") in page and "<script" not in page
    grant_external_access(scenario.b, scenario.external)
    enable_portal(scenario.b)
    both = client.get(reverse("web:portal"))
    assert both.status_code == 200 and scenario.b.name in both.content.decode()
