"""Deadlines of the deployment agent client (#250): short for status reads and submissions."""

import pytest

from skeleton.system import deployment_client
from skeleton.system.deployment_client import AgentClient


@pytest.fixture
def opened(monkeypatch, tmp_path):
    """A fake connection that records the deadline of each call and answers {}."""
    deadlines = []

    class Response:
        status = 200

        def read(self, size):
            return b"{}"

    class Connection:
        def __init__(self, path, timeout):
            deadlines.append(timeout)

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(deployment_client, "UnixConnection", Connection)
    token = tmp_path / "agent.token"
    token.write_text("t" * 40)
    socket = tmp_path / "agent.sock"
    return deadlines, str(socket), str(token)


OPERATION = "00000000-0000-4000-8000-000000000000"


def test_status_calls_use_short_timeout(opened):
    deadlines, socket, token = opened
    client = AgentClient(socket, token)
    client.inventory()
    client.operation(OPERATION)
    client.status_ticket(OPERATION)
    client.submit(OPERATION, "a" * 64, 1, OPERATION, OPERATION, OPERATION)
    assert deadlines == [10, 10, 10, 30]


def test_no_web_call_waits_more_than_30_seconds(opened):
    """#921: the long calls are cut at WEB_TIMEOUT; the agent keeps the work going."""
    deadlines, socket, token = opened
    client = AgentClient(socket, token)
    client.upload(b"artifact")
    client.preview("install")
    client.check_updates()
    client.fetch_release("component", "1.0.0", "source")
    client.cluster_restart()
    client.cluster_restart(revision=None)
    assert deadlines == [30, 30, 30, 30, 30, 30]
    with pytest.raises(TypeError):
        client.cluster_restart(force=True)
    assert client.timeout == deployment_client.WEB_TIMEOUT == 30


def test_a_timed_out_call_is_agent_busy(opened, monkeypatch):
    _, socket, token = opened

    class Slow:
        def __init__(self, path, timeout):
            pass

        def request(self, *args, **kwargs):
            raise TimeoutError("timed out")

        def close(self):
            pass

    monkeypatch.setattr(deployment_client, "UnixConnection", Slow)
    with pytest.raises(deployment_client.AgentError) as busy:
        AgentClient(socket, token).fetch_release("component", "1.0.0", "source")
    assert busy.value.code == "agent_busy"


def test_instance_timeout_caps_status_timeout(opened):
    deadlines, socket, token = opened
    client = AgentClient(socket, token, timeout=5)
    client.inventory()
    client.submit(OPERATION, "a" * 64, 1, OPERATION, OPERATION, OPERATION)
    client.preview("install")
    assert deadlines == [5, 5, 5]


def test_update_status_is_a_short_get(opened, monkeypatch):
    _, socket, token = opened
    client = AgentClient(socket, token)
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {}

    monkeypatch.setattr(client, "_request", request)
    client.update_status()
    client.advice()
    assert calls == [
        ("GET", "/updates/status", {"timeout": deployment_client.STATUS_TIMEOUT}),
        ("GET", "/updates/advice", {"timeout": deployment_client.STATUS_TIMEOUT}),
    ]


def test_update_agent_waits_like_a_submission(opened, monkeypatch):
    _, socket, token = opened
    client = AgentClient(socket, token)
    calls = []

    def request(method, path, body=None, **kwargs):
        calls.append((method, path, body, kwargs))
        return {}

    monkeypatch.setattr(client, "_request", request)
    client.update_agent("a" * 64, actor_id=OPERATION)
    assert calls == [
        (
            "POST",
            "/agent/update",
            {"release": "a" * 64, "actor_id": OPERATION},
            {"timeout": deployment_client.SUBMIT_TIMEOUT},
        )
    ]


def test_source_calls_are_short(opened, monkeypatch):
    _, socket, token = opened
    client = AgentClient(socket, token)
    calls = []

    def request(method, path, body=None, **kwargs):
        calls.append((method, path, body, kwargs))
        return {}

    monkeypatch.setattr(client, "_request", request)
    client.sources()
    client.set_source(
        id="fork", github="acme/skeleton", publisher="acme", channels=("stable",), private=0, actor_id=OPERATION
    )
    client.remove_source("fork", actor_id=OPERATION)
    short = {"timeout": deployment_client.STATUS_TIMEOUT}
    assert calls == [
        ("GET", "/sources", None, short),
        (
            "POST",
            "/sources/set",
            {
                "id": "fork",
                "github": "acme/skeleton",
                "publisher": "acme",
                "channels": ["stable"],
                "private": False,
                "actor_id": OPERATION,
            },
            short,
        ),
        ("POST", "/sources/remove", {"id": "fork", "actor_id": OPERATION}, short),
    ]


def test_publisher_calls_are_short_and_carry_only_the_public_key(opened, monkeypatch):
    """#1042: list, register (id, public key, confirmed fingerprint) and withdraw."""
    _, socket, token = opened
    client = AgentClient(socket, token)
    calls = []

    def request(method, path, body=None, **kwargs):
        calls.append((method, path, body, kwargs))
        return {}

    monkeypatch.setattr(client, "_request", request)
    client.publishers()
    client.add_publisher(id="acme", public_key="PEM", fingerprint="f" * 64, actor_id=OPERATION)
    client.remove_publisher("acme", actor_id=OPERATION)
    short = {"timeout": deployment_client.STATUS_TIMEOUT}
    assert calls == [
        ("GET", "/publishers", None, short),
        (
            "POST",
            "/publishers/add",
            {"id": "acme", "public_key": "PEM", "fingerprint": "f" * 64, "actor_id": OPERATION},
            short,
        ),
        ("POST", "/publishers/remove", {"id": "acme", "actor_id": OPERATION}, short),
    ]


def test_a_source_token_goes_only_when_given_and_the_probe_waits_longer(opened, monkeypatch):
    """#1043: the write-only token and its removal; reading a source may take a GitHub round trip."""
    _, socket, token = opened
    client = AgentClient(socket, token)
    calls = []

    def request(method, path, body=None, **kwargs):
        calls.append((method, path, body, kwargs))
        return {}

    monkeypatch.setattr(client, "_request", request)
    common = {"id": "a", "github": "acme/apps", "publisher": "acme", "channels": ["stable"], "private": True}
    client.set_source(**common, actor_id=OPERATION, token="github_pat_x")
    client.set_source(**common, actor_id=OPERATION, remove_token=True)
    client.set_source(**common, actor_id=OPERATION)
    client.probe_source("a")
    bodies = [call[2] for call in calls]
    assert bodies[0]["token"] == "github_pat_x" and "remove_token" not in bodies[0]
    assert bodies[1]["remove_token"] is True and "token" not in bodies[1]
    assert "token" not in bodies[2] and "remove_token" not in bodies[2]
    assert calls[3] == ("POST", "/sources/probe", {"id": "a"}, {"timeout": deployment_client.WEB_TIMEOUT})
