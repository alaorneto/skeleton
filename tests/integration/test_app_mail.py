"""MailService (#1205): an app's email, idempotent by key, sent by a retried job, the address kept out of logs.

PostgreSQL with the runtime role and the locmem mail backend of the test settings.
"""

import logging
import smtplib

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from skeleton.integrations.app_mail.delivery import MAX_ATTEMPTS, purge_app_mail
from skeleton.integrations.app_mail.models import AppMail
from skeleton.jobs.models import Job
from skeleton.service_api.errors import Conflict, ContextRequired, Forbidden, InvalidInput, Unavailable
from skeleton.service_api.mail import MailReceipt, MailService
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import acting_as, assert_service_contract, build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "examples.notes.integrations"
ADDRESS = "reader-1205@example.test"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="app-mail")


def send(organization, **kwargs):
    values = {"to": ADDRESS, "subject": "Confirme a leitura", "text": "Abra o link.", "idempotency_key": "k-1"}
    with system_context(reason="job:example_notes.process_provider", organization_id=organization.pk):
        return as_module(APP, MailService().send)(actor=None, **{**values, **kwargs})


def rows(organization):
    with system_context(reason="test:app-mail", organization_id=organization.pk):
        return list(AppMail.objects.order_by("created_at"))


def make_jobs_due(organization):
    with system_context(reason="test:app-mail", organization_id=organization.pk):
        Job.objects.filter(job_type="integrations.app_mail", state="queued").update(run_after=timezone.now())


def test_contract():
    assert_service_contract(MailService)


def test_the_message_is_sent_by_the_job_once_per_key(scenario):
    receipt = send(scenario.a, html="<p>Abra o link.</p>")
    assert isinstance(receipt, MailReceipt) and (receipt.state, receipt.duplicate) == ("pending", False)
    assert mail.outbox == []  # Only the job sends, after the commit.
    assert send(scenario.a, html="<p>Abra o link.</p>") == MailReceipt(receipt.sysid, "pending", True)
    run_pending_jobs()
    [message] = mail.outbox
    assert (message.to, message.subject, message.body) == ([ADDRESS], "Confirme a leitura", "Abra o link.")
    assert message.alternatives[0].content == "<p>Abra o link.</p>"
    [row] = rows(scenario.a)
    assert (row.state, row.attempts, row.sent_at is not None) == ("sent", 1, True)
    assert (row.recipient, row.subject, row.text, row.html) == ("", "", "", "")  # Blanked once sent.
    # The same key again: the first receipt, nothing sent; other content under the key is a conflict.
    assert send(scenario.a, html="<p>Abra o link.</p>").duplicate is True
    with pytest.raises(Conflict) as conflict:
        send(scenario.a, text="Outro texto.")
    assert conflict.value.code == "idempotency_mismatch"
    run_pending_jobs()
    assert len(mail.outbox) == 1
    # The key belongs to the organization: B sends its own.
    assert send(scenario.b).duplicate is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"to": "not-an-address"},
        {"to": f"{ADDRESS}\nBcc: other@example.test"},
        {"to": f"{ADDRESS}\r\n"},
        {"to": f"{ADDRESS}, other@example.test"},
        {"to": ""},
        {"subject": "Assunto\nBcc: other@example.test"},
        {"subject": "Assunto\r"},
        {"subject": ""},
        {"subject": "x" * 201},
        {"text": ""},
        {"idempotency_key": ""},
        {"idempotency_key": "k" * 201},
    ],
)
def test_invalid_addresses_and_header_injection_are_refused(scenario, kwargs):
    with pytest.raises(InvalidInput):
        send(scenario.a, **kwargs)
    assert rows(scenario.a) == []


def test_a_failing_backend_is_retried_and_the_address_never_reaches_a_log(scenario, monkeypatch, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    original, calls = EmailMultiAlternatives.send, []

    def flaky(self, fail_silently=False):
        calls.append(1)
        if len(calls) == 1:
            raise smtplib.SMTPRecipientsRefused({ADDRESS: (550, f"no mailbox {ADDRESS}".encode())})
        return original(self, fail_silently=fail_silently)

    monkeypatch.setattr(EmailMultiAlternatives, "send", flaky)
    send(scenario.a)
    run_pending_jobs()
    [row] = rows(scenario.a)
    assert (row.state, row.attempts, row.error_code) == ("pending", 1, "SMTPRecipientsRefused")
    with system_context(reason="test:app-mail", organization_id=scenario.a.pk):
        [job] = Job.objects.filter(job_type="integrations.app_mail")
        assert ADDRESS not in repr(job.payload) and ADDRESS not in job.last_error_code
    make_jobs_due(scenario.a)
    run_pending_jobs()
    assert [message.to for message in mail.outbox] == [[ADDRESS]]
    assert rows(scenario.a)[0].state == "sent"
    printed = "".join(capfd.readouterr())
    assert ADDRESS not in caplog.text and ADDRESS not in printed
    from skeleton.audit.models import AuditEvent
    from skeleton.events.models import DomainEvent

    with system_context(reason="test:app-mail", organization_id=scenario.a.pk):
        assert ADDRESS not in repr(list(AuditEvent.objects.values_list("changes", flat=True)))
        assert ADDRESS not in repr(list(DomainEvent.objects.values_list("data", flat=True)))


def test_the_message_is_given_up_after_the_last_attempt(scenario, monkeypatch):
    def broken(self, fail_silently=False):
        raise smtplib.SMTPServerDisconnected("down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", broken)
    send(scenario.a)
    for _ in range(MAX_ATTEMPTS):
        run_pending_jobs()
        make_jobs_due(scenario.a)
    [row] = rows(scenario.a)
    assert (row.state, row.attempts, row.error_code, row.recipient) == (
        "failed",
        MAX_ATTEMPTS,
        "SMTPServerDisconnected",
        "",
    )
    assert mail.outbox == []
    later = timezone.now() + timezone.timedelta(days=31)
    with system_context(reason="job:integrations.app_mail_retention", organization_id=scenario.a.pk):
        assert purge_app_mail(now=later) == 1


def test_only_an_enabled_app_in_an_organization_sends(scenario):
    with system_context(reason="test:not-an-app", organization_id=scenario.a.pk), pytest.raises(Forbidden):
        MailService().send(actor=None, to=ADDRESS, subject="x", text="x", idempotency_key="k")
    with system_context(reason="test:no-organization"), pytest.raises(ContextRequired):
        as_module(APP, MailService().send)(actor=None, to=ADDRESS, subject="x", text="x", idempotency_key="k")
    with scenario.application_disabled(), pytest.raises(Unavailable):
        send(scenario.a)
    # A member's action may queue an email too, in the tenant context of the request.
    with acting_as(scenario.member, scenario.a) as actor:
        receipt = as_module(APP, MailService().send)(
            actor=actor, to=ADDRESS, subject="x", text="x", idempotency_key="member"
        )
    assert receipt.duplicate is False
