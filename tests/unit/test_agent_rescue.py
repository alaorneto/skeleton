"""The rescue console of the agent (#1228) and the ways out of a stuck agent or active state (#1231).

The console is exercised as the web container relays it: one ``/rescue/exchange`` per browser
request, through ``Routes`` (the socket's token is checked for every route in
tests/unit/test_agent_server*.py).
"""

import json
import re
import stat
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import __main__ as cli  # noqa: E402
from deployment_agent import recovery, rescue, rescue_text, selfupdate  # noqa: E402
from deployment_agent.bus import Bus  # noqa: E402
from deployment_agent.routes import Routes  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation  # noqa: E402

pytestmark = pytest.mark.posix
STAGES = ["approved", "maintenance_entering", "drained", "backup_ready"]
PREFIX = rescue.PREFIX


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    result.health = lambda inventory: None
    result.wake_drift_check = lambda: None
    return result


def failed(service, tmp_path, **fields):
    events = [{"stage": stage, "at": "2026-11-30T00:00:00+00:00"} for stage in STAGES]
    values = {"state": "failed", "stage": "failed", "events": events, "error": "migration_failed", **fields}
    operation = journal_operation(service, tmp_path, **values)
    Path(service.config["maintenance_marker"]).write_text(
        json.dumps({"operation": operation["id"], "stage": "maintenance_entering"})
    )
    return operation


class Browser:
    """What the launcher and the middleware relay: path, form, the console's cookie, https or not."""

    def __init__(self, service, *, secure=True):
        self.service, self.secure, self.cookie, self.restarts = service, secure, "", 0

    def request(self, method, path=PREFIX, form=None):
        routes = Routes(self.service, None)
        body = {"method": method, "path": path, "form": form or {}, "cookie": self.cookie, "secure": self.secure}
        response = routes.call("POST", "/rescue/exchange", body)
        assert set(response) == {"status", "headers", "html"}
        assert set(response["headers"]) <= {"Location", "Set-Cookie", "Content-Security-Policy"}
        self.restarts += routes.restart_after_response
        cookie = response["headers"].get("Set-Cookie")
        if cookie:
            assert cookie.startswith(f"{rescue.COOKIE}=") and "HttpOnly" in cookie and "SameSite=Strict" in cookie
            assert f"Path={PREFIX}" in cookie and ("; Secure" in cookie) == self.secure
            self.cookie = cookie.split(";", 1)[0].split("=", 1)[1]
        return response

    def get(self, path=PREFIX):
        return self.request("GET", path)

    def post(self, route, **form):
        return self.request("POST", PREFIX + route, form)

    def login(self, code):
        return self.post("login", code=code)

    def csrf(self):
        return re.search(r'name="csrf" value="([^"]+)"', self.get()["html"]).group(1)

    def run(self, action, **form):
        """Confirm page, then the action; the redirect's result and the dashboard that follows."""
        csrf = self.csrf()
        confirm = self.post("confirm", csrf=csrf, action=action)
        if confirm["status"] != 200:
            return confirm
        response = self.post("run", csrf=csrf, action=action, **form)
        assert response["status"] == 303
        return response


def result_of(response):
    return urlsplit(response["headers"]["Location"]).query.removeprefix("r=")


def new_code(service):
    return Routes(service, None).call("POST", "/rescue/codes/add", {})["code"]


def recorded(service):
    return [json.loads(path.read_text()) for path in sorted((service.store.root / "rescue-events").glob("*.json"))]


# ---------------------------------------------------------------------------------------- codes


def test_a_code_is_shown_once_and_only_its_hash_is_kept(service):
    routes = Routes(service, None)
    made = routes.call("POST", "/rescue/codes/add", {"actor_id": "0f8fad5b-d9cb-469f-a165-70867728950e"})
    assert re.fullmatch(r"([A-Z2-7]{5}-){5}[A-Z2-7]{5}", made["code"])
    assert set(made) == {"id", "code", "created_at", "expires_at"}
    path = service.store.root / "rescue-codes.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    stored = path.read_text()
    assert made["code"] not in stored and made["code"].replace("-", "") not in stored
    listing = routes.call("GET", "/rescue/codes", None)
    assert [row["id"] for row in listing["codes"]] == [made["id"]] and "code" not in listing["codes"][0]
    assert (listing["limit"], listing["days"], listing["path"]) == (5, 7, PREFIX)
    (event,) = listing["events"]
    assert event["event"] == "code_added" and event["code_id"] == made["id"]
    assert made["code"] not in json.dumps(listing)


def test_codes_have_a_limit_can_be_revoked_and_expire(service, monkeypatch):
    routes = Routes(service, None)
    made = [routes.call("POST", "/rescue/codes/add", {}) for _ in range(rescue.MAX_CODES)]
    with pytest.raises(AgentError, match="rescue_code_limit"):
        routes.call("POST", "/rescue/codes/add", {})
    assert routes.call("POST", "/rescue/codes/revoke", {"id": made[0]["id"]}) == {"state": "revoked"}
    with pytest.raises(AgentError, match="not_found"):
        routes.call("POST", "/rescue/codes/revoke", {"id": made[0]["id"]})
    browser = Browser(service)
    assert browser.login(made[0]["code"])["status"] == 403  # Revoked.
    later = rescue.time.time() + rescue.CODE_DAYS * 86400 + 1
    monkeypatch.setattr(rescue.time, "time", lambda: later)
    assert routes.call("GET", "/rescue/codes", None)["codes"] == []
    assert browser.login(made[1]["code"])["status"] == 403  # Expired.


def test_route_bodies_are_closed(service, subtests):
    routes = Routes(service, None)
    cases = {
        "/rescue/codes/add": {"force": True},
        "/rescue/codes/revoke": {"id": 1},
        "/rescue/ticket": {"operation_id": "x", "extra": 1},
    }
    for path, body in cases.items():
        with subtests.test(path=path), pytest.raises(AgentError, match="unknown_fields"):
            routes.call("POST", path, body)
    with subtests.test(path="/rescue/ticket"), pytest.raises(AgentError, match="invalid_uuid"):
        routes.call("POST", "/rescue/ticket", {"operation_id": "x"})
    bad = [
        None,
        {"method": "PUT", "path": PREFIX},
        {"method": "GET", "path": "/platform/"},
        {"method": "GET", "path": PREFIX, "headers": {}},
        {"method": "GET", "path": PREFIX, "cookie": 1},
        {"method": "GET", "path": PREFIX, "secure": "yes"},
        {"method": "POST", "path": PREFIX, "form": {"code": ["a"]}},
        {"method": "POST", "path": PREFIX, "form": {"code": "x" * 600}},
        {"method": "GET", "path": PREFIX + "#x"},
    ]
    for body in bad:
        with subtests.test(body=body), pytest.raises(AgentError, match="invalid_rescue_request|invalid_json"):
            routes.call("POST", "/rescue/exchange", body)


def test_the_console_and_the_agents_own_code_stay_on_the_node_that_was_asked():
    bus = Bus.__new__(Bus)
    bus.coordinator = SimpleNamespace(is_primary=False)
    local = ("exchange", "ticket", "codes/add", "codes/revoke", "sessions/revoke")
    for path in (*(f"/rescue/{name}" for name in local), "/agent/restart", "/agent/rollback"):
        assert bus.should_forward("POST", path) is False
    assert bus.should_forward("GET", "/rescue/codes") is False
    assert bus.should_forward("POST", "/recover") is True  # The action itself is the primary's.


# ---------------------------------------------------------------------------------------- sessions


def test_sessions_are_signed_expire_and_can_all_be_revoked(service, monkeypatch, subtests):
    sessions = rescue.RescueSessions(service.store.root)
    token, payload = sessions.issue("code")
    assert sessions.verify(token)["sid"] == payload["sid"]
    assert stat.S_IMODE((service.store.root / "rescue-signing.key").stat().st_mode) == 0o600
    body, signature = token.split(".")
    forged = rescue._b64(json.dumps({**payload, "kind": "approver"}).encode()).decode()
    cases = {
        "another payload under the same signature": f"{forged}.{signature}",
        "a signature cut short": f"{body}.{signature[:-2]}",
        "no signature": body,
        "empty": "",
        "not a string": None,
        "too long": token + "A" * 2000,
    }
    for case, value in cases.items():
        with subtests.test(case=case):
            assert sessions.verify(value) is None
    with subtests.test(case="a status ticket is not a session"):
        from deployment_agent.server import StatusTickets

        service.config["status_http"] = {"public_url": "https://status.example"}
        url = StatusTickets(service).issue("0f8fad5b-d9cb-469f-a165-70867728950e")
        ticket = parse_qs(urlsplit(url).query)["ticket"][0]
        assert ticket.count(".") == 1 and sessions.verify(ticket) is None
    with subtests.test(case="kinds"):
        for kind, operation in (("code", "0f8fad5b-d9cb-469f-a165-70867728950e"), ("approver", None), ("root", None)):
            with pytest.raises(AgentError, match="invalid_rescue_session"):
                sessions.issue(kind, operation=operation)
    with subtests.test(case="expired"):
        now = rescue.time.time()
        monkeypatch.setattr(rescue.time, "time", lambda: now + rescue.SESSION_SECONDS["code"] + 1)
        assert sessions.verify(token) is None
        monkeypatch.setattr(rescue.time, "time", lambda: now)
    with subtests.test(case="revoked epoch"):
        assert sessions.verify(token) is not None
        sessions.revoke()
        assert sessions.verify(token) is None
        assert rescue.RescueSessions(service.store.root).verify(sessions.issue("code")[0]) is not None


# ---------------------------------------------------------------------------------------- entry


def test_without_a_session_the_console_only_offers_the_entry(service, tmp_path):
    failed(service, tmp_path)
    browser = Browser(service)
    page = browser.get()
    assert page["status"] == 200 and 'name="code"' in page["html"] and "migration_failed" not in page["html"]
    assert "O site está em manutenção." in page["html"]  # Nothing else of the installation (#1493).
    for private in ("falhou", "0.21.0", "Núcleo", "Recomendado", "Geração", "Agente"):
        assert private not in page["html"], private
    policy = page["headers"]["Content-Security-Policy"]
    assert "default-src 'none'" in policy and "script" not in policy and "<script" not in page["html"]
    assert "frame-ancestors 'none'" in policy and "form-action 'self'" in policy
    assert browser.get(PREFIX + "other")["status"] == 404
    for route in ("confirm", "run", "logout"):
        refused = browser.post(route, csrf="x", action="abort")
        assert refused["status"] == 403 and 'name="code"' in refused["html"]
    assert service.worker is None and Path(service.config["maintenance_marker"]).exists()


def test_a_code_opens_one_session_and_is_consumed(service, tmp_path):
    operation = failed(service, tmp_path)
    code = new_code(service)
    browser = Browser(service)
    entered = browser.login(code.lower().replace("-", " "))  # As a person types it.
    assert (
        entered["status"] == 303
        and entered["headers"]["Location"] == PREFIX
        and "Max-Age=7200" in (entered["headers"]["Set-Cookie"])
    )
    page = browser.get()["html"]
    assert "migration_failed" in page and operation["id"][:8] in page and "backup_ready" in page
    assert str(tmp_path) not in page and code not in page  # Never a path of the server.
    assert Browser(service).login(code)["status"] == 403  # Single use.
    assert Routes(service, None).call("GET", "/rescue/codes", None)["codes"] == []
    events = recorded(service)
    assert [event["event"] for event in events] == ["code_added", "code_used", "code_refused"]
    assert code not in json.dumps(events) and browser.cookie not in json.dumps(events)


def test_wrong_codes_are_counted_and_never_lock_the_entry(service, tmp_path):
    failed(service, tmp_path)
    code = new_code(service)
    browser = Browser(service, secure=False)
    for _ in range(8):
        refused = browser.login("AAAAA-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA")
        assert refused["status"] == 403 and "Set-Cookie" not in refused["headers"]
    assert browser.login("")["status"] == 403
    assert sum(event["event"] == "code_refused" for event in recorded(service)) == 9
    assert browser.login(code)["status"] == 303  # The administrator still gets in.


def test_the_approvers_ticket_is_bound_to_the_operation_and_ends_with_it(service, tmp_path):
    operation = failed(service, tmp_path)
    done = journal_operation(service, tmp_path, state="succeeded", stage="ready")
    routes = Routes(service, None)
    with pytest.raises(AgentError, match="rescue_ticket_unavailable"):
        routes.call("POST", "/rescue/ticket", {"operation_id": done["id"]})
    # Asked for with the approval, before the plan is delivered: it opens nothing until the operation exists.
    early = routes.call("POST", "/rescue/ticket", {"operation_id": "0f8fad5b-d9cb-469f-a165-70867728950e"})
    waiting = Browser(service)
    waiting.cookie = early["value"]
    page = waiting.get()["html"]
    assert 'name="code"' in page and "migration_failed" not in page and "terminou" not in page
    assert waiting.post("run", csrf="x", action="agent_restart")["status"] == 403
    actor = "9a0b1c2d-0000-4000-8000-000000000001"
    ticket = routes.call("POST", "/rescue/ticket", {"operation_id": operation["id"], "actor_id": actor})
    assert (ticket["name"], ticket["path"], ticket["max_age"]) == (rescue.COOKIE, PREFIX, 24 * 3600)
    browser = Browser(service)
    browser.cookie = ticket["value"]
    assert "migration_failed" in browser.get()["html"]
    assert result_of(browser.run("abort")) == "started_abort"
    service.worker.join(10)
    assert service.store.get("operations", operation["id"])["state"] == "cancelled"
    settled = browser.get()
    assert settled["status"] == 200 and "terminou" in settled["html"] and 'name="code"' in settled["html"]
    assert browser.post("run", csrf="x", action="agent_restart")["status"] == 403 and browser.restarts == 0
    issued = [event for event in recorded(service) if event["event"] == "ticket_issued"][-1]
    assert (issued["operation"], issued["actor_id"]) == (operation["id"], actor) and ticket["value"] not in str(issued)


# ---------------------------------------------------------------------------------------- actions


def session(service):
    browser = Browser(service)
    assert browser.login(new_code(service))["status"] == 303
    return browser


def test_every_action_needs_the_sessions_csrf_and_belongs_to_a_closed_set(service, tmp_path, subtests):
    operation = failed(service, tmp_path)
    browser = session(service)
    csrf = browser.csrf()
    cases = {
        "no csrf": ({"action": "abort"}, "refused_invalid_csrf"),
        "another csrf": ({"action": "abort", "csrf": "x" * 24}, "refused_invalid_csrf"),
        "unknown action": ({"action": "drop_database", "csrf": csrf}, "refused_action_unavailable"),
        "action of another state": ({"action": "recheck", "csrf": csrf}, "refused_action_unavailable"),
        "no action": ({"csrf": csrf}, "refused_action_unavailable"),
    }
    for route in ("confirm", "run"):
        for case, (form, result) in cases.items():
            with subtests.test(route=route, case=case):
                assert result_of(browser.post(route, **form)) == result
    assert service.worker is None
    assert service.store.get("operations", operation["id"])["state"] == "failed"
    refusals = [event for event in recorded(service) if event["event"] == "action_refused"]
    assert {event["result"] for event in refusals} == {"action_unavailable"} and len(refusals) == 3
    with subtests.test(case="the result in the address is a closed vocabulary"):
        page = browser.get(PREFIX + "?r=refused_<b>x</b>")["html"]
        assert "<b>x</b>" not in page and "Recusado" not in page
        assert "expirou" in browser.get(PREFIX + "?r=refused_invalid_csrf")["html"]
        assert "refused_some_new_code" not in browser.get(PREFIX + "?r=refused_some_new_code")["html"]


def test_abort_through_the_console_is_the_sockets_recover(service, tmp_path):
    operation = failed(service, tmp_path)
    browser = session(service)
    assert "Voltar à versão anterior" in browser.get()["html"]
    assert result_of(browser.run("abort")) == "started_abort"
    service.worker.join(10)
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"]) == ("cancelled", "aborted")
    assert not Path(service.config["maintenance_marker"]).exists()
    page = browser.get()["html"]
    assert "atende normalmente" in page and "Voltar à versão anterior" not in page
    started = [event for event in recorded(service) if event["event"] == "action_started"]
    assert [(event["action"], event["kind"]) for event in started] == [("abort", "code")]


def test_a_refusal_of_recover_is_shown_and_recorded(service, tmp_path):
    operation = failed(service, tmp_path)  # No backup: restore is refused by the same guard.
    browser = session(service)
    assert result_of(browser.run("restore")) == "started_restore"  # Accepted at once; it fails in the thread.
    service.worker.join(10)
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["error"]) == ("failed", "backup_not_available")
    assert "backup_not_available" in browser.get()["html"]
    service.store.put("operations", operation["id"], {**row, "state": "succeeded"})
    assert result_of(browser.post("run", csrf=browser.csrf(), action="abort")) == "refused_action_unavailable"


def test_going_back_after_traffic_returned_needs_the_typed_confirmation(service, tmp_path):
    operation = failed(service, tmp_path, traffic_released=True)
    browser = session(service)
    csrf = browser.csrf()
    confirm = browser.post("confirm", csrf=csrf, action="abort")["html"]
    assert 'name="acknowledge"' in confirm and rescue.ACKNOWLEDGE_WORD in confirm
    assert result_of(browser.post("run", csrf=csrf, action="abort")) == "refused_acknowledge_required"
    assert result_of(browser.post("run", csrf=csrf, action="abort", acknowledge="sim")) == (
        "refused_acknowledge_required"
    )
    assert service.worker is None
    assert result_of(browser.post("run", csrf=csrf, action="abort", acknowledge="confirmo")) == "started_abort"
    service.worker.join(10)
    assert service.store.get("operations", operation["id"])["state"] == "cancelled"


def test_while_something_runs_the_console_only_watches(service, tmp_path):
    journal_operation(service, tmp_path, state="running", stage="migration_started")
    browser = session(service)
    page = browser.get()["html"]
    assert 'http-equiv="refresh"' in page and "tarefa em andamento" in page and 'name="action"' not in page
    for action in rescue.ACTIONS:
        assert result_of(browser.post("run", csrf=browser.csrf(), action=action)) == "refused_action_unavailable"
    assert browser.restarts == 0


def test_logout_ends_the_browsers_session(service, tmp_path):
    failed(service, tmp_path)
    browser = session(service)
    out = browser.post("logout", csrf=browser.csrf())
    assert out["status"] == 303 and "Max-Age=0" in out["headers"]["Set-Cookie"] and browser.cookie == ""
    assert 'name="code"' in browser.get()["html"]


def test_every_session_can_be_ended_at_once_through_the_socket(service, tmp_path):
    failed(service, tmp_path)
    first, second = session(service), session(service)
    spare = new_code(service)
    routes = Routes(service, None)
    with pytest.raises(AgentError, match="unknown_fields"):
        routes.call("POST", "/rescue/sessions/revoke", {"all": True})
    actor = "9a0b1c2d-0000-4000-8000-000000000001"
    assert routes.call("POST", "/rescue/sessions/revoke", {"actor_id": actor}) == {"state": "revoked"}
    for browser in (first, second):
        assert 'name="code"' in browser.get()["html"]
    assert recorded(service)[-1] == {**recorded(service)[-1], "event": "sessions_revoked", "actor_id": actor}
    assert Browser(service).login(spare)["status"] == 303  # A code not used yet still opens a new session.


def test_a_node_that_keeps_no_code_says_so(service, tmp_path):
    failed(service, tmp_path)
    service.coordinator = SimpleNamespace(settings=SimpleNamespace(candidate=False), is_primary=False)
    routes = Routes(service, None)
    answer = routes.call("POST", "/rescue/exchange", {"method": "GET", "path": PREFIX})
    assert answer["status"] == 503 and 'name="code"' not in answer["html"]
    for method, path, body in (
        ("GET", "/rescue/codes", None),
        ("POST", "/rescue/codes/add", {}),
        ("POST", "/rescue/codes/revoke", {"id": "x"}),
        ("POST", "/rescue/sessions/revoke", {}),
        ("POST", "/rescue/ticket", {"operation_id": "0f8fad5b-d9cb-469f-a165-70867728950e"}),
    ):
        with pytest.raises(AgentError, match="rescue_not_on_this_node"):
            routes.call(method, path, body)
    service.coordinator.settings.candidate = True
    assert routes.call("GET", "/rescue/codes", None)["codes"] == []


def test_a_candidate_that_is_not_the_primary_sends_the_action_over_the_bus(service, tmp_path):
    operation = failed(service, tmp_path)
    sent = []
    service.coordinator = SimpleNamespace(settings=SimpleNamespace(candidate=True), is_primary=False)
    service.bus = SimpleNamespace(
        should_forward=lambda method, path: path == "/recover",
        forward=lambda method, path, body: sent.append((method, path, body)) or {"id": operation["id"]},
    )
    browser = session(service)
    assert result_of(browser.run("abort")) == "started_abort"
    assert sent == [("POST", "/recover", {"operation_id": operation["id"], "action": "abort"})]
    assert service.worker is None  # Nothing ran here; no code or cookie went over the bus.
    service.bus.forward = lambda method, path, body: (_ for _ in ()).throw(AgentError("no_primary", 503))
    assert result_of(browser.run("abort")) == "refused_no_primary"


def test_the_cli_makes_a_code_and_ends_every_session_with_the_daemon_up(service, tmp_path, capsys):
    failed(service, tmp_path)
    config = {"storage_root": str(service.store.root)}
    made = cli.rescue_command(config, "rescue-code")
    assert set(made) == {"id", "code", "created_at", "expires_at", "path"} and made["path"] == PREFIX
    browser = Browser(service)
    assert browser.login(made["code"])["status"] == 303 and "migration_failed" in browser.get()["html"]
    assert cli.rescue_command(config, "revoke-rescue-sessions") == {"state": "revoked"}
    assert 'name="code"' in browser.get()["html"]
    with pytest.raises(AgentError, match="storage_root_missing"):
        cli.rescue_command({"storage_root": str(tmp_path / "absent")}, "rescue-code")


# ---------------------------------------------------------------------------------------- #1231


def test_a_stuck_maintenance_never_refuses_changing_the_agent(service, tmp_path, subtests):
    with subtests.test(case="failed operation and marker"):
        operation = failed(service, tmp_path)
        with pytest.raises(AgentError, match="recovery_or_operation_pending"):
            service.ensure_available()
        service.ensure_agent_changeable()
    with subtests.test(case="interrupted"):
        service.store.put("operations", operation["id"], {**operation, "state": "interrupted"})
        service.ensure_agent_changeable()
    for state in ("queued", "running"):
        with subtests.test(case=state):
            service.store.put("operations", operation["id"], {**operation, "state": state})
            with pytest.raises(AgentError, match="recovery_or_operation_pending"):
                service.ensure_agent_changeable()
    service.store.put("operations", operation["id"], operation)
    with subtests.test(case="a plan in preparation"):
        plan_id = operation["binding"]["plan_id"]
        record = service.store.get("plans", plan_id)
        service.store.put("plans", plan_id, {**record, "state": "preparing"})
        with pytest.raises(AgentError, match="recovery_or_operation_pending"):
            service.ensure_agent_changeable()
        service.store.put("plans", plan_id, record)
    with subtests.test(case="a live worker"):
        release = threading.Event()
        service.worker = threading.Thread(target=release.wait)
        service.worker.start()
        try:
            with pytest.raises(AgentError, match="deployment_busy"):
                service.ensure_agent_changeable()
        finally:
            release.set()
            service.worker.join(5)
        service.ensure_agent_changeable()


def test_restart_and_rollback_of_the_agent_through_the_socket(service, tmp_path, monkeypatch):
    switched = []
    monkeypatch.setattr(selfupdate, "rollback", lambda config: switched.append(1) or {"current": "0.12.0-x"})
    operation = failed(service, tmp_path)
    routes = Routes(service, None)
    assert routes.call("POST", "/agent/restart", {}) == {"state": "restarting"} and routes.restart_after_response
    with pytest.raises(AgentError, match="unknown_fields"):
        Routes(service, None).call("POST", "/agent/restart", {"force": True})
    routes = Routes(service, None)
    assert routes.call("POST", "/agent/rollback", {})["current"] == "0.12.0-x" and routes.restart_after_response
    service.store.put("operations", operation["id"], {**operation, "state": "running"})
    for path in ("/agent/restart", "/agent/rollback"):
        routes = Routes(service, None)
        with pytest.raises(AgentError, match="recovery_or_operation_pending"):
            routes.call("POST", path, {})
        assert routes.restart_after_response is False
    assert switched == [1]


def test_the_console_restarts_and_rolls_back_the_agent(service, tmp_path, monkeypatch):
    failed(service, tmp_path)
    browser = session(service)
    page = browser.get()["html"]
    assert "Reiniciar o agente" in page and "Voltar o agente à versão anterior" not in page  # No previous version.
    assert result_of(browser.run("agent_restart")) == "started_agent_restart" and browser.restarts == 1
    assert result_of(browser.post("run", csrf=browser.csrf(), action="agent_rollback")) == "refused_action_unavailable"
    root = tmp_path / "agent-root"
    (root / "versions" / "0.6.0-abc").mkdir(parents=True)
    (root / "versions" / "0.6.0-abc" / "READY").write_text("")
    (root / "state.json").write_text(json.dumps({"current": "0.7.0-def", "previous": "0.6.0-abc"}))
    service.config["agent_root"] = str(root)
    monkeypatch.setattr(selfupdate, "rollback", lambda config: {"current": "0.6.0-abc"})
    assert "Voltar o agente à versão anterior" in browser.get()["html"]
    assert result_of(browser.run("agent_rollback")) == "started_agent_rollback" and browser.restarts == 2
    assert 'http-equiv="refresh"' in browser.get(PREFIX + "?r=started_agent_rollback")["html"]


def test_the_console_updates_the_agent_from_the_verified_index(service, tmp_path, monkeypatch):
    from deployment_agent import agent_index

    failed(service, tmp_path)
    root = tmp_path / "agent-root"
    root.mkdir()
    service.config["agent_root"] = str(root)
    offers = [
        {"version": "2.0.0", "protocol": "2.0", "patch": False, "source_id": "main"},  # Another major: never.
        {"version": "1.4.0", "protocol": "1.3", "patch": True, "source_id": "main"},
    ]
    monkeypatch.setattr(agent_index, "offers", lambda service: offers)
    calls, restarts = [], []
    service.fetch_release = lambda component, version, source, **options: (
        calls.append((component, version, source, options)) or {"digest": "a" * 64}
    )
    service.update_agent = lambda release, actor_id=None: calls.append(release) or {"state": "restarting"}
    service.request_restart = lambda: restarts.append(1)
    browser = session(service)
    page = browser.get()["html"]
    assert 'value="agent_update"' in page and "1.4.0" in page and "2.0.0" not in page
    assert result_of(browser.run("agent_update")) == "started_agent_update"
    service.worker.join(10)
    assert calls == [
        ("skeleton-deployment-agent", "1.4.0", "main", {"accept_digest": None, "actor_id": None}),
        "a" * 64,
    ]
    assert restarts == [1]
    assert json.loads((service.store.root / "rescue-action.json").read_text())["state"] == "done"
    service.update_agent = lambda release, actor_id=None: (_ for _ in ()).throw(AgentError("agent_build_failed"))
    assert result_of(browser.run("agent_update")) == "started_agent_update"
    service.worker.join(10)
    assert restarts == [1] and "agent_build_failed" in browser.get()["html"]
    assert recorded(service)[-1]["event"] == "action_failed" and recorded(service)[-1]["result"] == "agent_build_failed"
    monkeypatch.setattr(agent_index, "offers", lambda service: (_ for _ in ()).throw(RuntimeError("index")))
    page = browser.get()
    assert page["status"] == 200 and 'value="agent_update"' not in page["html"]  # An unreadable index: no offer.


def conflict(service):
    Path(service.config["maintenance_marker"]).write_text(json.dumps({"stage": recovery.CONFLICT_STAGE}))


def test_recheck_ends_an_active_state_conflict_only_when_the_state_agrees(service, tmp_path, subtests):
    marker = Path(service.config["maintenance_marker"])
    with subtests.test(case="no conflict marker"):
        with pytest.raises(AgentError, match="no_active_state_conflict"):
            recovery.recheck_active(service)
        marker.write_text(json.dumps({"operation": "x", "stage": "maintenance_entering"}))
        with pytest.raises(AgentError, match="no_active_state_conflict"):
            recovery.recheck_active(service)
        assert marker.exists()
    with subtests.test(case="pointer elsewhere"):
        conflict(service)
        source = service.backend.active()
        service.backend.active = lambda: tmp_path / "elsewhere"
        with pytest.raises(AgentError, match="active_pointer_conflict"):
            recovery.recheck_active(service)
        service.backend.active = lambda: source
        assert marker.exists()
    with subtests.test(case="changed files"):
        (service.source / "approved.txt").write_text("tampered")
        (service.source / "extra.txt").write_text("new")
        with pytest.raises(AgentError, match="local_file_drift") as refused:
            recovery.recheck_active(service)
        assert refused.value.details == {"count": 2} and marker.exists()
        (service.source / "approved.txt").write_text("before")
        (service.source / "extra.txt").unlink()
    with subtests.test(case="an operation waits"):
        operation = journal_operation(service, tmp_path, state="interrupted", stage="interrupted")
        conflict(service)
        with pytest.raises(AgentError, match="recovery_or_operation_pending"):
            recovery.recheck_active(service)
        service.store.put("operations", operation["id"], {**operation, "state": "cancelled"})
        assert marker.exists()
    with subtests.test(case="coherent"):
        assert recovery.recheck_active(service) == {"state": "cleared"}
        assert not marker.exists()


def test_repoint_puts_the_recorded_release_back_and_checks_the_health(service, tmp_path, subtests):
    marker = Path(service.config["maintenance_marker"])
    service.backend.active = lambda: tmp_path / "elsewhere"
    with subtests.test(case="no conflict marker"), pytest.raises(AgentError, match="no_active_state_conflict"):
        recovery.repoint_active(service)
    conflict(service)
    with subtests.test(case="the recorded release was changed"):
        (service.source / "approved.txt").write_text("tampered")
        with pytest.raises(AgentError, match="local_file_drift"):
            recovery.repoint_active(service)
        (service.source / "approved.txt").write_text("before")
        assert service.backend.cutover.calls == [] and marker.exists()
    with subtests.test(case="unhealthy"):

        def unhealthy(inventory):
            raise AgentError("health_check_failed", 409)

        service.health = unhealthy
        with pytest.raises(AgentError, match="health_check_failed"):
            recovery.repoint_active(service)
        assert marker.exists()  # The maintenance stays on.
        service.health = lambda inventory: None
    with subtests.test(case="healthy"):
        service.backend.cutover.calls.clear()
        service.backend.start.calls.clear()
        assert recovery.repoint_active(service) == {"state": "repointed"}
        assert service.backend.cutover.calls == [(service.source,)]
        assert [call[0] for call in service.backend.start.calls] == [service.source]
        assert not marker.exists()


def test_the_console_offers_the_ways_out_of_an_active_state_conflict(service, tmp_path):
    conflict(service)
    browser = session(service)
    page = browser.get()["html"]
    assert "Conferir de novo" in page and "Repor o release ativo" in page and "não confere" in page
    (service.source / "approved.txt").write_text("tampered")
    assert result_of(browser.run("recheck")) == "refused_local_file_drift"
    assert "Arquivos diferentes: 1" in browser.get()["html"]
    (service.source / "approved.txt").write_text("before")
    source = service.backend.active()
    service.backend.active = lambda: tmp_path / "elsewhere"
    assert result_of(browser.run("recheck")) == "refused_active_pointer_conflict"
    assert result_of(browser.run("repoint")) == "started_repoint"
    service.worker.join(10)
    service.backend.active = lambda: source
    assert service.backend.cutover.calls == [(service.source,)]
    assert not Path(service.config["maintenance_marker"]).exists()
    page = browser.get()["html"]
    assert "atende normalmente" in page and "Conferir de novo" not in page
    events = [(event["event"], event.get("action")) for event in recorded(service)]
    assert events[-2:] == [("action_started", "repoint"), ("action_finished", "repoint")]
    conflict(service)
    assert result_of(browser.run("recheck")) == "started_recheck"
    assert not Path(service.config["maintenance_marker"]).exists()


def test_the_console_shows_the_redacted_tail_of_the_last_step(service, tmp_path):
    """The log of the pending operation (#1232): escaped, redacted, and nothing when there is none."""
    operation = failed(service, tmp_path)
    browser = session(service)
    assert "Log da última etapa" not in browser.get()["html"]
    directory = service.store.root / "logs" / operation["id"]
    directory.mkdir(parents=True, mode=0o700)
    (directory / "01-migration_failed.log").write_text(
        "<b>relation</b> missing\nAuthorization: Bearer planted-console-token-0123456789\n"
    )
    page = browser.get()["html"]
    assert "Log da última etapa" in page and "01-migration_failed" in page
    assert "&lt;b&gt;relation&lt;/b&gt; missing" in page and "planted-console-token" not in page


def test_the_console_lists_the_problems_the_quick_checks_find(service, tmp_path):
    """The diagnostics of #1233 in the console: codes only, and no database check at each refresh."""
    failed(service, tmp_path)
    browser = session(service)
    service.backend.database_checks = lambda *args: pytest.fail("the console never checks the database")
    page = browser.get()["html"]
    assert (
        "<strong>Diagnóstico</strong>" in page
        and "pede atenção" in page.replace("pedem", "pede")
        and "maintenance_on" in page
    )
    assert str(service.store.root) not in page


AFTER_MIGRATIONS = [*STAGES, "migration_started", "migrated", "runtime_checked"]


def core_update(service, tmp_path, stages, **fields):
    """A failed core update from 0.20.0 to 0.21.0, one minute between its stages."""
    trail = [{"stage": stage, "at": f"2026-11-30T09:{30 + n}:00+00:00"} for n, stage in enumerate(stages)]
    operation = failed(service, tmp_path, events=trail, action="core_update", **fields)
    plan_id = operation["binding"]["plan_id"]
    record = service.store.get("plans", plan_id)
    record["previous_inventory"]["core"] = {"version": "0.20.0"}
    service.store.put("plans", plan_id, record)
    return operation


def backup_file(tmp_path, **metadata):
    path = tmp_path / "backup.json"
    path.write_text(json.dumps({"database": "database.dump", **metadata}))
    return str(path)


def card(page):
    """The first card, up to the list of the other actions."""
    return page.split('<section class="now">', 1)[1].split("</section>", 1)[0] if '"now"' in page else ""


def test_the_console_says_what_happened_and_recommends_the_restore(service, tmp_path):
    """#1493: one sentence, the action for this case first, and what does not fit without a button."""
    stages = [*AFTER_MIGRATIONS, "workers_started", "failed", "auto_rollback_started", "auto_rollback_failed"]
    core_update(service, tmp_path, stages, backup=backup_file(tmp_path), rollback="restore")
    browser = session(service)
    page = browser.get()["html"]
    assert (
        "A atualização para 0.21.0 falhou em 30/11/2026 às 09:38 (UTC), na conferência da versão nova, depois de "
        "mudar o banco. A volta automática não terminou. O site não recebeu dados desde então."
    ) in page
    assert "O site está em manutenção desde 30/11/2026 09:31 (UTC)." in page
    first = card(page)
    assert "Recomendado para este caso" in first and "Restaurar o backup e voltar para 0.20.0" in first
    assert "backup feito em 30/11/2026 às 09:33 (UTC)" in first and 'value="restore"' in first
    assert page.count('value="restore"') == 1 and 'value="abort"' not in page
    assert "Não serve agora" in page and "só o backup resolve" in page
    # The log and the codes stay, folded, after the actions.
    assert page.index("Para entender melhor") > page.index("Outras ações") and "<details><summary>" in page
    assert "migration_failed" in page.split("Para entender melhor")[1] and "migration_failed" not in first
    confirm = browser.post("confirm", csrf=browser.csrf(), action="restore")["html"]
    assert "O banco volta ao backup feito em 30/11/2026 às 09:33 (UTC)" in confirm
    assert "O núcleo volta para a versão 0.20.0" in confirm and "nada se perde" in confirm
    assert ">Restaurar o backup</button>" in confirm and ">Confirmar</button>" not in confirm


def test_the_recommendation_is_the_rule_of_the_automatic_rollback(service, tmp_path, subtests):
    """The same answer, whether or not this server rolls back by itself, and never an unsafe action."""
    external = tmp_path / "external"
    external.mkdir()
    cases = {
        "database untouched": (STAGES, {}, "abort", ""),
        "database changed": (AFTER_MIGRATIONS, {"backup": backup_file(tmp_path)}, "restore", ""),
        "restore not finished": (
            [*AFTER_MIGRATIONS, "restore_started"],
            {"backup": backup_file(tmp_path)},
            "restore",
            "",
        ),
        "new data": (AFTER_MIGRATIONS, {"backup": backup_file(tmp_path), "traffic_released": True}, None, "perde"),
        "committed": ([*AFTER_MIGRATIONS, "committed"], {"backup": backup_file(tmp_path)}, None, "confirmada"),
        "no backup": (AFTER_MIGRATIONS, {}, None, "não tem backup"),
        "continuous backup": (
            AFTER_MIGRATIONS,
            {"backup": backup_file(external, kind="external")},
            None,
            "contínuo da infraestrutura",
        ),
    }
    for case, (stages, fields, action, text) in cases.items():
        with subtests.test(case=case):
            operation = core_update(service, tmp_path, stages, **fields)
            record = service.store.get("plans", operation["binding"]["plan_id"])
            assert recovery.way_back(service, operation, record)[0] == action
            assert recovery.rollback_action(service, operation, record) == action
            service.config["auto_rollback"] = False
            page = session(service).get()["html"]
            service.config["auto_rollback"] = True
            first = card(page)
            if action:
                assert f'value="{action}"' in first and "Recomendado para este caso" in first
            else:
                assert "Recomendado" not in page and "<button" not in first and text in first
            service.store.put("operations", operation["id"], {**operation, "state": "cancelled"})


def test_the_advice_reads_the_database_once_and_never_breaks_the_console(service, tmp_path):
    """Only the transaction of ``migrate_atomic`` needs the probe; its answer is kept, a failure is no advice."""
    operation = core_update(service, tmp_path, [*STAGES, "migration_started"], backup=backup_file(tmp_path))
    operation["plan"] = {**operation["plan"], "migration_mode": "atomic", "applied_migrations": ["a"]}
    service.store.put("operations", operation["id"], operation)
    calls = []
    service.backend.probe = lambda release: calls.append(release) or {"applied": ["a"]}
    browser = session(service)
    for _ in range(3):
        page = browser.get()["html"]
    assert len(calls) == 1 and 'value="abort"' in card(page) and "o banco ficou como estava" in page
    operation["events"].append({"stage": "recovery_failed", "at": "2026-11-30T10:00:00+00:00"})
    service.store.put("operations", operation["id"], operation)
    service.state = lambda: (_ for _ in ()).throw(AgentError("active_state_unavailable"))
    assert browser.get()["status"] == 200


def test_the_sentence_leaves_out_what_the_journal_does_not_say():
    operation = {"action": "install", "state": "failed", "events": [{"stage": "approved"}, "broken"], "plan": {}}
    text = rescue_text.sentence(operation, None, untouched=False)
    assert text == "A instalação do aplicativo falhou, na conferência inicial. Ela não tinha tirado o site do ar."
    assert rescue_text.sentence({"action": "cluster_restart", "state": "running"}, None, untouched=False) == (
        "A reinicialização dos nós está em andamento."
    )
    interrupted = [{"stage": "maintenance_entering"}, {"stage": "interrupted", "at": "nunca"}]
    text = rescue_text.sentence({"state": "interrupted", "events": interrupted}, None, untouched=False)
    assert text.startswith("A operação foi interrompida, ao colocar o site em manutenção, antes de mudar o banco.")


def test_a_slow_action_records_its_start_before_a_fast_worker_ends_it(service, tmp_path, monkeypatch):
    """The history reads start, then end: a worker that finishes at once never records its end first."""

    class Instant(threading.Thread):
        def start(self):  # The worker runs to its end before the request goes on.
            self.run()

        def is_alive(self):
            return False

        def join(self, timeout=None):
            return None

    monkeypatch.setattr(rescue.threading, "Thread", Instant)
    conflict(service)
    browser = session(service)
    source = service.backend.active()
    service.backend.active = lambda: tmp_path / "elsewhere"
    assert result_of(browser.run("repoint")) == "started_repoint"
    service.backend.active = lambda: source
    events = [(event["event"], event.get("action")) for event in recorded(service)]
    assert events[-2:] == [("action_started", "repoint"), ("action_finished", "repoint")]
    assert [event for event, _ in events].count("action_started") == 1
