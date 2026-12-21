"""Inbound webhooks of apps (#1203): declared, verified, recorded once and processed by the app's job.

PostgreSQL with the runtime role. ``example_notes`` declares the webhook ``provider``, verified by
the HMAC of the body with its secret ``provider_token`` (examples/notes/integrations.py).
"""

import hashlib
import hmac
import json
import uuid
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from django.test import Client
from django.utils import timezone

from skeleton.integrations.inbound.models import InboundDelivery
from skeleton.integrations.inbound.retention import purge_inbound_deliveries
from skeleton.jobs.models import Job
from skeleton.service_api.errors import ContextRequired, Forbidden, NotFound
from skeleton.service_api.inbound_webhooks import InboundWebhookService
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double
from skeleton.testing.service_api import acting_as, assert_service_contract, build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TOKEN = "provider-token-1203"
ACKS = "https://api.notes-provider.example/v1/acks"


@pytest.fixture(autouse=True)
def keyring(settings):
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]


@pytest.fixture
def scenario():
    from examples.notes.models import Note
    from skeleton.system.app_secrets import write_secrets

    scenario = build_service_scenario(Note, slug="inbound")
    with acting_as(scenario.admin_a, scenario.a):
        write_secrets("example_notes", user=scenario.admin_a, values={"provider_token": TOKEN})
    return scenario


def url(organization_id, code="provider", app="example_notes"):
    return f"/hooks/{organization_id}/{app}/{code}/"


def body(event_id="evt-1", **extra):
    return json.dumps({"id": event_id, "type": "read.requested", **extra}).encode()


def post(organization_id, data, *, secret=TOKEN, client=None, **kwargs):
    signature = hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
    client = client or Client(enforce_csrf_checks=True)  # No CSRF token, no session: still accepted.
    return client.post(
        url(organization_id, **kwargs), data, content_type="application/json", HTTP_X_NOTES_SIGNATURE=signature
    )


def deliveries(organization):
    with system_context(reason="test:inbound", organization_id=organization.pk):
        return list(InboundDelivery.objects.order_by("created_at"))


def jobs(organization):
    with system_context(reason="test:inbound", organization_id=organization.pk):
        return list(Job.objects.filter(job_type="example_notes.process_provider").values_list("payload", flat=True))


def test_contract():
    assert_service_contract(InboundWebhookService)


def test_a_verified_call_is_recorded_once_encrypted_and_processed_by_the_app_job(scenario):
    response = post(scenario.a.pk, body())
    assert (response.status_code, response.json()) == (200, {"received": True})
    [delivery] = deliveries(scenario.a)
    assert (delivery.app_label, delivery.code, delivery.provider_event_id) == ("example_notes", "provider", "evt-1")
    assert jobs(scenario.a) == [{"delivery_id": str(delivery.pk)}]
    stored = delivery.body.token  # The stored body is ciphertext, never the JSON.
    assert b"read.requested" not in stored.encode() and "evt-1" not in stored
    # A repeat of the provider: 200, no new delivery nor job.
    again = post(scenario.a.pk, body())
    assert (again.status_code, again.json()) == (200, {"received": True, "duplicate": True})
    assert len(deliveries(scenario.a)) == 1 and len(jobs(scenario.a)) == 1
    # The job runs in system context of the route's organization and acknowledges with the secret.
    with outbound_double() as outbound:
        outbound.respond("POST", ACKS, status=204)
        outcomes = run_pending_jobs()
    assert [(item.job_type, item.state) for item in outcomes if item.job_type.startswith("example_notes")] == [
        ("example_notes.process_provider", "succeeded")
    ]
    [ack] = outbound.requests
    assert ack.headers["Authorization"] == f"Bearer {TOKEN}" and ack.json() == {"event": "evt-1"}


def test_a_bad_signature_answers_401_and_writes_nothing(scenario):
    assert post(scenario.a.pk, body(), secret="wrong").status_code == 401
    unsigned = Client().post(url(scenario.a.pk), body(), content_type="application/json")
    assert unsigned.status_code == 401
    malformed = post(scenario.a.pk, b"not json")
    assert malformed.status_code == 401
    assert deliveries(scenario.a) == [] and jobs(scenario.a) == []


def test_only_a_declared_webhook_of_an_enabled_app_answers(scenario):
    assert post(scenario.a.pk, body(), code="undeclared").status_code == 404
    assert post(scenario.a.pk, body(), app="unknown_app").status_code == 404
    assert post(uuid.uuid4(), body()).status_code == 404  # Unknown organization.
    # Another organization, where the app is active but the secret is another one (unset): refused.
    assert post(scenario.b.pk, body()).status_code == 401
    with scenario.application_disabled():
        assert post(scenario.a.pk, body()).status_code == 404
    assert deliveries(scenario.a) == [] and deliveries(scenario.b) == []


def test_large_bodies_and_excess_rate_are_refused(scenario, settings):
    large = body(padding="x" * (256 * 1024))
    assert post(scenario.a.pk, large).status_code == 413
    settings.SKELETON_INBOUND_WEBHOOK_RATE_PER_MINUTE = 2
    assert [post(scenario.a.pk, body(f"evt-{index}")).status_code for index in range(3)] == [200, 200, 429]
    assert len(deliveries(scenario.a)) == 2


def test_a_webhook_that_takes_documents_accepts_a_larger_body_up_to_its_own_limit(scenario, monkeypatch, settings):
    """#1495: only the webhook that asks for it, above Django's own limit in memory and never past what it asked."""
    from dataclasses import replace

    from skeleton.integrations.inbound import registry

    key = ("example_notes", "provider")
    larger = replace(registry.get_registration(*key), max_body_bytes=4 * 1024 * 1024)
    monkeypatch.setitem(registry._registrations, key, larger)
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
    document = body("evt-document", padding="x" * (3 * 1024 * 1024))
    assert post(scenario.a.pk, document).status_code == 200
    (row,) = deliveries(scenario.a)
    read = as_module("examples.notes.integrations", InboundWebhookService().delivery)
    with system_context(reason="test:inbound", organization_id=scenario.a.pk):
        stored = read(actor=None, delivery_id=row.pk)
    assert stored.content() == document
    assert post(scenario.a.pk, body("evt-over", padding="x" * (4 * 1024 * 1024))).status_code == 413
    assert len(deliveries(scenario.a)) == 1


@pytest.mark.parametrize("limit", (0, -1, 10 * 1024 * 1024 + 1, 1.5, True, "1024"))
def test_the_body_limit_of_a_webhook_stays_within_the_ceiling(limit, monkeypatch):
    from skeleton.integrations.inbound import registry
    from skeleton.service_api.inbound_webhooks import register_inbound_webhook

    monkeypatch.setattr(registry, "_registrations", {})

    class Verifier:
        def verify(self, request):
            raise AssertionError

    with pytest.raises(ValueError):
        register_inbound_webhook("example_notes.provider", Verifier(), "example_notes.process", max_body_bytes=limit)
    register_inbound_webhook("example_notes.provider", Verifier(), "example_notes.process")
    assert registry.get_registration("example_notes", "provider").max_body_bytes == 256 * 1024


def test_the_get_challenge_is_answered_only_when_the_verifier_accepts(scenario):
    client = Client()
    answer = client.get(url(scenario.a.pk), {"challenge": "abc123"})
    assert (answer.status_code, answer.content) == (200, b"abc123")
    assert client.get(url(scenario.a.pk)).status_code == 404
    assert client.get(url(scenario.a.pk), {"challenge": "<script>"}).status_code == 404
    assert client.put(url(scenario.a.pk), body()).status_code == 405
    assert deliveries(scenario.a) == []


def test_only_the_owning_app_reads_a_delivery_in_system_context(scenario):
    post(scenario.a.pk, body())
    [delivery] = deliveries(scenario.a)
    read = as_module("examples.notes.integrations", InboundWebhookService().delivery)
    with system_context(reason="job:example_notes.process_provider", organization_id=scenario.a.pk):
        data = read(actor=None, delivery_id=delivery.pk)
        assert (data.event_id, data.json()["type"], data.body_purged) == ("evt-1", "read.requested", False)
        with pytest.raises(Forbidden):
            InboundWebhookService().delivery(actor=None, delivery_id=delivery.pk)  # Not an app.
        with pytest.raises(NotFound):
            read(actor=None, delivery_id=uuid.uuid4())
    with system_context(reason="job:example_notes.process_provider", organization_id=scenario.b.pk):
        with pytest.raises(NotFound):
            read(actor=None, delivery_id=delivery.pk)  # Another organization.
    with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ContextRequired):
        read(actor=actor, delivery_id=delivery.pk)


def test_retention_blanks_the_body_then_removes_the_row(scenario):
    post(scenario.a.pk, body())
    later = timezone.now() + timedelta(hours=73)
    with system_context(reason="job:integrations.inbound_retention", organization_id=scenario.a.pk):
        assert purge_inbound_deliveries(now=later) == 0
        row = InboundDelivery.objects.get()
        assert row.body == "" and row.body_purged_at is not None
        assert purge_inbound_deliveries(now=timezone.now() + timedelta(days=31)) == 1


def test_e067_reports_registrations_that_do_not_match_the_manifest(monkeypatch):
    from skeleton.integrations.inbound import registry
    from skeleton.system.checks.app_integrations import inbound_webhook_checks

    assert inbound_webhook_checks() == []
    monkeypatch.setattr(registry, "_registrations", {})
    assert [error.id for error in inbound_webhook_checks()] == ["skeleton.E067"]  # Declared, not registered.

    class Verifier:
        def verify(self, request):
            raise AssertionError

    registry.register("example_notes.provider", Verifier(), "webhooks.retention")  # A job of the core.
    registry.register("example_notes.undeclared", Verifier(), "example_notes.process_provider")
    messages = [error.msg for error in inbound_webhook_checks()]
    assert len(messages) == 2
    assert any("mesma app" in message for message in messages)
    assert any("não está declarado" in message for message in messages)
