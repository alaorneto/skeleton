"""The container healthcheck (#148): its Host in setup and normal mode, and what counts as alive (#1543)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest

from deployment_agent import execution
from deployment_agent.control import write_json
from deployment_agent.launcher import Launcher, MaintenanceServer
from deployment_agent.storage import AgentError
from skeleton.api import healthcheck
from skeleton.api.healthcheck import health_host
from skeleton.instance.writer import write_setting


def test_health_host_follows_the_mode_and_the_instance_configuration(tmp_path, monkeypatch, settings):
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "keys" / "master.key"))
    for name in ("DJANGO_SECRET_KEY", "DJANGO_ALLOWED_HOSTS", "DATABASE_URL", "DJANGO_HEALTH_HOST", "SKELETON_SETUP"):
        monkeypatch.delenv(name, raising=False)
    assert health_host(tmp_path) == "localhost"  # Setup mode.
    write_setting(settings.BASE_DIR, "secret_key", "abcdefghij" * 5, source="test")
    write_setting(settings.BASE_DIR, "allowed_hosts", ".app.example.test,other.example.test", source="test")
    write_setting(settings.BASE_DIR, "database_url", "postgres://u:p@db/x", source="test")
    assert health_host(tmp_path) == "app.example.test"
    write_setting(settings.BASE_DIR, "health_host", "health.example.test", source="test")
    assert health_host(tmp_path) == "health.example.test"
    monkeypatch.setenv("DJANGO_HEALTH_HOST", "env.example.test")
    assert health_host(tmp_path) == "env.example.test"


def test_health_host_skips_wildcards_and_respects_cluster_mode(tmp_path, monkeypatch, settings):
    """#913: wildcard ALLOWED_HOSTS falls back to localhost and cluster mode ignores SQLite."""
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "keys" / "master.key"))
    for name in (
        "DJANGO_SECRET_KEY",
        "DJANGO_ALLOWED_HOSTS",
        "DATABASE_URL",
        "DJANGO_HEALTH_HOST",
        "SKELETON_SETUP",
        "SKELETON_INSTANCE_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    write_setting(settings.BASE_DIR, "secret_key", "abcdefghij" * 5, source="test")
    write_setting(settings.BASE_DIR, "allowed_hosts", "*", source="test")
    write_setting(settings.BASE_DIR, "database_url", "postgres://u:p@db/x", source="test")
    assert health_host(tmp_path) == "localhost"

    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "*, .second.example.test")
    assert health_host(tmp_path) == "second.example.test"

    write_setting(settings.BASE_DIR, "health_host", "stored.example.test", source="test")
    assert health_host(tmp_path) == "stored.example.test"
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "cluster")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "cluster.example.test")
    assert health_host(tmp_path) == "cluster.example.test"


@pytest.fixture
def probe(monkeypatch):
    """Run the healthcheck against a local port."""
    monkeypatch.setattr(healthcheck, "health_host", lambda base_dir: "localhost")

    def run(port):
        monkeypatch.setenv("SKELETON_HEALTHCHECK_PORT", str(port))
        return healthcheck.main()

    return run


@pytest.fixture
def maintenance(tmp_path):
    server = MaintenanceServer("127.0.0.1:0", tmp_path / "status.json")
    server.start()
    yield server.server.server_address[1]
    server.stop()


def answering(code):
    """A web process that answers every request with ``code``, as the application would."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):  # noqa: N802
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_a_container_in_maintenance_stays_healthy(probe, maintenance):
    """#1543: unhealthy, the proxy of a panel drops the container and the rescue console with it."""
    assert probe(maintenance) == 0


def test_a_service_that_still_waits_for_its_first_release_is_not_healthy(probe, tmp_path):
    """#1543: whoever waits for a healthy container after the first ``up`` waits for the application."""
    options = SimpleNamespace(
        service="web",
        control=str(tmp_path / "control/services"),
        state=str(tmp_path / "state"),
        active=str(tmp_path / "releases/current"),
        releases_root=str(tmp_path / "releases"),
        grace=1,
        command=["never"],
        wait_for_agent=True,
        maintenance_bind="127.0.0.1:0",
    )
    launcher = Launcher(options)
    try:
        launcher.step()
        port = launcher.maintenance.server.server_address[1]
        assert launcher.status == "waiting" and probe(port) == 1
        request = {"id": uuid4().hex, "action": "stop"}
        write_json(launcher.requests, request)
        launcher.step()
        assert launcher.status == "stopped" and probe(port) == 0  # The maintenance of an operation.
    finally:
        launcher.maintenance.stop()


@pytest.mark.parametrize(("code", "expected"), [(200, 0), (503, 1), (500, 1), (404, 1)])
def test_only_the_maintenance_page_excuses_an_error(probe, code, expected):
    server = answering(code)
    try:
        assert probe(server.server_address[1]) == expected
    finally:
        server.shutdown()
        server.server_close()


def test_the_agent_never_takes_the_maintenance_page_for_the_application(maintenance, monkeypatch):
    """#1543: healthy for Docker, and still 503 to whoever asks for the application."""
    url = f"http://127.0.0.1:{maintenance}"
    monkeypatch.setattr(execution.time, "sleep", lambda seconds: None)
    service = SimpleNamespace(
        config={"health_urls": [f"{url}/health/live/", f"{url}/health/ready/"], "health_timeout": 0.5}
    )
    inventory = json.loads('{"generation": 1, "core": {"version": "1", "digest": null, "origin": "installed"}}')
    with pytest.raises(AgentError, match="health_unavailable"):
        execution.health(service, inventory)
