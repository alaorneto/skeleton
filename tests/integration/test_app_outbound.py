"""OutboundService (#1201): an app calls only the hosts its manifest declares, never during a page.

PostgreSQL with the runtime role. ``example_notes`` declares ``api.notes-provider.example``.
"""

import socket
import time
from dataclasses import replace

import pytest
from django.db import connection

from skeleton.common import outbound_http
from skeleton.service_api import outbound
from skeleton.service_api.errors import Forbidden, InvalidInput, Unavailable
from skeleton.service_api.outbound import OutboundResponse, OutboundService
from skeleton.tenancy.context import system_context
from skeleton.testing.outbound import NetworkAccessBlocked, block_network, outbound_double
from skeleton.testing.service_api import assert_service_contract, build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "examples.notes.integrations"
ACKS = "https://api.notes-provider.example/v1/acks"
# Split so the private-key detector of the hooks does not take a test marker for a key.
KEY_HEADER = "-----BEGIN " + "PRIVATE KEY-----"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="outbound")


def call(**kwargs):
    """``OutboundService().request`` from a module of the example app, as its job does."""
    return as_module(APP, OutboundService().request)(actor=None, **kwargs)


def in_job(organization, function):
    with system_context(reason="job:example_notes.process_provider", organization_id=organization.pk):
        return function()


def test_contract():
    assert_service_contract(OutboundService)


def test_a_declared_host_answers_through_the_double_in_a_system_job(scenario):
    with outbound_double() as outbound:
        outbound.respond("POST", ACKS, status=201, json={"ok": True}, headers={"X-Request-Id": "r1"})
        response = in_job(
            scenario.a,
            lambda: call(method="post", url=ACKS, headers={"Content-Type": "application/json"}, body='{"a": 1}'),
        )
    assert isinstance(response, OutboundResponse)
    assert (response.status, response.json(), response.truncated) == (201, {"ok": True}, False)
    assert response.header("x-request-id") == "r1"
    assert [(item.method, item.url, item.json()) for item in outbound.requests] == [("POST", ACKS, {"a": 1})]
    outbound.assert_all_used()


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example/v1/acks",
        "https://evil.notes-provider.example/v1/acks",  # A subdomain is another host.
        "https://api.notes-provider.example:8443/v1/acks",  # Another port of a declared host.
        "http://api.notes-provider.example/v1/acks",  # Port 80 is not declared.
        "https://127.0.0.1/v1/acks",
    ],
)
def test_an_undeclared_host_is_refused_before_any_name_resolution(scenario, url):
    with block_network(), outbound_double() as outbound:
        with pytest.raises(Forbidden) as refused:
            in_job(scenario.a, lambda: call(method="GET", url=url))
    assert refused.value.code == "refused:host_not_declared"
    assert outbound.requests == []  # Never reached the transport: no DNS, no socket.


def test_a_declared_host_that_resolves_to_a_private_address_is_refused(scenario, monkeypatch):
    """The real outbound client keeps its SSRF guard: the declared name pointing at 10.0.0.5 is refused."""
    resolved = []

    def resolver(host, port, *args, **kwargs):
        resolved.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.5", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    with pytest.raises(Forbidden) as refused:
        in_job(scenario.a, lambda: call(method="GET", url=ACKS))
    assert refused.value.code == "refused:blocked_address"
    assert resolved == ["api.notes-provider.example"]


def test_redirects_are_returned_not_followed_and_large_bodies_are_cut(scenario):
    with outbound_double() as outbound:
        outbound.respond("GET", ACKS, status=302, headers={"Location": "https://10.0.0.5/"})
        outbound.respond("GET", ACKS, status=200, body=b"x" * 5000)
        redirect = in_job(scenario.a, lambda: call(method="GET", url=ACKS))
        large = in_job(scenario.a, lambda: call(method="GET", url=ACKS, max_response_bytes=1024))
    assert (redirect.status, redirect.header("location")) == (302, "https://10.0.0.5/")
    assert len(outbound.requests) == 2  # The redirect was not followed.
    assert (large.truncated, len(large.content())) == (True, 1024)


def test_a_job_takes_a_file_up_to_16_mib(scenario):
    """The photo a job downloads (#1463): past the old 1 MiB, within the new ceiling."""
    body = b"x" * (3 * 1024 * 1024)
    with outbound_double() as outbound:
        outbound.respond("GET", ACKS, status=200, body=body)
        taken = in_job(scenario.a, lambda: call(method="GET", url=ACKS, max_response_bytes=16 * 1024 * 1024))
    assert (taken.truncated, len(taken.content())) == (False, len(body))


def test_a_job_sends_its_file_up_to_16_mib(scenario):
    """The recording a job sends to a provider (#1469): past the old 1 MiB of body."""
    body = b"x" * (3 * 1024 * 1024)
    with outbound_double() as outbound:
        outbound.respond("POST", ACKS, status=200, body=b"{}")
        sent = in_job(scenario.a, lambda: call(method="POST", url=ACKS, body=body))
    assert sent.status == 200 and len(outbound.requests[0].body) == len(body)


def _idle_limit():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('idle_in_transaction_session_timeout')")
        return cursor.fetchone()[0]


@pytest.mark.parametrize("fails", [False, True])
def test_a_long_call_keeps_the_transaction_of_the_job_and_gives_the_limit_back(scenario, monkeypatch, fails):
    """A model that writes for minutes (#1480): the database would end the idle transaction at 60 s."""
    seen = []

    def transport(method, url, **options):
        seen.append((options.get("timeout_seconds"), _idle_limit()))
        if fails:
            raise outbound_http.OutboundRequestFailed("late")
        return outbound_http.OutboundResponse(status=200, headers={}, body=b"{}", truncated=False)

    monkeypatch.setattr(outbound, "transport", transport)

    def job():
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('idle_in_transaction_session_timeout', '60s', true)")
        for options in ({}, {"timeout_seconds": 240}, {"timeout_seconds": 5}):
            if fails:
                with pytest.raises(Unavailable):
                    call(method="GET", url=ACKS, **options)
            else:
                call(method="GET", url=ACKS, **options)
            assert _idle_limit() == "1min"

    in_job(scenario.a, job)
    assert seen == [(None, "1min"), (240, "270s"), (5, "1min")]


def test_the_wait_is_never_shortened_and_the_transaction_survives_it(scenario, monkeypatch):
    """The session itself outlives the call; a higher limit, or none, stays as it is."""

    def transport(method, url, **options):
        time.sleep(1.5)
        return outbound_http.OutboundResponse(status=200, headers={}, body=b"{}", truncated=False)

    monkeypatch.setattr(outbound, "transport", transport)

    def job(limit):
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('idle_in_transaction_session_timeout', %s, true)", [limit])
        call(method="GET", url=ACKS, timeout_seconds=30)
        return _idle_limit()

    assert in_job(scenario.a, lambda: job("1s")) == "1s"
    assert in_job(scenario.a, lambda: job("0")) == "0"


def test_the_double_records_the_limit_the_app_asked_for(scenario):
    with outbound_double() as double:
        double.respond("POST", ACKS)
        double.respond("POST", ACKS)
        in_job(scenario.a, lambda: call(method="POST", url=ACKS))
        in_job(scenario.a, lambda: call(method="POST", url=ACKS, timeout_seconds=180))
    assert [item.timeout_seconds for item in double.requests] == [20, 180]


def test_refusals_and_network_failures_keep_their_public_codes(scenario):
    with outbound_double() as outbound:
        outbound.refuse("GET", ACKS, code="blocked_address")
        outbound.fail("GET", ACKS)
        with pytest.raises(Forbidden) as refused:
            in_job(scenario.a, lambda: call(method="GET", url=ACKS))
        with pytest.raises(Unavailable) as failed:
            in_job(scenario.a, lambda: call(method="GET", url=ACKS))
    assert (refused.value.code, failed.value.code) == ("refused:blocked_address", "network_error")


def test_invalid_input_is_refused(scenario):
    with outbound_double():
        for kwargs in (
            {"method": "CONNECT", "url": ACKS},
            {"method": "GET", "url": ACKS, "max_response_bytes": 16 * 1024 * 1024 + 1},
            {"method": "GET", "url": ACKS, "timeout_seconds": 0},
            {"method": "GET", "url": ACKS, "timeout_seconds": 241},
            {"method": "GET", "url": ACKS, "timeout_seconds": True},
            {"method": "GET", "url": ACKS, "timeout_seconds": 30.5},
            {"method": "GET", "url": ACKS, "timeout_seconds": "30"},
            {"method": "GET", "url": ACKS, "headers": {"X-Bad": "a\r\nInjected: 1"}},
            {"method": "GET", "url": ACKS, "headers": {"Bad Name": "x"}},
            {"method": "POST", "url": ACKS, "body": b"x" * (16 * 1024 * 1024 + 1)},
            {"method": "GET", "url": ""},
        ):
            with pytest.raises(InvalidInput):
                in_job(scenario.a, lambda kwargs=kwargs: call(**kwargs))


def test_refused_during_a_request_outside_an_app_and_with_the_app_disabled(scenario):
    from skeleton.common.request_timing import timed_request

    with outbound_double():
        with timed_request(), pytest.raises(Forbidden) as in_request:
            in_job(scenario.a, lambda: call(method="GET", url=ACKS))
        assert in_request.value.code == "outbound_in_request"
        with pytest.raises(Forbidden) as not_app:
            in_job(scenario.a, lambda: OutboundService().request(actor=None, method="GET", url=ACKS))
        assert not_app.value.code == "caller_not_app"
        with scenario.application_disabled(), pytest.raises(Unavailable):
            in_job(scenario.a, lambda: call(method="GET", url=ACKS))


def test_the_double_fails_a_test_that_goes_to_the_network(scenario):
    with outbound_double():
        with pytest.raises(NetworkAccessBlocked):
            in_job(scenario.a, lambda: call(method="GET", url=ACKS))  # Not prepared with respond().
        with pytest.raises(NetworkAccessBlocked):
            socket.create_connection(("example.com", 443))
        with pytest.raises(NetworkAccessBlocked):
            socket.getaddrinfo("example.com", 443)
    assert socket.getaddrinfo is not None  # Restored after the block.


def test_e065_reports_a_declared_port_the_instance_does_not_allow(settings, monkeypatch):
    from skeleton.system.app_registry import get_app
    from skeleton.system.checks import app_integrations

    notes = get_app("example_notes")
    monkeypatch.setattr(
        app_integrations,
        "_apps",
        lambda: (replace(notes, outbound_hosts=(("api.notes-provider.example", 8443),)),),
    )
    settings.SKELETON_OUTBOUND_HTTP_PORTS = [443]
    assert [error.id for error in app_integrations.outbound_port_checks()] == ["skeleton.E065"]
    settings.SKELETON_OUTBOUND_HTTP_PORTS = [443, 8443]
    assert app_integrations.outbound_port_checks() == []


def test_a_client_certificate_reaches_the_transport_and_the_double_keeps_only_that_it_came(scenario):
    """#1450: the pair goes to the transport; the double records that it came, never the PEM."""
    from skeleton.service_api.outbound import ClientCertificate

    pair = ClientCertificate("-----BEGIN CERTIFICATE-----\nAA\n-----END CERTIFICATE-----\n", KEY_HEADER + "\nAA\n")
    with outbound_double() as outbound:
        outbound.respond("POST", ACKS, status=201, json={})
        outbound.respond("POST", ACKS, status=201, json={})
        in_job(scenario.a, lambda: call(method="POST", url=ACKS, body="{}", client_certificate=pair))
        in_job(scenario.a, lambda: call(method="POST", url=ACKS, body="{}"))
    assert [item.client_certificate for item in outbound.requests] == [True, False]
    assert "PRIVATE" not in repr(outbound.requests[0])
    with outbound_double(), pytest.raises(InvalidInput):
        in_job(scenario.a, lambda: call(method="POST", url=ACKS, client_certificate="pem"))
