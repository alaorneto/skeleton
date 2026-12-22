"""Self signup to the portal (#1423): the app's recognizer admits, everything else is the same neutral refusal.

Runs on PostgreSQL with the runtime role.
"""

import logging
import re
import uuid
from datetime import date

import pytest
from django import forms
from django.http import Http404
from django.test import Client
from django.urls import reverse

from skeleton.service_api import Conflict, Forbidden, InvalidInput
from skeleton.service_api.external import ExternalAccessService
from skeleton.tenancy import external, external_signup
from skeleton.tenancy.context import system_context
from skeleton.testing.external import enable_portal, external_scenario
from skeleton.testing.external import external_signup as signup_open
from skeleton.testing.service_api import acting_as

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "example_notes"
DOCUMENT = "52998224725"
BIRTH = date(1980, 5, 17)
SUBJECT = uuid.UUID(int=77)


class PatientForm(forms.Form):
    birth_date = forms.DateField(label="Data de nascimento")
    document = forms.CharField(label="CPF", max_length=11)


class Recognizer:
    """The app's side: one known record, and a record of every call."""

    def __init__(self, known=None):
        self.known = known if known is not None else {(BIRTH, DOCUMENT): SUBJECT}
        self.calls = []

    def __call__(self, *, user_id, email, data):
        self.calls.append((user_id, email, data))
        return self.known.get((data.get("birth_date"), data.get("document")))


def unique_ip():
    value = uuid.uuid4().int
    return f"10.{value % 250}.{value // 250 % 250}.{value // 62500 % 250 + 1}"


def verified(user):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:verified-email"):
        EmailAddress.objects.get_or_create(user=user, email=user.email, defaults={"verified": True, "primary": True})
    return user


@pytest.fixture
def scenario(settings):
    from skeleton.testing.applications import activate_app, open_app

    found = external_scenario(f"ext-signup-{uuid.uuid4().hex[:6]}")
    open_app(APP)
    for organization in (found.a, found.b):
        activate_app(APP, organization.pk)
    return found


@pytest.fixture
def handler(monkeypatch):
    calls = []
    monkeypatch.setitem(external._handlers, APP, lambda access, user, subject: calls.append((access, user, subject)))
    return calls


@pytest.fixture
def recognizer(scenario):
    found = Recognizer()
    with signup_open(scenario.a, APP, form=PatientForm, recognizer=found):
        yield found


def sign_up(scenario, user, *, birth=BIRTH, document=DOCUMENT, ip=None, organization=None):
    return external_signup.sign_up(
        user=user,
        organization_id=(organization or scenario.a).pk,
        app_label=APP,
        data={"birth_date": birth, "document": document},
        ip=ip or unique_ip(),
    )


def refused(scenario, user, **kwargs):
    with pytest.raises(external_signup.NotRecognized):
        sign_up(scenario, user, **kwargs)


def neutral(response):
    """The page without what changes on every request (CSP nonce, CSRF token)."""
    return re.sub(r'(nonce|value|content)="[A-Za-z0-9+/=_-]{16,}"', "", response.content.decode())


def page_of(scenario, organization=None, app_label=APP):
    return reverse(
        "external-signup", kwargs={"organization_id": (organization or scenario.a).pk, "app_label": app_label}
    )


def test_a_recognized_person_is_admitted_and_the_app_links_the_access(scenario, recognizer, handler, caplog):
    from skeleton.audit.models import AuditEvent
    from skeleton.tenancy.models import ExternalAccess, ExternalSignup

    person = verified(scenario.outsider)
    with caplog.at_level(logging.INFO):
        access = sign_up(scenario, person)
    assert recognizer.calls == [(person.pk, person.email.lower(), {"birth_date": BIRTH, "document": DOCUMENT})]
    assert handler == [(access.pk, person.pk, SUBJECT)]
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        assert ExternalAccess.objects.get(user=person).is_active
        row = ExternalSignup.objects.get(access=access)
        events = list(AuditEvent.objects.filter(record_sysid__in=[row.pk, access.pk]))
    assert (row.app_label, row.subject_ref, row.accepted_by) == (APP, SUBJECT, person.pk)
    assert {event.source for event in events} == {"system:external:signup"}
    assert all(DOCUMENT not in str(event.changes) and "1980" not in str(event.changes) for event in events)
    assert DOCUMENT not in caplog.text and "1980-05-17" not in caplog.text
    successes = [record for record in caplog.records if getattr(record, "event", "") == "external.signup"]
    assert [(record.outcome, record.target_sysid) for record in successes] == [("success", str(access.pk))]
    with acting_as(scenario.admin_a, scenario.a) as admin:
        found = ExternalAccessService().access_for(actor=admin, app_label=APP, subject_ref=SUBJECT)
    assert found is not None and found.sysid == access.pk


def test_everything_else_is_the_same_neutral_refusal(scenario, recognizer, handler, monkeypatch):
    refused(scenario, verified(scenario.outsider), document="00000000000")  # Not recognized.
    refused(scenario, verified(scenario.external))  # Already admitted.
    assert len(recognizer.calls) == 1  # An admitted account never reaches the recognizer.
    refused(scenario, verified(scenario.dual))  # Already admitted too (an administrator with portal access).
    # The record is already linked to a live access: another account cannot take it.
    sign_up(scenario, verified(scenario.outsider))
    refused(scenario, verified(scenario.member))
    # A plan limit answers the same.
    from skeleton.common.exceptions import QuotaLimitExceeded

    def full(*args, **kwargs):
        raise QuotaLimitExceeded("external_people", 1)

    recognizer.known[(BIRTH, "11144477735")] = uuid.UUID(int=78)
    monkeypatch.setattr("skeleton.common.entitlements.check_limit", full)
    refused(scenario, scenario.member, document="11144477735")
    assert handler and len(handler) == 1


def test_a_revoked_access_is_not_reopened_by_the_signup(scenario, recognizer, handler):
    person = verified(scenario.outsider)
    access = sign_up(scenario, person)
    with acting_as(scenario.admin_a, scenario.a) as admin:
        ExternalAccessService().revoke(actor=admin, access_id=access.pk, expected_revision=access.revision)
    refused(scenario, person)
    # With the access revoked, the record is free for an invitation or another person the app recognizes.
    assert sign_up(scenario, verified(scenario.member)).is_active


def test_an_unverified_email_never_reaches_the_recognizer(scenario, recognizer):
    refused(scenario, scenario.outsider)
    assert recognizer.calls == []


def test_the_signup_does_not_exist_unless_it_is_open(scenario, recognizer, client):
    person = verified(scenario.outsider)
    browser = Client()
    browser.force_login(person)
    assert browser.get(page_of(scenario)).status_code == 200
    # Another organization (the policy is per organization), another app, an unknown app.
    for path in (
        page_of(scenario, scenario.b),
        page_of(scenario, app_label="sk_tenancy"),
        page_of(scenario, app_label="nope"),
    ):
        assert browser.get(path).status_code == 404
        assert browser.post(path, {"birth_date": "1980-05-17", "document": DOCUMENT}).status_code == 404
    with pytest.raises(Http404):
        sign_up(scenario, person, organization=scenario.b)
    # The portal off closes it too.
    enable_portal(scenario.a, enabled=False)
    assert browser.get(page_of(scenario)).status_code == 404
    with pytest.raises(Http404):
        sign_up(scenario, person)
    enable_portal(scenario.a)
    # The app turned off in the organization.
    from skeleton.system.applications import application_state, configure_application

    with acting_as(scenario.admin_a, scenario.a):
        state = application_state(APP)
        configure_application(
            APP, user=scenario.admin_a, enabled=False, configuration=state["configuration"], revision=state["revision"]
        )
    assert browser.get(page_of(scenario)).status_code == 404


def test_the_policy_off_is_404_and_nothing_is_counted(scenario):
    found = Recognizer()
    with signup_open(scenario.a, APP, form=PatientForm, recognizer=found, enabled=False):
        browser = Client()
        browser.force_login(verified(scenario.outsider))
        assert browser.get(page_of(scenario)).status_code == 404
        with pytest.raises(Http404):
            sign_up(scenario, scenario.outsider)
    assert found.calls == []


def test_attempts_are_limited_per_person_per_ip_and_per_organization(scenario, recognizer, monkeypatch):
    person = verified(scenario.outsider)
    for _ in range(external_signup.SIGNUP_ATTEMPTS_PER_PERSON):
        refused(scenario, person, document="00000000000")
    with pytest.raises(external_signup.TooManyAttempts):
        sign_up(scenario, person)  # Even the right data, past the person's limit.
    monkeypatch.setattr(external_signup, "SIGNUP_ATTEMPTS_PER_IP", 2)
    ip = unique_ip()
    refused(scenario, verified(scenario.member), document="00000000000", ip=ip)
    refused(scenario, verified(scenario.admin_a), document="00000000000", ip=ip)
    with pytest.raises(external_signup.TooManyAttempts):
        sign_up(scenario, verified(scenario.dual), ip=ip)
    monkeypatch.setattr(external_signup, "SIGNUP_ATTEMPTS_PER_ORGANIZATION", 4)  # Eight counted above.
    with pytest.raises(external_signup.TooManyAttempts):
        sign_up(scenario, verified(scenario.external))
    calls = len(recognizer.calls)
    assert calls == external_signup.SIGNUP_ATTEMPTS_PER_PERSON + 2  # Throttled attempts never reach the app.


def test_the_pages(scenario, recognizer, handler, settings):
    settings.SKELETON_PUBLIC_SIGNUP = False
    # No button to a sign-up that is closed (#1490): only the way in.
    closed = Client().get(page_of(scenario)).content.decode()
    assert "Criar conta" not in closed and "Entrar" in closed
    settings.SKELETON_PUBLIC_SIGNUP = True
    anonymous = Client().get(page_of(scenario))
    assert anonymous.status_code == 200 and "Criar conta" in anonymous.content.decode()
    assert 'name="document"' not in anonymous.content.decode()
    unverified = Client()
    unverified.force_login(scenario.member)
    assert "Confirme o e-mail" in unverified.get(page_of(scenario)).content.decode()
    browser = Client(REMOTE_ADDR=unique_ip())
    browser.force_login(verified(scenario.outsider))
    page = browser.get(page_of(scenario)).content.decode()
    assert 'name="birth_date"' in page and 'name="document"' in page and 'method="post"' in page
    invalid = browser.post(page_of(scenario), {"birth_date": "not a date", "document": DOCUMENT})
    assert invalid.status_code == 400 and recognizer.calls == []  # A malformed field never reaches the app.
    wrong = browser.post(page_of(scenario), {"birth_date": "1980-05-17", "document": "00000000000"})
    assert wrong.status_code == 400 and "Inscrição não concluída" in wrong.content.decode()
    assert DOCUMENT not in wrong.content.decode() and "00000000000" not in wrong.content.decode()
    done = browser.post(page_of(scenario), {"birth_date": "1980-05-17", "document": DOCUMENT})
    assert done.status_code == 200 and "Inscrição concluída" in done.content.decode()
    again = browser.post(page_of(scenario), {"birth_date": "1980-05-17", "document": DOCUMENT})
    # Already admitted: the same page (but for the per-request nonce and token).
    assert again.status_code == 400 and neutral(again) == neutral(wrong)
    for _ in range(external_signup.SIGNUP_ATTEMPTS_PER_PERSON):
        last = browser.post(page_of(scenario), {"birth_date": "1980-05-17", "document": DOCUMENT})
    assert last.status_code == 429 and "Inscrição não concluída" in last.content.decode()


def test_the_organization_opens_and_closes_the_signup(scenario, client):
    from skeleton.audit.models import AuditEvent
    from tests import support

    found = Recognizer()
    with signup_open(scenario.b, APP, form=PatientForm, recognizer=found, enabled=False):
        service = ExternalAccessService()
        with acting_as(scenario.admin_a, scenario.a) as admin:
            policy = service.signup_policy(actor=admin, app_label=APP)
            assert (policy.enabled, policy.revision) == (False, 0)  # Off without a row in A.
            opened = service.configure_signup(actor=admin, app_label=APP, enabled=True, expected_revision=0)
            assert (opened.enabled, opened.revision) == (True, 1)
            with pytest.raises(Conflict):
                service.configure_signup(actor=admin, app_label=APP, enabled=False, expected_revision=0)
            with pytest.raises(InvalidInput):
                service.configure_signup(actor=admin, app_label="sk_tenancy", enabled=True, expected_revision=0)
        with acting_as(scenario.member, scenario.a) as member, pytest.raises(Forbidden):
            service.configure_signup(actor=member, app_label=APP, enabled=False, expected_revision=1)
        with system_context(reason="test:read", organization_id=scenario.a.pk):
            assert AuditEvent.objects.filter(model_label="sk_tenancy.externalsignuppolicy").exists()
        assert Client().get(page_of(scenario)).status_code == 200  # Open in A.
        assert Client().get(page_of(scenario, scenario.b)).status_code == 404  # Still off in B.
        # The administration page lists the app and closes it.
        admin_page = reverse("web:external", kwargs={"organization_id": scenario.a.pk})
        browser = support.login(verified(scenario.admin_a), password=scenario.password)
        html = browser.get(admin_page).content.decode()
        assert "Inscrição pelo portal" in html and page_of(scenario) in html
        closing = browser.post(
            reverse("web:external-signup-policy", kwargs={"organization_id": scenario.a.pk, "app_label": APP}),
            {"revision": "1", "csrfmiddlewaretoken": browser.cookies["csrftoken"].value},
        )
        assert closing.status_code == 302
        assert Client().get(page_of(scenario)).status_code == 404
