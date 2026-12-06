"""The consultation of the sources in the background (#1163): the agent answers at once."""

import threading
from types import SimpleNamespace

from deployment_agent import catalogue
from deployment_agent.storage import AgentError


def wait_idle(service, timeout=5):
    thread = next((t for t in threading.enumerate() if t.name == "deployment-catalogue-check"), None)
    if thread is not None:
        thread.join(timeout)
    return catalogue.check_state(service)


def test_start_answers_at_once_and_never_doubles_a_running_check(monkeypatch, subtests):
    release, calls = threading.Event(), []

    def refresh(service):
        calls.append(service)
        assert release.wait(5)
        return {"checked_at": "now", "sources": []}

    monkeypatch.setattr(catalogue, "refresh_sources", refresh)
    service = SimpleNamespace()
    with subtests.test("idle before anything"):
        assert catalogue.check_state(service)["state"] == "idle"
    with subtests.test("started: running, answered before the sources"):
        first = catalogue.start_check(service)["check"]
        second = catalogue.start_check(service)["check"]
        assert first["state"] == second["state"] == "running" and first["started_at"] == second["started_at"]
    release.set()
    with subtests.test("finished: idle, without error, one consultation only"):
        state = wait_idle(service)
        assert state["state"] == "idle" and state["error_code"] is None and state["finished_at"]
        assert len(calls) == 1


def test_a_failed_check_keeps_only_its_code(monkeypatch, subtests):
    service = SimpleNamespace()
    for error, code in ((AgentError("catalogue_unavailable"), "catalogue_unavailable"), (OSError("x"), None)):
        with subtests.test(code or "unexpected"):

            def refresh(service, error=error):
                raise error

            monkeypatch.setattr(catalogue, "refresh_sources", refresh)
            monkeypatch.setattr(catalogue, "log_internal_error", lambda error: None)
            catalogue.start_check(service)
            state = wait_idle(service)
            assert state["state"] == "idle" and state["error_code"] == (code or "catalogue_check_failed")
