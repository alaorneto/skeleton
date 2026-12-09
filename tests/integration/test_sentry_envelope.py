"""sentry-sdk 3 (#1175): an error in an authenticated view leaves only the redacted event.

The real SDK runs with the options of ``skeleton.observability.sentry`` and its Django and logging
integrations, sending to an in-memory transport: nothing reaches the network. The view raises with
an email and a token in the message, the request carries them in the query string, a cookie and a
header, and the person is signed in; none of it may reach the envelope.
"""

import json
import logging

import pytest
import sentry_sdk
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.test import Client, override_settings
from django.urls import include, path
from sentry_sdk.transport import Transport

from skeleton.accounts.services import bootstrap_identity
from skeleton.observability import sentry

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Sentry-envelope-password!1175"
EMAIL = "sentry-envelope@example.test"
TOKEN = "Sentry-Secret-Token-1175"
SENSITIVE = (EMAIL, TOKEN, PASSWORD, "Cookie-Secret-1175", "sessionid", "csrftoken", "Header-Secret-1175")
SENSITIVE += ("SELECT", "sk_accounts", "/sentry-boom/7/")  # SQL text and the raw path as transaction names.
# What an event may carry after before_send: the allowlist of skeleton.observability.sentry.
EVENT_KEYS = {*sentry.KEPT_KEYS, "sdk", "transaction", "transaction_info", "exception", "logentry", "extra"}
EVENT_KEYS |= {"tags", "request", "contexts", "breadcrumbs"}


@login_required
def boom(request, number):
    raise ValueError(f"cannot process {request.user.email} with {TOKEN}")


urlpatterns = [path("sentry-boom/<int:number>/", boom), path("", include(settings.ROOT_URLCONF))]


class CaptureTransport(Transport):
    envelopes: list = []

    def capture_envelope(self, envelope):
        CaptureTransport.envelopes.append(envelope)


@pytest.fixture
def capture():
    """sentry_sdk.init with the core options and a capture transport; the global client goes back after."""
    CaptureTransport.envelopes = []
    options = {**sentry.sentry_options(), "dsn": "https://public@o0.ingest.example.invalid/1"}
    sentry_sdk.init(transport=CaptureTransport, **options)
    yield CaptureTransport.envelopes
    sentry_sdk.get_client().close(timeout=2)
    sentry_sdk.get_global_scope().set_client(None)


def items(envelopes):
    sentry_sdk.get_client().flush(timeout=2)
    return [(item.type, item.payload.json) for envelope in envelopes for item in envelope.items]


@override_settings(ROOT_URLCONF=__name__, DEBUG=False)
def test_an_error_in_an_authenticated_view_leaves_only_the_redacted_event(capture):
    bootstrap_identity(email=EMAIL, organization="sentry-envelope", name="Sentry envelope", password=PASSWORD)
    client = Client(raise_request_exception=False, HTTP_X_SECRET="Header-Secret-1175")
    assert client.post("/accounts/login/", {"login": EMAIL, "password": PASSWORD}).status_code == 302
    client.cookies["tracking"] = "Cookie-Secret-1175"

    response = client.get(f"/sentry-boom/7/?email={EMAIL}&token={TOKEN}")

    assert response.status_code == 500
    sent = items(capture)
    assert [kind for kind, _ in sent] == ["event"]  # No transaction, span, log, session nor client report.
    event = sent[0][1]
    text = json.dumps(event)
    for value in SENSITIVE:
        assert value not in text, value
    assert set(event) <= EVENT_KEYS, set(event) - EVENT_KEYS
    # sentry-sdk 3 extracts no request field with data_collection closed; at most the method passes.
    assert event.get("request", {"method": "GET"}) == {"method": "GET"}
    # Without tracing the SDK 3 names the transaction after the last no-op span (here a query):
    # only a value shaped as a route pattern may pass.
    if "transaction" in event:
        assert event["transaction_info"] == {"source": "route"} and event["transaction"].startswith("/")
    (exception,) = event["exception"]["values"]
    assert exception["type"] == "ValueError" and "value" not in exception
    assert set(exception) <= {"type", "module", "mechanism", "stacktrace"}
    for frame in exception["stacktrace"]["frames"]:
        assert set(frame) <= {"filename", "lineno", "function", "module", "in_app"}
        assert "/" not in frame["filename"] and "\\" not in frame["filename"]
    assert set(event.get("tags", {})) <= {sentry.REQUEST_ID_TAG, sentry.EVENT_TAG}
    assert set(event.get("contexts", {})) <= {"trace", "runtime"}
    for crumb in event.get("breadcrumbs", {}).get("values", []):
        assert set(crumb) <= {"type", "category", "level", "timestamp"}


def test_error_logs_become_redacted_events_and_no_record_becomes_a_sentry_log(capture):
    logger = logging.getLogger("skeleton.tests.sentry")
    logger.info("signed in as %s", EMAIL, extra={"event": "auth.login"})
    logger.error("job failed for %s with %s", EMAIL, TOKEN, extra={"event": "job.dead", "status": 500})

    sent = items(capture)
    assert [kind for kind, _ in sent] == ["event"]
    event = sent[0][1]
    text = json.dumps(event)
    for value in SENSITIVE:
        assert value not in text, value
    assert event["logentry"] == {"message": "job.dead"}
    assert event["extra"] == {"status": 500}
    assert event["tags"][sentry.EVENT_TAG] == "job.dead"
