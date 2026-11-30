"""The maintenance page of the web container while its service is stopped (#1006).

The launcher keeps running in the container while it waits or while the agent keeps the service
stopped: it answers the port of the child with the maintenance page and ``/deployment-status/``,
from the public status the agent writes in the control directory, until the child takes the port back.
"""

import json
import socket
import sys
import urllib.error
import urllib.request
from argparse import Namespace

import pytest

from deployment_agent.control import write_json
from deployment_agent.launcher import Launcher, MaintenanceServer, maintenance_page, public_phase


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fetch(url, method="GET"):
    request = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - a local test server
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


@pytest.mark.parametrize(
    ("status", "phase"),
    [
        (None, "idle"),
        ({"state": "running", "stage": "migration_started"}, "running"),
        ({"state": "running", "stage": "auto_rollback_started"}, "rollback"),
        ({"state": "cancelled", "stage": "aborted"}, "back"),
        ({"state": "restored", "stage": "restored"}, "back"),
        ({"state": "failed", "stage": "auto_rollback_failed"}, "attention"),
        ({"state": "succeeded", "stage": "ready"}, "done"),
    ],
)
def test_a_visitor_sees_the_phase_of_the_update(status, phase):
    assert public_phase(status) == phase


def test_the_page_escapes_the_stage_and_has_no_script():
    page = maintenance_page({"state": "running", "stage": "<script>x</script>"}).decode()
    assert "&lt;script&gt;" in page and "<script>" not in page
    assert "A atualização está em andamento." in page and 'href="/deployment-status/"' in page


@pytest.fixture
def served(tmp_path):
    status = tmp_path / "status.json"
    port = free_port()
    server = MaintenanceServer(f"127.0.0.1:{port}", status)
    server.start()
    try:
        yield f"http://127.0.0.1:{port}", status
    finally:
        server.stop()


def test_every_path_answers_the_maintenance_page_and_the_status_is_public_json(served):
    base, status = served
    write_json(status, {"stage": "migration_started", "state": "running", "rollback": None, "error": "x_secret"})
    code, headers, body = fetch(f"{base}/organizations/acme/")
    assert code == 503 and headers["Retry-After"] == "30" and b"Em manuten" in body
    code, headers, body = fetch(f"{base}/deployment-status/")
    value = json.loads(body)
    assert code == 200 and value["phase"] == "running" and value["stage"] == "migration_started"
    assert "error" not in value and b"x_secret" not in body  # Never an error code.


def test_the_listener_executes_nothing(served):
    """Negative: only GET and HEAD; no route runs or recovers an operation."""
    base, _ = served
    for method in ("POST", "PUT", "DELETE"):
        code, _, _ = fetch(f"{base}/submit", method=method)
        assert code == 501
    assert fetch(f"{base}/", method="HEAD")[0] == 503


def test_the_launcher_serves_the_page_while_waiting_and_gives_the_port_back_to_the_child(tmp_path):
    root = tmp_path / "releases"
    root.mkdir()
    port = free_port()
    options = Namespace(
        service="web",
        control=str(tmp_path / "control"),
        state=str(tmp_path / "state"),
        releases_root=str(root),
        active=str(root / "current"),
        grace=5.0,
        command=[sys.executable, "-c", "import time; time.sleep(30)"],
        wait_for_agent=False,
        maintenance_bind=f"127.0.0.1:{port}",
    )
    launcher = Launcher(options)
    try:
        launcher.step()  # No release yet: waiting, and the page answers the port.
        assert launcher.child is None and fetch(f"http://127.0.0.1:{port}/")[0] == 503
        release = root / "r1"
        (release / ".venv" / "bin").mkdir(parents=True)
        (release / ".venv" / "bin" / "python").touch()  # A complete release (#1003).
        (root / "current").symlink_to(release.name) if sys.platform != "win32" else pytest.skip("symlinks")
        launcher.step()
        assert launcher.child is not None and launcher.maintenance.server is None  # The child has the port.
    finally:
        launcher.stop()
        launcher.maintenance.stop()


def test_the_agent_publishes_the_status_without_the_error(tmp_path):
    pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")
    from tests.unit.agent_helpers import bare_service, journal_operation

    service = bare_service(tmp_path)
    service.config["service_control"] = {"control_root": str(tmp_path / "services")}
    operation = journal_operation(service, tmp_path, state="running", stage="backup_ready")
    service.stage(operation, "failed", state="failed", error="migration_failed")
    value = json.loads((tmp_path / "services" / "status.json").read_text())
    assert value["stage"] == "failed" and value["state"] == "failed" and "error" not in value
