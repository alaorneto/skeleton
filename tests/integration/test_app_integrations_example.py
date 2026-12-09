"""The five integration surfaces together in the example app (#1200).

A provider calls the webhook of ``example_notes``; its job emails a single-use public link to the
note and acknowledges the event over HTTPS with the organization's secret; the reader opens the
link without an account and confirms. PostgreSQL with the runtime role; no network.
"""

import hashlib
import hmac
import json
import re

import pytest
from cryptography.fernet import Fernet
from django.core import mail
from django.test import Client

from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.outbound import outbound_double
from skeleton.testing.service_api import acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TOKEN = "provider-token-example"
READER = "reader@example.test"


def test_webhook_job_email_link_and_acknowledgment(settings):
    from examples.notes.models import Note
    from skeleton.system.app_secrets import write_secrets

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    scenario = build_service_scenario(Note, slug="integrations-example")
    note = scenario.create(scenario.a, code="n-1", title="Ata da reunião")
    with acting_as(scenario.admin_a, scenario.a):
        write_secrets("example_notes", user=scenario.admin_a, values={"provider_token": TOKEN})
    body = json.dumps({"id": "evt-42", "note_id": str(note.pk), "email": READER}).encode()
    signature = hmac.new(TOKEN.encode(), body, hashlib.sha256).hexdigest()
    hook = f"/hooks/{scenario.a.pk}/example_notes/provider/"
    answer = Client().post(hook, body, content_type="application/json", HTTP_X_NOTES_SIGNATURE=signature)
    assert answer.status_code == 200
    with outbound_double() as outbound:
        outbound.respond("POST", "https://api.notes-provider.example/v1/acks", status=204)
        run_pending_jobs()
        outbound.assert_all_used()
    [message] = mail.outbox
    assert message.to == [READER] and "Ata da reunião" in message.body
    path = re.search(r"https://app\.example\.test(/l/\S+/)", message.body).group(1)
    reader = Client(enforce_csrf_checks=True)
    page = reader.get(path)
    assert page.status_code == 200 and "Ata da reunião" in page.content.decode()
    done = reader.post(path, {"csrfmiddlewaretoken": reader.cookies["csrftoken"].value})
    assert done.status_code == 200 and "Leitura confirmada" in done.content.decode()
    assert reader.get(path).status_code == 404
