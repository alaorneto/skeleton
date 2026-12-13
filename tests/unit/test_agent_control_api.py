"""Control channel of the deployment agent: bearer token, body limits and closed fields (#247).

The real ControlHandler serves each request over a socket pair, so the request line, headers
and body go through http.server exactly as on the Unix socket.
"""

import os
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent.server import ControlHandler  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import (  # noqa: E402
    TOKEN,
    exchange,
    exchange_json,
    http_request,
    json_request,
    write_private,
)

pytestmark = pytest.mark.posix
OPERATION = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def agent(tmp_path):
    """A server object with a service double that records every call reaching it."""
    calls = []

    def recorded(name, result=None):
        def method(*args, **kwargs):
            calls.append(name)
            return result if result is not None else {"called": name}

        return method

    service = SimpleNamespace(
        config={"token_file": write_private(tmp_path / "control-token", TOKEN), "max_upload_bytes": 1024},
        inventory=recorded("inventory", {"generation": 0}),
        preview=recorded("preview"),
        submit=recorded("submit", {"id": OPERATION}),
        check_updates=recorded("check_updates"),
        fetch_release=recorded("fetch_release"),
        upload=recorded("upload"),
        operation=recorded("operation", {"id": OPERATION}),
        plan_status=recorded("plan_status"),
    )
    tickets = SimpleNamespace(issue=lambda operation_id: None)
    return SimpleNamespace(server=SimpleNamespace(service=service, tickets=tickets), calls=calls, tmp_path=tmp_path)


def send(agent, request):
    return exchange_json(ControlHandler, agent.server, request)


def test_valid_token_reaches_the_service(agent):
    assert send(agent, http_request("GET", "/inventory")) == (200, {"generation": 0})
    assert agent.calls == ["inventory"]


def test_request_without_authorization_is_401(agent):
    assert send(agent, http_request("GET", "/inventory", token=None)) == (401, {"error": "unauthorized"})
    assert agent.calls == []


def test_wrong_bearer_token_is_401(agent):
    for token in ("wrong", TOKEN[:-1], TOKEN + "x", TOKEN.upper()):
        assert send(agent, http_request("GET", "/inventory", token=token)) == (401, {"error": "unauthorized"})
    request = http_request("GET", "/inventory", token=None, headers={"Authorization": f"Basic {TOKEN}"})
    assert send(agent, request) == (401, {"error": "unauthorized"})
    assert agent.calls == []


def test_short_token_file_refuses_every_request(agent):
    short = "s" * 10
    write_private(agent.tmp_path / "control-token", short)
    assert send(agent, http_request("GET", "/inventory", token=short)) == (401, {"error": "unauthorized"})
    assert send(agent, json_request("/preview", {"action": "install"}, token=short))[0] == 401
    assert agent.calls == []


def test_token_file_readable_by_others_refuses_every_request(agent):
    os.chmod(agent.server.service.config["token_file"], 0o644)
    for request in (http_request("GET", "/inventory"), json_request("/preview", {"action": "install"})):
        assert send(agent, request) == (400, {"error": "insecure_private_file"})
    assert agent.calls == []


def test_body_is_not_read_before_authentication(agent):
    request = http_request(
        "POST", "/preview", token="wrong", headers={"Content-Length": "999999999", "Content-Type": "application/json"}
    )
    assert send(agent, request) == (401, {"error": "unauthorized"})


def test_json_body_over_one_megabyte_is_413(agent):
    request = http_request(
        "POST", "/preview", headers={"Content-Length": str(1024 * 1024 + 1), "Content-Type": "application/json"}
    )
    assert send(agent, request) == (413, {"error": "request_too_large"})
    assert agent.calls == []


def test_upload_over_configured_limit_is_413(agent):
    request = http_request(
        "POST", "/uploads", headers={"Content-Length": "1025", "Content-Type": "application/octet-stream"}
    )
    assert send(agent, request) == (413, {"error": "request_too_large"})


def test_missing_content_length_is_411(agent):
    request = http_request("POST", "/preview", body=b"{}", headers={"Content-Type": "application/json"}, length=False)
    assert send(agent, request) == (411, {"error": "content_length_required"})
    assert agent.calls == []


def test_transfer_encoding_is_refused(agent):
    request = http_request(
        "POST",
        "/preview",
        body=b"2\r\n{}\r\n0\r\n\r\n",
        headers={"Transfer-Encoding": "chunked", "Content-Type": "application/json"},
        length=False,
    )
    assert send(agent, request) == (400, {"error": "unsupported_transfer_encoding"})
    assert agent.calls == []


@pytest.mark.parametrize(
    "path, content_type, body",
    [
        ("/preview", "text/plain", b'{"action": "install"}'),
        ("/preview", "application/octet-stream", b'{"action": "install"}'),
        ("/uploads", "application/json", b"PK"),
    ],
)
def test_wrong_content_type_is_415(agent, path, content_type, body):
    request = http_request("POST", path, body=body, headers={"Content-Type": content_type})
    assert send(agent, request) == (415, {"error": "invalid_content_type"})
    assert agent.calls == []


@pytest.mark.parametrize("body", [b"[]", b'"text"', b"1", b"null", b"not json"])
def test_non_object_json_is_refused(agent, body):
    request = http_request("POST", "/preview", body=body, headers={"Content-Type": "application/json"})
    assert send(agent, request) == (400, {"error": "invalid_json"})
    assert agent.calls == []


@pytest.mark.parametrize(
    "path, body, code",
    [
        ("/preview", {"action": "install", "artifacts": [], "app_ids": [], "force": True}, "unknown_fields"),
        (
            "/submit",
            {
                "plan_id": OPERATION,
                "plan_digest": "a" * 64,
                "generation": 0,
                "operation_id": OPERATION,
                "actor_id": OPERATION,
                "request_id": OPERATION,
                "state": "succeeded",
            },
            "invalid_submit_fields",
        ),
        ("/status-ticket", {"operation_id": OPERATION, "expires": 9999999999}, "invalid_status_ticket_fields"),
        ("/catalog/check", {"source_id": "main"}, "unknown_fields"),
        ("/catalog/check", {"background": False}, "unknown_fields"),
        (
            "/catalog/fetch",
            {"component_id": "notes", "version": "1.0.0", "source_id": "main", "url": "https://x"},
            "invalid_catalogue_selection",
        ),
        (
            "/catalog/fetch",
            {"component_id": "notes", "version": "1.0.0", "source_id": "main", "accept_digest": "a" * 64},
            "invalid_catalogue_selection",
        ),
    ],
)
def test_unknown_fields_are_refused(agent, path, body, code):
    assert send(agent, json_request(path, body)) == (400, {"error": code})
    assert agent.calls == []


def test_query_string_on_control_path_is_refused(agent):
    assert send(agent, http_request("GET", "/inventory?debug=1")) == (400, {"error": "invalid_control_path"})
    assert send(agent, http_request("GET", "/inventory#x")) == (400, {"error": "invalid_control_path"})
    assert agent.calls == []


def test_unknown_path_is_404(agent):
    assert send(agent, http_request("GET", "/journals")) == (404, {"error": "not_found"})
    assert send(agent, json_request("/recovery", {})) == (404, {"error": "not_found"})
    assert exchange(ControlHandler, agent.server, http_request("DELETE", "/inventory"))[0] == 501  # No do_DELETE.
    assert agent.calls == []


def test_malformed_operation_identifier_is_refused(agent):
    assert send(agent, http_request("GET", "/operations/../active")) == (400, {"error": "invalid_uuid"})
    assert send(agent, http_request("GET", "/plans/not-a-uuid")) == (400, {"error": "invalid_uuid"})
    assert agent.calls == []


def test_error_response_carries_only_code_and_details(agent):
    details = [{"code": "missing_dependency", "component": "a", "dependency": "b"}]

    def refused(*args, **kwargs):
        raise AgentError("dependency_unsatisfied", 409, details)

    agent.server.service.preview = refused
    body = {"action": "install", "artifacts": [], "app_ids": []}
    assert send(agent, json_request("/preview", body)) == (409, {"error": "dependency_unsatisfied", "details": details})

    def plain(*args, **kwargs):
        raise AgentError("deployment_busy", 409)

    agent.server.service.preview = plain
    assert send(agent, json_request("/preview", body)) == (409, {"error": "deployment_busy"})


def test_update_status_route_is_an_authenticated_get(agent):
    agent.server.service.update_status = lambda: agent.calls.append("update_status") or {"paths": []}
    assert send(agent, http_request("GET", "/updates/status")) == (200, {"paths": []})
    assert agent.calls == ["update_status"]
    assert send(agent, http_request("GET", "/updates/status", token=None)) == (401, {"error": "unauthorized"})
    assert send(agent, http_request("GET", "/updates/status?refresh=1")) == (400, {"error": "invalid_control_path"})
    assert agent.calls == ["update_status"]


def test_advice_route_is_an_authenticated_get(agent, monkeypatch):
    from deployment_agent import advice

    monkeypatch.setattr(advice, "advice", lambda service: {"format": 1, "state": "idle"})
    assert send(agent, http_request("GET", "/updates/advice")) == (200, {"format": 1, "state": "idle"})
    assert send(agent, http_request("GET", "/updates/advice", token=None)) == (401, {"error": "unauthorized"})


def test_agent_update_route_validates_its_body(agent):
    received = []

    def update_agent(release, *, actor_id=None):
        received.append((release, actor_id))
        return {"state": "restarting", "version": "0.7.0"}

    agent.server.service.update_agent = update_agent
    body = {"release": "a" * 64, "actor_id": OPERATION}
    assert send(agent, json_request("/agent/update", body)) == (200, {"state": "restarting", "version": "0.7.0"})
    assert received == [("a" * 64, OPERATION)]
    assert send(agent, json_request("/agent/update", body, token=None))[0] == 401
    for invalid, code in (
        ({}, "invalid_agent_update_fields"),
        ({"release": "a" * 64, "path": "/tmp"}, "invalid_agent_update_fields"),
        ({"release": "../x"}, "invalid_digest"),
        ({"release": "a" * 64, "actor_id": "nobody"}, "invalid_uuid"),
    ):
        assert send(agent, json_request("/agent/update", invalid)) == (400, {"error": code})
    assert len(received) == 1


def test_sources_routes(agent):
    calls = []
    agent.server.service.sources = lambda: {"sources": []}
    agent.server.service.set_source = lambda payload, actor_id=None: calls.append(("set", payload, actor_id)) or {}
    agent.server.service.remove_source = lambda source_id, actor_id=None: (
        calls.append(("remove", source_id, actor_id)) or {}
    )
    assert send(agent, http_request("GET", "/sources")) == (200, {"sources": []})
    assert send(agent, http_request("GET", "/sources", token=None))[0] == 401
    body = {"id": "fork", "github": "acme/skeleton", "publisher": "acme", "actor_id": OPERATION}
    assert send(agent, json_request("/sources/set", body))[0] == 200
    assert send(agent, json_request("/sources/remove", {"id": "fork", "actor_id": OPERATION}))[0] == 200
    assert calls == [
        ("set", {"id": "fork", "github": "acme/skeleton", "publisher": "acme"}, OPERATION),
        ("remove", "fork", OPERATION),
    ]
    assert send(agent, json_request("/sources/set", {**body, "url": "https://evil.example"})) == (
        400,
        {"error": "unknown_fields"},
    )
    assert send(agent, json_request("/sources/remove", {"actor_id": OPERATION})) == (400, {"error": "unknown_fields"})
    assert send(agent, json_request("/sources/set", body, token=None))[0] == 401
    assert len(calls) == 2


def test_publishers_routes(agent):
    """#1042: list, register and withdraw app publishers; closed fields, bearer token."""
    calls = []
    agent.server.service.publishers = lambda: {"publishers": []}
    agent.server.service.add_publisher = lambda payload, actor_id=None: calls.append(("add", payload, actor_id)) or {}
    agent.server.service.remove_publisher = lambda publisher_id, actor_id=None: (
        calls.append(("remove", publisher_id, actor_id)) or {}
    )
    assert send(agent, http_request("GET", "/publishers")) == (200, {"publishers": []})
    assert send(agent, http_request("GET", "/publishers", token=None))[0] == 401
    body = {"id": "acme", "public_key": "PEM", "fingerprint": "f" * 64, "actor_id": OPERATION}
    assert send(agent, json_request("/publishers/add", body))[0] == 200
    assert send(agent, json_request("/publishers/remove", {"id": "acme", "actor_id": OPERATION}))[0] == 200
    assert calls == [
        ("add", {"id": "acme", "public_key": "PEM", "fingerprint": "f" * 64}, OPERATION),
        ("remove", "acme", OPERATION),
    ]
    assert send(agent, json_request("/publishers/add", {**body, "kind": "core"})) == (400, {"error": "unknown_fields"})
    assert send(agent, json_request("/publishers/remove", {"actor_id": OPERATION})) == (
        400,
        {"error": "unknown_fields"},
    )
    assert send(agent, json_request("/publishers/add", body, token=None))[0] == 401
    assert len(calls) == 2


def test_source_token_is_write_only_and_probe_route(agent):
    """#1043: ``token`` reaches the service once; ``/sources/probe`` takes only the id."""
    calls = []
    agent.server.service.set_source = lambda payload, actor_id=None, **options: (
        calls.append(("set", payload, options)) or {"sources": []}
    )
    agent.server.service.probe_source = lambda source_id: calls.append(("probe", source_id)) or {"state": "available"}
    body = {"id": "a", "github": "acme/apps", "publisher": "acme", "private": True, "actor_id": OPERATION}
    token = "github_pat_secret-0123456789"
    status, answer = send(agent, json_request("/sources/set", {**body, "token": token}))
    assert status == 200 and token not in str(answer)
    assert send(agent, json_request("/sources/set", {**body, "remove_token": True}))[0] == 200
    assert send(agent, json_request("/sources/set", {**body, "token": "with space"})) == (
        400,
        {"error": "invalid_github_token"},
    )
    assert send(agent, json_request("/sources/probe", {"id": "a"})) == (200, {"state": "available"})
    assert send(agent, json_request("/sources/probe", {"id": "a", "token": token})) == (
        400,
        {"error": "unknown_fields"},
    )
    payload = {key: value for key, value in body.items() if key != "actor_id"}
    assert calls == [
        ("set", payload, {"token": token}),
        ("set", payload, {"remove_token": True}),
        ("probe", "a"),
    ]


def test_a_follower_never_forwards_a_token_in_clear_text(agent):
    """#1043: the bus row carries the token sealed to the primary's key, or nothing at all."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    forwarded = []
    public = (
        X25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )
    published = [base64.b64encode(public).decode()]
    agent.server.service.coordinator = SimpleNamespace(transport_key=lambda: published[0])
    agent.server.service.bus = SimpleNamespace(
        should_forward=lambda method, path: True,
        forward=lambda method, path, body: forwarded.append((path, body)) or {"sources": []},
    )
    token = "github_pat_secret-0123456789"
    body = {"id": "a", "github": "acme/apps", "publisher": "acme", "private": True, "token": token}
    assert send(agent, json_request("/sources/set", body))[0] == 200
    ((path, sent),) = forwarded
    assert path == "/sources/set" and token not in str(sent) and set(sent["token"]) == {"sealed"}
    published[0] = None
    assert send(agent, json_request("/sources/set", body)) == (503, {"error": "token_transport_unavailable"})
    assert len(forwarded) == 1
