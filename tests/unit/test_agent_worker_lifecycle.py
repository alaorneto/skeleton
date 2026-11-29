"""The agent controls the application services only through the control volume (#40, #651, #932).

Drain and stop stop the web and then the workers before migrations; restart starts the web and
then the workers on the new release. There is no command line in the configuration any more: an
``agent.json`` written by an earlier version with ``commands`` still loads, with a warning.
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import control  # noqa: E402
from deployment_agent.backends import Backend, backend_for  # noqa: E402
from deployment_agent.config import Config  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402

LEGACY_COMMANDS = {
    "drain": ["/usr/local/bin/python", "-m", "deployment_agent", "control", "stop", "web"],
    "restart": [
        "/usr/local/bin/python",
        "-m",
        "deployment_agent",
        "control",
        "restart",
        "web",
        "--release",
        "{release}",
    ],
    "stop": ["/usr/local/bin/python", "-m", "deployment_agent", "control", "stop", "web"],
}


def lifecycle_backend(tmp_path, monkeypatch, *, fail=None):
    calls = []

    def request_and_wait(control_root, state_root, services, action, *, timeout, release="", operation="", **kwargs):
        calls.append((tuple(services), action, release, operation))
        if fail is not None and (tuple(services), action) == fail:
            raise control.ControlError("service_control_timeout", services[0])
        return {}

    monkeypatch.setattr(control, "request_and_wait", request_and_wait)
    service_control = {"control_root": str(tmp_path / "services"), "state_root": str(tmp_path / "state")}
    backend = Backend({"service_control": service_control, "active_link": "/srv/current"}, None)
    return backend, calls


def test_drain_stops_web_then_workers_and_start_restarts_them_on_the_new_release(tmp_path, monkeypatch):
    backend, calls = lifecycle_backend(tmp_path, monkeypatch)
    backend.drain("/srv/releases/old", "op-1")
    backend.start("/srv/releases/new", "op-1")
    backend.stop("/srv/releases/new", "op-2")
    assert calls == [
        (("web",), "stop", "", "op-1"),
        (("worker", "scheduler"), "stop", "", "op-1"),
        (("web",), "restart", "/srv/releases/new", "op-1"),
        (("worker", "scheduler"), "restart", "/srv/releases/new", "op-1"),  # New release code.
        (("web",), "stop", "", "op-2"),
        (("worker", "scheduler"), "stop", "", "op-2"),
    ]


@pytest.mark.parametrize(
    ("method", "fail", "code"),
    [
        ("drain", (("web",), "stop"), "drain_failed"),
        ("drain", (("worker", "scheduler"), "stop"), "worker_stop_failed"),
        ("start", (("web",), "restart"), "restart_failed"),
        ("start", (("worker", "scheduler"), "restart"), "worker_restart_failed"),
        ("stop", (("web",), "stop"), "stop_failed"),
    ],
)
def test_a_service_that_does_not_confirm_keeps_the_former_error_codes(tmp_path, monkeypatch, method, fail, code):
    backend, _ = lifecycle_backend(tmp_path, monkeypatch, fail=fail)
    with pytest.raises(AgentError, match=code):
        getattr(backend, method)("/srv/releases/r", "op")


def test_the_real_control_files_are_written_for_each_service(tmp_path):
    """Without a fake: one request.json per service; a launcher that confirms ends the wait."""
    service_control = {"control_root": str(tmp_path / "services"), "state_root": str(tmp_path / "state"), "timeout": 5}
    backend = Backend({"service_control": service_control, "active_link": "/srv/current"}, None)
    import threading
    import time

    def confirm():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            request = control.read_json(tmp_path / "services" / "web" / "request.json")
            if request is not None:
                control.write_json(
                    tmp_path / "state" / "web" / "state.json",
                    {"id": request["id"], "state": "stopped", "release": "", "pid": None},
                )
                return
            time.sleep(0.05)

    (tmp_path / "state" / "web").mkdir(parents=True)
    thread = threading.Thread(target=confirm)
    thread.start()
    backend.hook("stop", "/srv/releases/r", "op-9")
    thread.join()
    request = control.read_json(tmp_path / "services" / "web" / "request.json")
    assert (request["action"], request["operation"]) == ("stop", "op-9")


def private(path, text):
    path.write_text(text)
    path.chmod(0o600)
    return str(path)


def agent_config(tmp_path, *, drop=(), **changes):
    values = {
        "storage_root": str(tmp_path / "state"),
        "releases_root": str(tmp_path / "releases"),
        "project_root": str(tmp_path / "base"),
        "active_link": str(tmp_path / "current"),
        "socket_path": str(tmp_path / "agent.sock"),
        "token_file": private(tmp_path / "token", "t" * 40),
        "runtime_env_file": private(tmp_path / "runtime.env", "DATABASE_URL=postgres://runtime:x@db/app\n"),
        "migration_env_file": private(tmp_path / "migration.env", "MIGRATION_DATABASE_URL=postgres://owner:y@db/app\n"),
        "build_env_file": private(tmp_path / "build.env", ""),
        "requirements_lock": str(tmp_path / "requirements.txt"),
        "wheelhouse": str(tmp_path / "wheels"),
        "maintenance_marker": str(tmp_path / "maintenance"),
        "project_paths": ["manage.py"],
        "approved_publishers": {"key": str(tmp_path / "key.pem")},
        "service_control": {"control_root": str(tmp_path / "services"), "state_root": str(tmp_path / "states")},
        "health_urls": ["http://127.0.0.1:8000/health/live/"],
        "backend": "directory",
        **changes,
    }
    for key in drop:
        values.pop(key)
    path = Path(private(tmp_path / "agent.json", json.dumps(values)))
    return Config.load(path)


def test_a_legacy_commands_key_is_ignored_with_a_warning(tmp_path, capsys):
    config = agent_config(tmp_path, commands=LEGACY_COMMANDS)
    assert "commands" not in config.values
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    assert events == [{"event": "legacy_config_key_ignored", "key": "commands"}]
    assert isinstance(backend_for(config, None), Backend)


def test_service_control_is_required_and_the_host_compose_backend_is_gone(tmp_path, subtests):
    with subtests.test("no service_control"), pytest.raises(AgentError, match="missing_service_control"):
        agent_config(tmp_path, drop=("service_control",))
    with subtests.test("compose"), pytest.raises(AgentError, match="unsupported_backend"):
        agent_config(tmp_path, backend="compose")
    with subtests.test("other"), pytest.raises(AgentError, match="invalid_backend"):
        agent_config(tmp_path, backend="kubernetes")
