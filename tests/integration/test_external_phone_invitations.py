"""Portal invitations by phone (#1422): the app's channel, the one-time code, its limits and what never shows.

Runs on PostgreSQL with the runtime role.
"""

import logging
import re
import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.urls import reverse

from skeleton.service_api import InvalidInput
from skeleton.service_api.external import ExternalAccessService
from skeleton.tenancy import external
from skeleton.tenancy.context import system_context
from skeleton.testing.external import external_scenario, phone_channel_double
from skeleton.testing.service_api import acting_as

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "example_notes"
PHONE = "+5511912345678"
OTHER_PHONE = "+5521998765432"


@pytest.fixture
def scenario(settings):
    from skeleton.testing.applications import activate_app, open_app

    settings.SKELETON_PUBLIC_URL = "https://portal.example.test"
    found = external_scenario("ext-phone")
    open_app(APP)
    for organization in (found.a, found.b):
        activate_app(APP, organization.pk)
    return found


@pytest.fixture
def channel():
    with phone_channel_double(APP) as double:
        yield double


def invite(scenario, *, phone=PHONE, subject=None, key=None):
    with acting_as(scenario.admin_a, scenario.a) as user:
        return ExternalAccessService().invite(
            actor=user,
            phone=phone,
            app_label=APP,
            subject_ref=subject or uuid.UUID(int=1),
            idempotency_key=key or uuid.uuid4().hex,
        )


def token_of(url):
    return re.search(r"/portal/invite/[0-9a-f-]+/([A-Za-z0-9_-]+)/", url).group(1)


def invited(scenario, channel, capture, **kwargs):
    with capture(execute=True):
        info = invite(scenario, **kwargs)
    return info, token_of(channel.last("invitation").url)


def code_for(scenario, channel, capture, user, token):
    with capture(execute=True):
        external.send_phone_code(user=user, organization_id=scenario.a.pk, token=token, ip="203.0.113.7")
    return channel.last("code").code


def accept(scenario, user, token, code):
    return external.accept_phone(user=user, organization_id=scenario.a.pk, token=token, code=code, ip="203.0.113.7")


def refused(scenario, user, token, code):
    with pytest.raises(ValidationError) as error:
        accept(scenario, user, token, code)
    assert error.value.code == "invalid_invitation"


def verified(user):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:verified-email"):
        EmailAddress.objects.get_or_create(user=user, email=user.email, defaults={"verified": True, "primary": True})
    return user


def invitation_row(scenario, sysid):
    from skeleton.tenancy.models import ExternalInvitation

    with system_context(reason="test:read", organization_id=scenario.a.pk):
        return ExternalInvitation.objects.get(pk=sysid)


def test_the_invitation_goes_through_the_app_channel_and_the_phone_is_personal(
    scenario, channel, django_capture_on_commit_callbacks
):
    from skeleton.audit.models import AuditEvent

    sent = len(mail.outbox)
    info, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    assert (info.email, info.phone, info.accepted) == ("", PHONE, False)
    assert len(mail.outbox) == sent  # No email for a phone invitation.
    message = channel.last("invitation")
    assert (message.phone, message.app_label, message.invitation_id) == (PHONE, APP, info.sysid)
    assert message.url in message.text and token not in invitation_row(scenario, info.sysid).token_digest
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        event = AuditEvent.objects.get(record_sysid=info.sysid, operation="create")
    assert event.changes["phone"]["new"] == "[REDACTED]" and PHONE not in str(event.changes)


def test_what_the_invitation_needs(scenario, channel):
    with acting_as(scenario.admin_a, scenario.a) as user:
        service = ExternalAccessService()
        common = {"actor": user, "app_label": APP, "subject_ref": uuid.UUID(int=4)}
        for arguments in (
            {"email": "both@ext-phone.example.test", "phone": PHONE},  # Both.
            {},  # Neither.
            {"phone": "11912345678"},  # Not E.164.
            {"phone": "+55 11 91234-5678"},
        ):
            with pytest.raises(InvalidInput) as error:
                service.invite(**common, **arguments, idempotency_key=uuid.uuid4().hex)
            assert PHONE not in str(error.value.details if hasattr(error.value, "details") else error.value)
    external._phone_channels.pop(APP)  # The app declares no channel.
    with acting_as(scenario.admin_a, scenario.a) as user, pytest.raises(InvalidInput):
        ExternalAccessService().invite(
            actor=user, phone=PHONE, app_label=APP, subject_ref=uuid.UUID(int=4), idempotency_key="no-channel"
        )


def test_invitation_code_acceptance_and_the_verified_phone(
    scenario, channel, django_capture_on_commit_callbacks, monkeypatch
):
    from skeleton.accounts.models import UserProfile
    from skeleton.audit.models import AuditEvent
    from skeleton.tenancy.models import ExternalAccess

    calls = []
    monkeypatch.setitem(external._handlers, APP, lambda access, user, subject: calls.append((access, user, subject)))
    info, token = invited(scenario, channel, django_capture_on_commit_callbacks, subject=uuid.UUID(int=9))
    code = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    message = channel.last("code")
    assert re.fullmatch(r"[0-9]{6}", code) and code in message.text and message.phone == PHONE
    row = invitation_row(scenario, info.sysid)
    assert row.code_digest and code not in row.code_digest and row.code_requested_by == scenario.outsider.pk
    access = accept(scenario, scenario.outsider, token, code)
    assert calls == [(access.pk, scenario.outsider.pk, uuid.UUID(int=9))]
    with system_context(reason="test:read", organization_id=scenario.a.pk):
        assert ExternalAccess.objects.get(user=scenario.outsider).is_active
        events = list(AuditEvent.objects.filter(record_sysid=info.sysid))
    assert all(code not in str(event.changes) and PHONE not in str(event.changes) for event in events)
    assert any(event.changes.get("code_digest", {}).get("new") == "[REDACTED]" for event in events)
    with system_context(reason="test:read"):
        profile = UserProfile.objects.get(user=scenario.outsider)
    from skeleton.accounts.services import bootstrap_identity
    from skeleton.tenancy.context import request_context

    platform, _ = bootstrap_identity(
        email="phone-platform@example.test", organization="phone-platform", name="Platform", password=scenario.password
    )
    # Global audit events are readable only by the platform (skeleton_audit_select).
    with request_context(actor=platform, request_id=uuid.uuid4(), source="test:read-global-audit"):
        profile_events = list(AuditEvent.objects.filter(record_sysid=profile.pk))
    assert profile.phone == PHONE and profile.phone_verified_at is not None
    assert all(PHONE not in str(event.changes) for event in profile_events)
    assert any(event.changes.get("phone", {}).get("new") == "[REDACTED]" for event in profile_events), [
        (event.operation, event.organization_id, event.changes) for event in profile_events
    ]
    assert invitation_row(scenario, info.sysid).code_digest == ""  # Spent.
    refused(scenario, scenario.outsider, token, code)  # Reused: the invitation is accepted.


def test_a_wrong_code_counts_and_the_limit_stops_the_right_one(scenario, channel, django_capture_on_commit_callbacks):
    info, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    code = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    wrong = "000000" if code != "000000" else "111111"
    for attempt in range(1, external.PHONE_CODE_ATTEMPTS + 1):
        refused(scenario, scenario.outsider, token, wrong)
        assert invitation_row(scenario, info.sysid).code_attempts == attempt  # Kept despite the refusal.
    refused(scenario, scenario.outsider, token, code)  # Past the limit, even the right code.
    for malformed in ("", "12345", "1234567", "abcdef", None, 123456):
        refused(scenario, scenario.outsider, token, malformed)
    # A new code starts over.
    fresh = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    assert accept(scenario, scenario.outsider, token, fresh).is_active


def test_an_expired_or_replaced_code_is_refused(scenario, channel, django_capture_on_commit_callbacks, monkeypatch):
    from django.utils import timezone

    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    first = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    second = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    if first != second:
        refused(scenario, scenario.outsider, token, first)  # Replaced by the second.
    later = timezone.now() + timedelta(minutes=external.PHONE_CODE_TTL_MINUTES + 1)
    monkeypatch.setattr(external.timezone, "now", lambda: later)
    refused(scenario, scenario.outsider, token, second)  # Expired.


def test_the_code_belongs_to_the_account_that_asked_for_it(scenario, channel, django_capture_on_commit_callbacks):
    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    code = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    refused(scenario, scenario.member, token, code)  # Another account with the same link.
    # Another number's invitation does not take this code either.
    _, other_token = invited(
        scenario, channel, django_capture_on_commit_callbacks, phone=OTHER_PHONE, subject=uuid.UUID(int=5)
    )
    refused(scenario, scenario.outsider, other_token, code)
    assert accept(scenario, scenario.outsider, token, code).is_active


def test_the_email_path_never_accepts_a_phone_invitation(scenario, channel, django_capture_on_commit_callbacks):
    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    with pytest.raises(ValidationError):
        external.accept(user=verified(scenario.outsider), organization_id=scenario.a.pk, token=token)
    with django_capture_on_commit_callbacks(execute=True), acting_as(scenario.admin_a, scenario.a) as user:
        ExternalAccessService().invite(
            actor=user,
            email=scenario.outsider.email,
            app_label=APP,
            subject_ref=uuid.UUID(int=6),
            idempotency_key="by-email",
        )
    email_token = re.search(r"/portal/invite/[0-9a-f-]+/([A-Za-z0-9_-]+)/", mail.outbox[-1].body).group(1)
    with pytest.raises(ValidationError):  # Nor the code path an email invitation.
        external.send_phone_code(user=scenario.outsider, organization_id=scenario.a.pk, token=email_token)
    with pytest.raises(ValidationError):
        accept(scenario, scenario.outsider, email_token, "123456")


def test_codes_are_limited_per_number_and_per_ip(scenario, channel, django_capture_on_commit_callbacks, monkeypatch):
    monkeypatch.setattr(external, "PHONE_CODES_PER_HOUR", 2)
    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    for _ in range(2):
        code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    with pytest.raises(external.TooManyAttempts):
        external.send_phone_code(user=scenario.outsider, organization_id=scenario.a.pk, token=token, ip="198.51.100.1")
    # Another account and another IP still hit the number's limit.
    with pytest.raises(external.TooManyAttempts):
        external.send_phone_code(user=scenario.member, organization_id=scenario.a.pk, token=token, ip="198.51.100.2")
    # The same IP is limited for another number too.
    _, other = invited(
        scenario, channel, django_capture_on_commit_callbacks, phone=OTHER_PHONE, subject=uuid.UUID(int=8)
    )
    with pytest.raises(external.TooManyAttempts):
        external.send_phone_code(user=scenario.dual, organization_id=scenario.a.pk, token=other, ip="203.0.113.7")


def test_verification_attempts_are_limited_per_number(
    scenario, channel, django_capture_on_commit_callbacks, monkeypatch
):
    monkeypatch.setattr(external, "ACCEPT_ATTEMPTS_PER_HOUR", 3)
    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    for user, ip in (
        (scenario.outsider, "198.51.100.3"),
        (scenario.member, "198.51.100.4"),
        (scenario.dual, "198.51.100.5"),
    ):
        with pytest.raises(ValidationError):
            external.accept_phone(user=user, organization_id=scenario.a.pk, token=token, code="999999", ip=ip)
    with pytest.raises(external.TooManyAttempts):
        external.accept_phone(
            user=scenario.admin_a, organization_id=scenario.a.pk, token=token, code="999999", ip="198.51.100.6"
        )


def test_a_failing_channel_is_logged_without_the_number_or_the_code(
    scenario, django_capture_on_commit_callbacks, caplog
):
    from skeleton.tenancy.external import register_external_phone_channel

    def broken(message):
        raise RuntimeError(f"provider refused {message.phone} {message.code}")

    external._phone_channels.pop(APP, None)
    register_external_phone_channel(APP, broken)
    try:
        with caplog.at_level(logging.INFO):
            with django_capture_on_commit_callbacks(execute=True):
                info = invite(scenario)
    finally:
        external._phone_channels.pop(APP, None)
    failures = [record for record in caplog.records if getattr(record, "event", "") == "external.phone_delivery_failed"]
    assert len(failures) == 1 and failures[0].target_sysid == str(info.sysid)
    assert PHONE not in caplog.text and PHONE not in str(vars(failures[0]))


def test_the_pages_never_show_the_number_or_the_code(scenario, channel, django_capture_on_commit_callbacks, caplog):
    from django.test import Client

    from tests import support

    with caplog.at_level(logging.INFO):
        _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
        page = reverse("external-invitation", kwargs={"organization_id": scenario.a.pk, "token": token})
        anonymous = Client().get(page).content.decode()
        assert "5678" in anonymous and PHONE not in anonymous and PHONE[3:-4] not in anonymous
        person = support.login(verified(scenario.outsider), password=scenario.password)
        csrf = person.cookies["csrftoken"].value
        with django_capture_on_commit_callbacks(execute=True):
            sent = person.post(page, {"csrfmiddlewaretoken": csrf, "action": "send"})
        code = channel.last("code").code
        assert sent.status_code == 200 and code not in sent.content.decode() and PHONE not in sent.content.decode()
        assert 'autocomplete="one-time-code"' in sent.content.decode()
        wrong = "000000" if code != "000000" else "111111"
        neutral = person.post(page, {"csrfmiddlewaretoken": csrf, "action": "confirm", "code": wrong})
        refusal = neutral.content.decode()
        # #1490: the form again, with one message; the typed code is not written back.
        assert neutral.status_code == 200 and "Código não aceito" in refusal and "Convite indisponível" not in refusal
        assert f'value="{wrong}"' not in refusal and PHONE not in refusal
        assert 'autocomplete="one-time-code"' in refusal
        accepted = person.post(page, {"csrfmiddlewaretoken": csrf, "action": "confirm", "code": code})
        assert accepted.status_code == 200 and "Convite aceito" in accepted.content.decode()
        assert person.get(page).status_code == 400  # Used: the neutral page.
    assert PHONE not in caplog.text and code not in caplog.text
    assert code not in page and PHONE not in page


def test_the_channel_runs_in_the_system_context_of_the_invitation_organization(
    scenario, django_capture_on_commit_callbacks
):
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.external import register_external_phone_channel

    seen = []

    def channel(message):
        context = current_context()
        seen.append((context.system, context.organization_id, message.organization_id))

    external._phone_channels.pop(APP, None)
    register_external_phone_channel(APP, channel)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            invite(scenario)
    finally:
        external._phone_channels.pop(APP, None)
    assert seen == [(True, scenario.a.pk, scenario.a.pk)]


def body_of(response):
    """The page without what changes at every request: the CSRF token."""
    html = re.search(r"<main.*?</main>", response.content.decode(), re.S).group(0)
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "", html)


def test_every_refusal_of_a_code_answers_the_same_page_and_keeps_the_limits(
    scenario, channel, django_capture_on_commit_callbacks, monkeypatch
):
    """#1490: wrong, malformed, foreign, never requested, expired or past the attempts: one answer."""
    from django.utils import timezone

    from tests import support

    info, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    page = reverse("external-invitation", kwargs={"organization_id": scenario.a.pk, "token": token})
    person = support.login(verified(scenario.outsider), password=scenario.password)
    other = support.login(verified(scenario.member), password=scenario.password)
    for client in (person, other):
        client.get(page)  # The first page takes the "signed in" message with it.

    def confirm(client, code):
        response = client.post(
            page, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, "action": "confirm", "code": code}
        )
        assert response.status_code == 200  # A 4xx would roll back the attempt the service counted.
        return body_of(response)

    never_requested = confirm(person, "123456")
    assert "Código não aceito" in never_requested
    code = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    wrong = "000000" if code != "000000" else "111111"
    assert "Confirmar e aceitar o convite" in person.get(page).content.decode()  # A reload keeps the field.
    assert confirm(person, wrong) == never_requested
    assert confirm(person, "abc") == never_requested
    assert confirm(other, code) == never_requested  # The right code, with another account.
    assert invitation_row(scenario, info.sysid).code_attempts == 2  # Only the account's own tries count.
    for _ in range(external.PHONE_CODE_ATTEMPTS - 2):
        assert confirm(person, wrong) == never_requested
    assert confirm(person, code) == never_requested  # Past the limit, even the right code.
    fresh = code_for(scenario, channel, django_capture_on_commit_callbacks, scenario.outsider, token)
    later = timezone.now() + timedelta(minutes=external.PHONE_CODE_TTL_MINUTES + 1)
    with monkeypatch.context() as clock:
        clock.setattr(external.timezone, "now", lambda: later)
        assert confirm(person, fresh) == never_requested
    monkeypatch.setattr(external, "ACCEPT_ATTEMPTS_PER_HOUR", 1)
    limited = person.post(
        page, {"csrfmiddlewaretoken": person.cookies["csrftoken"].value, "action": "confirm", "code": fresh}
    )
    assert limited.status_code == 429 and "Convite indisponível" in limited.content.decode()


def test_an_invitation_that_is_not_live_keeps_the_neutral_page(scenario, channel, django_capture_on_commit_callbacks):
    """#1490: the form never comes back for an unknown, revoked or closed invitation."""
    from skeleton.testing.external import enable_portal
    from tests import support

    info, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    person = support.login(verified(scenario.outsider), password=scenario.password)
    person.get(reverse("external-invitation", kwargs={"organization_id": scenario.a.pk, "token": token}))

    def confirm(value):
        address = reverse("external-invitation", kwargs={"organization_id": scenario.a.pk, "token": value})
        csrf = person.cookies["csrftoken"].value
        response = person.post(address, {"csrfmiddlewaretoken": csrf, "action": "confirm", "code": "123456"})
        assert response.status_code == 400
        return body_of(response)

    unknown = confirm("x" * 43)
    assert "Convite indisponível" in unknown and "Código não aceito" not in unknown
    enable_portal(scenario.a, enabled=False)
    assert confirm(token) == unknown
    enable_portal(scenario.a)
    row = invitation_row(scenario, info.sysid)
    with acting_as(scenario.admin_a, scenario.a) as admin:
        ExternalAccessService().revoke_invitation(actor=admin, invitation_id=row.pk, expected_revision=row.revision)
    assert confirm(token) == unknown


def test_a_phone_invitation_never_opens_the_sign_up(scenario, channel, django_capture_on_commit_callbacks):
    """#1490: the link proves a phone, not an email address, so it is no permission to create an account."""
    from django.test import Client

    _, token = invited(scenario, channel, django_capture_on_commit_callbacks)
    page = reverse("external-invitation", kwargs={"organization_id": scenario.a.pk, "token": token})
    visitor = Client()
    html = visitor.get(page).content.decode()
    assert external.SESSION_KEY not in visitor.session and "Criar conta" not in html
    assert "Cadastro por convite" in visitor.get(reverse("account_signup")).content.decode()
