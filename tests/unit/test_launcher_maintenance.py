"""The maintenance page of the web container while its service is stopped (#1006).

The launcher keeps running in the container while it waits or while the agent keeps the service
stopped: it answers the port of the child with the maintenance page and ``/deployment-status/``,
from the public status the agent writes in the control directory, until the child takes the port back.
The one thing it hands on is the rescue console (#1229): ``/deployment-rescue/`` goes to the agent's
socket through ``deployment_agent.rescue_proxy`` and nothing else does.
"""

import http.client
import json
import re
import socket
import sys
import urllib.error
import urllib.request
from argparse import Namespace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest

from deployment_agent import rescue_proxy
from deployment_agent.control import write_json
from deployment_agent.launcher import Launcher, MaintenanceServer, maintenance_page, public_phase

RESCUE = rescue_proxy.PREFIX
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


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


def test_the_page_leads_the_administrator_to_the_console_never_to_the_server():
    """#1229: a failed update is handled in the browser; the page no longer sends anyone to the server."""
    for status in (None, {"state": "failed", "stage": "auto_rollback_failed"}, {"state": "interrupted"}):
        page = maintenance_page(status).decode()
        assert f'href="{RESCUE}"' in page and "Sou administrador" in page and "servidor" not in page


def raw(base, method, path, *, body=None, headers=None):
    """One request, redirects not followed: status, headers and body."""
    host, _, port = base.removeprefix("http://").partition(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read().decode()
    finally:
        connection.close()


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


def test_the_listener_executes_nothing(served, monkeypatch):
    """Negative: outside the console's prefix nothing is read or run; without an agent, nothing at all."""
    base, _ = served
    monkeypatch.delenv("SKELETON_AGENT_SOCKET", raising=False)
    monkeypatch.delenv("SKELETON_AGENT_TOKEN_FILE", raising=False)
    for method in ("PUT", "DELETE"):
        code, _, _ = fetch(f"{base}/submit", method=method)
        assert code == 501
    code, _, body = raw(base, "POST", "/submit", body="action=abort", headers=FORM)
    assert code == 503 and "Em manuten" in body  # The page; the body was never read.
    assert fetch(f"{base}/", method="HEAD")[0] == 503
    for method, body in (("GET", None), ("POST", "action=abort")):
        code, headers, page = raw(base, method, RESCUE, body=body, headers=FORM if body else None)
        assert code == 503 and "não está disponível" in page and headers["Cache-Control"] == "no-store"
    assert raw(base, "HEAD", RESCUE)[2] == ""


class Agent:
    """What ``rescue_proxy.exchange`` would bring from the socket: records the request, answers ``answer``."""

    def __init__(self, answer=None):
        self.requests = []
        self.answer = answer or (200, {"status": 200, "headers": {}, "html": "<p>console</p>"})

    def __call__(self, body, *, socket_path, token_file):
        self.requests.append(body)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def agent(monkeypatch):
    found = Agent()
    monkeypatch.setattr(rescue_proxy, "exchange", found)
    monkeypatch.setenv("SKELETON_AGENT_SOCKET", "/control/agent.sock")
    monkeypatch.setenv("SKELETON_AGENT_TOKEN_FILE", "/control/agent.token")
    return found


def test_the_relay_bounds_what_goes_to_the_agent(served, agent, subtests):
    base, _ = served
    with subtests.test(case="a read"):
        code, headers, page = raw(base, "GET", RESCUE + "?r=started_abort", headers={"Cookie": "sessionid=secret"})
        assert (code, page) == (200, "<p>console</p>") and headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "no-referrer" and headers["X-Content-Type-Options"] == "nosniff"
        assert agent.requests == [
            {"method": "GET", "path": RESCUE + "?r=started_abort", "form": {}, "cookie": "", "secure": False}
        ]
    with subtests.test(case="a form, the console's cookie and https from the proxy"):
        headers = {**FORM, "Cookie": "sessionid=secret; skeleton_rescue=abc.def; other=1", "X-Forwarded-Proto": "https"}
        assert raw(base, "POST", RESCUE + "run", body="csrf=t&action=abort&acknowledge=", headers=headers)[0] == 200
        assert agent.requests[-1] == {
            "method": "POST",
            "path": RESCUE + "run",
            "form": {"csrf": "t", "action": "abort", "acknowledge": ""},
            "cookie": "abc.def",
            "secure": True,
        }
        assert "secret" not in json.dumps(agent.requests)  # No other cookie leaves the web container.
    seen = len(agent.requests)
    refused = {
        "over 64 KiB": ("POST", "a=" + "x" * rescue_proxy.MAX_FORM_BYTES, FORM, 413),
        "json": ("POST", "{}", {"Content-Type": "application/json"}, 415),
        "multipart": ("POST", "x", {"Content-Type": "multipart/form-data; boundary=x"}, 415),
        "no content type": ("POST", "a=1", {}, 415),
        "a repeated field": ("POST", "action=abort&action=restore", FORM, 400),
        "not utf-8": ("POST", b"a=%ff\xff", FORM, 400),
        "too many fields": ("POST", "&".join(f"f{index}=1" for index in range(17)), FORM, 400),
        "another method": ("PUT", "a=1", FORM, 501),
    }
    for case, (method, body, headers, status) in refused.items():
        with subtests.test(case=case):
            code, _, page = raw(base, method, RESCUE + "run", body=body, headers=headers)
            assert code == status and "<p>console</p>" not in page
    assert len(agent.requests) == seen  # None of them reached the agent.
    with subtests.test(case="without the last slash"):
        code, headers, _ = raw(base, "GET", RESCUE.rstrip("/"))
        assert (code, headers["Location"]) == (302, RESCUE) and len(agent.requests) == seen


def test_the_relay_passes_only_the_agents_closed_answer(served, agent, subtests):
    base, _ = served
    with subtests.test(case="a redirect with the session"):
        cookie = "skeleton_rescue=abc; Path=/deployment-rescue/; HttpOnly; SameSite=Strict"
        policy = "default-src 'none'"
        agent.answer = (
            200,
            {
                "status": 303,
                "headers": {"Location": RESCUE, "Set-Cookie": cookie, "Content-Security-Policy": policy},
                "html": "",
            },
        )
        code, headers, _ = raw(base, "POST", RESCUE + "login", body="code=x", headers=FORM)
        assert (code, headers["Location"], headers["Set-Cookie"]) == (303, RESCUE, cookie)
        assert headers["Content-Security-Policy"] == policy and headers["Cache-Control"] == "no-store"
    good = {"status": 200, "headers": {}, "html": "<p>x</p>"}
    broken = {
        "another header": {**good, "headers": {"X-Accel-Redirect": "/files/"}},
        "a header that breaks the line": {**good, "headers": {"Location": "/a\r\nSet-Cookie: x=1"}},
        "a header that is not text": {**good, "headers": {"Location": 1}},
        "another status": {**good, "status": 500},
        "a status that is not a number": {**good, "status": "200"},
        "a page that is not text": {**good, "html": None},
        "an extra field": {**good, "run": "id"},
        "not an object": ["status"],
    }
    for case, value in broken.items():
        with subtests.test(case=case):
            agent.answer = (200, value)
            code, headers, page = raw(base, "GET", RESCUE)
            assert code == 503 and "não está disponível" in page and "X-Accel-Redirect" not in headers
    errors = {
        "an agent without the console": ((404, {"error": "not_found"}), 404, "ainda não oferece"),
        "a request the agent could not read": ((400, {"error": "invalid_rescue_request"}), 400, "não pôde ser lido"),
        "a refused token": ((401, {"error": "unauthorized"}), 503, "não está disponível"),
        "an internal error": ((500, {"error": "agent_internal_error"}), 503, "não está disponível"),
        "no socket": (FileNotFoundError("agent.sock"), 503, "não está disponível"),
        "an answer that is not json": (ValueError("json"), 503, "não está disponível"),
    }
    for case, (answer, status, text) in errors.items():
        with subtests.test(case=case):
            agent.answer = answer
            code, _, page = raw(base, "GET", RESCUE)
            assert code == status and text in page and "agent.sock" not in page and "unauthorized" not in page


@pytest.mark.posix
def test_only_a_browser_on_the_server_is_local_never_one_behind_a_proxy(monkeypatch):
    """The entry screen of a new node takes plain HTTP from an SSH tunnel only (#1530, #1531)."""
    seen = []

    def exchange(body, **_):
        seen.append(body["local"])
        return 200, {"status": 200, "headers": {}, "html": "<p>x</p>"}

    monkeypatch.setattr(rescue_proxy, "exchange", exchange)
    proxied = [{"X-Forwarded-For": "203.0.113.9"}, {"X-Forwarded-Proto": "http"}, {"X-Real-IP": "203.0.113.9"}]
    proxied += [{"Via": "1.1 proxy"}, {"Forwarded": "for=203.0.113.9"}, {"X-Forwarded-Host": "node.example.test"}]
    for extra in ({}, *proxied, {"Host": "node.example.test"}):
        headers = {"Host": "127.0.0.1:8000", **extra}
        rescue_proxy.handle("GET", "/node-entry/", headers, lambda size: b"", socket_path="s", token_file="t")
    assert seen == [True] + [False] * 7


def test_the_console_reaches_the_agent_through_the_launcher(served, tmp_path, monkeypatch):
    """The whole way with the web stopped: browser, launcher, the agent's socket, the console, ``recover``."""
    pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")
    from deployment_agent.routes import Routes
    from deployment_agent.server import ControlHandler, UnixHTTPServer
    from tests.unit.agent_helpers import bare_service, journal_operation

    base, _ = served
    service = bare_service(tmp_path)
    service.health = lambda inventory: None
    events = [{"stage": stage, "at": "2026-11-30T00:00:00+00:00"} for stage in ("approved", "maintenance_entering")]
    operation = journal_operation(service, tmp_path, state="failed", stage="failed", events=events)
    marker = Path(service.config["maintenance_marker"])
    marker.write_text(json.dumps({"operation": operation["id"], "stage": "maintenance_entering"}))
    socket_path = str(tmp_path / "a.sock")
    monkeypatch.setenv("SKELETON_AGENT_SOCKET", socket_path)
    monkeypatch.setenv("SKELETON_AGENT_TOKEN_FILE", service.config["token_file"])
    with UnixHTTPServer(socket_path, ControlHandler) as server:
        server.service, server.tickets = service, SimpleNamespace(issue=lambda operation_id: None)
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            code, headers, page = raw(base, "GET", RESCUE)
            assert code == 200 and 'name="code"' in page and "migration_failed" not in page
            assert "default-src 'none'" in headers["Content-Security-Policy"]
            made = Routes(service, None).call("POST", "/rescue/codes/add", {})
            wrong = raw(base, "POST", RESCUE + "login", body="code=AAAAA-AAAAA", headers=FORM)
            assert wrong[0] == 403 and wrong[1]["Set-Cookie"] is None
            proxied = {**FORM, "X-Forwarded-Proto": "https"}
            code, headers, _ = raw(base, "POST", RESCUE + "login", body=f"code={made['code']}", headers=proxied)
            assert code == 303 and headers["Location"] == RESCUE and "; Secure" in headers["Set-Cookie"]
            session = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
            code, _, page = raw(base, "GET", RESCUE, headers=session)
            assert code == 200 and "migration_failed" in page and str(tmp_path) not in page
            csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
            form = f"csrf={csrf}&action=abort"
            assert raw(base, "POST", RESCUE + "confirm", body=form, headers={**FORM, **session})[0] == 200
            assert raw(base, "POST", RESCUE + "run", body=form, headers=FORM)[0] == 403  # No session: nothing runs.
            assert service.worker is None
            code, headers, _ = raw(base, "POST", RESCUE + "run", body=form, headers={**FORM, **session})
            assert (code, headers["Location"]) == (303, RESCUE + "?r=started_abort")
            service.worker.join(10)
            assert service.store.get("operations", operation["id"])["state"] == "cancelled" and not marker.exists()
            assert raw(base, "GET", "/organizations/acme/", headers=session)[0] == 503  # Every other path: the page.
            other = tmp_path / "other.token"
            other.write_text("another-token-of-at-least-32-characters")
            monkeypatch.setenv("SKELETON_AGENT_TOKEN_FILE", str(other))
            code, _, page = raw(base, "GET", RESCUE, headers=session)
            assert code == 503 and "migration_failed" not in page  # The agent refused the token: a notice.
        finally:
            server.shutdown()
            thread.join(timeout=5)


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
