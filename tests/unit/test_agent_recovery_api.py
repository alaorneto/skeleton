"""Recovery through the running daemon (#1005): no throwaway container, no Compose file.

The routes run as the bus runs them (``Routes``); the socket's token is the same as for every
route (tests/unit/test_agent_server*.py). ``recover`` is checked at once and runs in a thread.
"""

from argparse import Namespace
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import __main__ as cli  # noqa: E402
from deployment_agent.bus import Bus  # noqa: E402
from deployment_agent.routes import Routes  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation  # noqa: E402

pytestmark = pytest.mark.posix
STAGES = ["approved", "maintenance_entering", "drained", "backup_ready"]


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    result.health = lambda inventory: None
    return result


def failed(service, tmp_path):
    events = [{"stage": stage, "at": "2026-11-30T00:00:00+00:00"} for stage in STAGES]
    return journal_operation(service, tmp_path, state="failed", stage="failed", events=events, error="x")


def test_recover_through_the_daemon_runs_in_a_thread_and_ends_in_the_journal(service, tmp_path):
    operation = failed(service, tmp_path)
    started = Routes(service, None).call("POST", "/recover", {"operation_id": operation["id"], "action": "abort"})
    assert started["recovery"] == "abort" and started["id"] == operation["id"]
    service.worker.join(10)
    assert service.store.get("operations", operation["id"])["state"] == "cancelled"


def test_recover_is_refused_at_once_with_the_reason(service, tmp_path, subtests):
    operation = failed(service, tmp_path)
    routes = Routes(service, None)
    cases = {
        "unknown field": (
            {"operation_id": operation["id"], "action": "abort", "force": True},
            "invalid_recover_fields",
        ),
        "flag that is not a boolean": (
            {"operation_id": operation["id"], "action": "abort", "acknowledge_new_writes": "yes"},
            "invalid_recover_fields",
        ),
        "unknown action": ({"operation_id": operation["id"], "action": "drop"}, "invalid_recovery_action"),
    }
    for case, (body, code) in cases.items():
        with subtests.test(case=case):
            with pytest.raises(AgentError) as refused:
                routes.call("POST", "/recover", body)
            assert refused.value.code == code
    with subtests.test(case="not waiting for a recovery"):
        done = journal_operation(service, tmp_path, state="succeeded", stage="ready")
        with pytest.raises(AgentError, match="operation_not_recoverable"):
            routes.call("POST", "/recover", {"operation_id": done["id"], "action": "abort"})
    assert getattr(service, "worker", None) is None  # Nothing started.


def test_journal_and_prune_answer_through_the_daemon(service, tmp_path):
    operation = failed(service, tmp_path)
    journal = Routes(service, None).call("GET", "/journal", None)
    assert [row["id"] for row in journal["operations"]] == [operation["id"]]
    result = Routes(service, None).call("POST", "/prune", {"plan_days": 30})
    assert result["apply"] is False
    with pytest.raises(AgentError, match="invalid_prune_fields"):
        Routes(service, None).call("POST", "/prune", {"plan_days": -1})


def test_agent_rollback_switches_and_asks_for_the_restart(service, monkeypatch):
    from deployment_agent import selfupdate

    monkeypatch.setattr(selfupdate, "rollback", lambda config: {"current": "0.12.0-x", "next_steps": ["docker"]})
    routes = Routes(service, None)
    result = routes.call("POST", "/agent/rollback", {})
    assert result == {"current": "0.12.0-x", "next_steps": []} and routes.restart_after_response is True


def test_a_follower_keeps_its_own_agent_rollback_and_forwards_the_recovery():
    bus = Bus.__new__(Bus)
    bus.coordinator = SimpleNamespace(is_primary=False)
    assert not bus.should_forward("POST", "/agent/rollback")  # This node's code, never the primary's.
    assert bus.should_forward("POST", "/recover") and bus.should_forward("GET", "/journal")


def test_the_cli_follows_the_recovery_until_its_own_final_stage(monkeypatch):
    answers = iter([{"stage": "failed"}, {"stage": "restore_started"}, {"stage": "restored", "state": "restored"}])
    client = SimpleNamespace(
        recover=lambda *args, **kwargs: {"stage": "failed"}, operation=lambda operation_id: next(answers)
    )
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    options = Namespace(
        command="recover",
        operation_id="op",
        action="restore",
        acknowledge_new_writes=False,
        external_restored=False,
    )
    assert cli.through_daemon(client, options) == {"stage": "restored", "state": "restored"}
