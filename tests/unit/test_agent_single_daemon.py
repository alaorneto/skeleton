"""One agent process per node (#1002): the life lock, the refused start and the image's fallback.

A second daemon, or an offline command that writes, refuses with ``agent_running`` while another
agent process holds the node's lock; a start refused that way takes its boot count back, so it
never sends the node to the image's agent; and the inventory says when the entrypoint did.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import selfupdate, server, storage  # noqa: E402
from deployment_agent.storage import AgentError, acquire_agent_lock, agent_lock_path  # noqa: E402
from tests.unit.agent_helpers import agent_config, bare_service  # noqa: E402

pytestmark = pytest.mark.posix


@pytest.fixture(autouse=True)
def no_lock_held():
    storage.release_agent_lock()
    yield
    storage.release_agent_lock()


def config(tmp_path, **values):
    return {"socket_path": str(tmp_path / "control" / "agent.sock"), **values}


def test_the_life_lock_lives_beside_the_socket_never_in_the_shared_storage(tmp_path):
    values = config(tmp_path, storage_root=str(tmp_path / "state"))
    assert agent_lock_path(values) == tmp_path / "control" / "agent.lock"


def test_a_second_holder_is_refused_until_the_first_one_ends(tmp_path):
    path = agent_lock_path(config(tmp_path))
    first = acquire_agent_lock(path)
    with pytest.raises(AgentError) as taken:
        acquire_agent_lock(path)
    assert (taken.value.code, taken.value.status) == ("agent_running", 409)
    first.close()  # The process ended (the kernel releases it even on a kill).
    acquire_agent_lock(path).close()


def test_holding_is_idempotent_in_one_process_and_blocks_any_other(tmp_path):
    values = config(tmp_path)
    storage.hold_agent_lock(values)
    storage.hold_agent_lock(values)  # The bootstrap holds it, then serve() asks again.
    with pytest.raises(AgentError, match="agent_running"):
        acquire_agent_lock(agent_lock_path(values))


def test_a_second_daemon_refuses_before_touching_the_socket_or_the_journal(tmp_path):
    values = config(tmp_path)
    other = acquire_agent_lock(agent_lock_path(values))  # The daemon of this node runs.
    calls = []
    service = SimpleNamespace(config=values, reconcile_interrupted=lambda: calls.append("reconcile"))
    try:
        with pytest.raises(AgentError, match="agent_running"):
            server.serve(service)
    finally:
        other.close()
    assert calls == [] and not Path(values["socket_path"]).exists()


def test_an_offline_command_that_writes_refuses_while_the_daemon_runs(tmp_path, monkeypatch, capsys):
    from deployment_agent import __main__ as cli

    path = agent_config(tmp_path)
    daemon = acquire_agent_lock(agent_lock_path(json.loads(path.read_text())))
    try:
        for command in (
            ["recover", "--offline", "00000000-0000-4000-8000-000000000000", "abort"],
            ["prune", "--offline", "--apply"],
        ):
            monkeypatch.setattr(sys, "argv", ["agent", "--config", str(path), *command])
            assert cli.main() == 1
            assert json.loads(capsys.readouterr().err.strip().splitlines()[-1]) == {"error": "agent_running"}
    finally:
        daemon.close()


def test_a_refused_start_has_its_own_exit_code_and_only_then(monkeypatch):
    taken = []
    monkeypatch.setattr(selfupdate, "release_start", lambda config: taken.append(config) or True)
    for code in ("agent_running", "agent_already_running", "deployment_busy"):
        assert server.refused_start({"agent_root": "/agent/code"}, AgentError(code, 409)) == 76
    assert server.refused_start({}, AgentError("migration_failed", 409)) is None
    assert len(taken) == 3  # A real failure keeps its count.


def volume(tmp_path, *, attempts, name="0.13.0-0123456789ab"):
    root = tmp_path / "code"
    (root / "versions" / name / "venv").mkdir(parents=True)
    (root / "state.json").write_text(json.dumps({"current": name, "version": "0.13.0"}))
    (root / "boot.json").write_text(json.dumps({"candidate": name, "attempts": attempts}))
    return root, name


def test_a_refused_start_takes_its_boot_count_back(tmp_path):
    root, name = volume(tmp_path, attempts=2)
    running = root / "versions" / name / "venv"
    assert selfupdate.release_start({"agent_root": str(root)}, prefix=running) is True
    assert json.loads((root / "boot.json").read_text()) == {"candidate": name, "attempts": 1}
    assert selfupdate.release_start({"agent_root": str(root)}, prefix=tmp_path / "image") is False  # The image's.


def test_the_inventory_says_when_the_entrypoint_fell_back_to_the_image(tmp_path, subtests):
    root, name = volume(tmp_path, attempts=3)
    values = {"agent_root": str(root)}
    with subtests.test(case="three starts that never served"):
        assert selfupdate.entry_fallback(values, prefix=tmp_path / "image") == name
    with subtests.test(case="the volume's agent itself runs"):
        assert selfupdate.entry_fallback(values, prefix=root / "versions" / name / "venv") is None
    with subtests.test(case="fewer starts"):
        (root / "boot.json").write_text(json.dumps({"candidate": name, "attempts": 2}))
        assert selfupdate.entry_fallback(values, prefix=tmp_path / "image") is None
    with subtests.test(case="the inventory"):
        service = bare_service(tmp_path)
        service.config.update({"agent_root": str(root)})
        service.drift_status = lambda state, max_age: (None, "2026-11-29T00:00:00+00:00")
        (root / "boot.json").write_text(json.dumps({"candidate": name, "attempts": 3}))
        assert service.inventory()["agent"]["fallback"] == name


def test_reconcile_waits_for_the_journal_lock_with_a_deadline(tmp_path):
    with storage.deployment_lock(tmp_path):
        with pytest.raises(AgentError, match="deployment_busy"):
            with storage.deployment_lock(tmp_path, timeout=0.6):
                pass
