"""The agent's diagnostics (#1233): one injected problem per check, each with its remedy; codes and numbers only."""

import json
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import diagnostics  # noqa: E402
from deployment_agent.storage import AgentError, atomic_json  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation  # noqa: E402

pytestmark = pytest.mark.posix


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    Path(result.config["releases_root"]).mkdir()
    os.chmod(result.store.root, 0o700)
    control = tmp_path / "control-state"
    for name in ("web", "worker", "scheduler"):
        (control / name).mkdir(parents=True)
        (control / name / "state.json").write_text(json.dumps({"state": "running", "release": str(result.source)}))
    result.config["service_control"] = {"control_root": str(tmp_path / "control"), "state_root": str(control)}
    result.config["drift_check_interval"] = 0  # Hash now: the tests read the result at once.
    return result


def checks(service):
    return {row["check"]: row for row in diagnostics.run(service)["checks"]}


def test_a_healthy_installation_has_every_check_ok_and_nothing_but_codes_and_numbers(service):
    result = diagnostics.run(service)
    names = [row["check"] for row in result["checks"]]
    assert sorted(names) == sorted(name for name, _check, _deadline in diagnostics.CHECKS)
    assert {row["severity"] for row in result["checks"]} == {"ok"}, result
    for row in result["checks"]:
        assert set(row) == {"check", "code", "severity", "remedy", "data"}
        assert row["remedy"] in diagnostics.REMEDIES
        assert all(type(value) is int for value in row["data"].values())
    assert str(service.store.root) not in json.dumps(result)


def test_each_injected_problem_names_its_remedy(service, tmp_path, monkeypatch, subtests):
    with subtests.test("little disk space"):
        service.config["minimum_free_bytes"] = 2**60
        row = checks(service)["disk_space"]
        assert (row["code"], row["severity"], row["remedy"]) == ("low_disk_space", "error", "prune")
        service.config["minimum_free_bytes"] = 0
    with subtests.test("storage open to others"):
        os.chmod(service.store.root, 0o755)
        row = checks(service)["permissions"]
        assert (row["code"], row["remedy"]) == ("private_files_exposed", "infrastructure")
        os.chmod(service.store.root, 0o700)
    with subtests.test("pointer elsewhere"):
        source = service.backend.active()
        service.backend.active = lambda: tmp_path / "elsewhere"
        found = checks(service)
        assert (found["active_pointer"]["code"], found["active_pointer"]["remedy"]) == (
            "active_pointer_conflict",
            "rescue_console",
        )
        service.backend.active = lambda: source
    with subtests.test("changed files in the active release"):
        (service.source / "approved.txt").write_text("tampered")
        row = checks(service)["release_drift"]
        assert (row["code"], row["remedy"]) == ("local_file_drift", "repair_release")
        (service.source / "approved.txt").write_text("before")
    with subtests.test("a marker no operation can lift"):
        Path(service.config["maintenance_marker"]).write_text("{}")
        row = checks(service)["maintenance"]
        assert (row["code"], row["severity"], row["remedy"]) == (
            "maintenance_without_operation",
            "error",
            "rescue_console",
        )
        Path(service.config["maintenance_marker"]).unlink()
    with subtests.test("a file set aside"):
        (service.store.root / "operations" / "torn.json").write_text("{")
        service.store.operations()
        row = checks(service)["quarantine"]
        assert (row["code"], row["data"]["count"]) == ("state_quarantined", 1)
    with subtests.test("a preparation long stuck"):
        atomic_json(
            service.store.root / "plans" / "0f8fad5b-d9cb-469f-a165-70867728950e.json",
            {"state": "preparing", "created_at": "2020-01-01T00:00:00+00:00"},
        )
        row = checks(service)["preparation"]
        assert (row["code"], row["remedy"]) == ("preparation_stuck", "cancel_preparation")
        (service.store.root / "plans" / "0f8fad5b-d9cb-469f-a165-70867728950e.json").unlink()
    with subtests.test("a failed service"):
        state = Path(service.config["service_control"]["state_root"]) / "web" / "state.json"
        state.write_text(json.dumps({"state": "failed", "release": ""}))
        row = checks(service)["services"]
        assert (row["code"], row["remedy"]) == ("services_failed", "restart_services")
        state.write_text(json.dumps({"state": "running", "release": ""}))
    with subtests.test("a client older than the server"):

        def refused(release):
            raise AgentError("backup_client_older_than_server", 409)

        service.backend.database_checks = refused
        row = checks(service)["database"]
        assert (row["code"], row["remedy"]) == ("backup_client_older_than_server", "infrastructure")
        service.backend.database_checks = lambda release, *args, **kwargs: {"warnings": []}
    with subtests.test("an unavailable source"):
        atomic_json(service.store.root / "catalogue-status.json", {"sources": [{"id": "x", "state": "unavailable"}]})
        row = checks(service)["sources"]
        assert (row["code"], row["remedy"]) == ("sources_unavailable", "sources")
    with subtests.test("the image's agent after a failed version"):
        from deployment_agent import selfupdate

        monkeypatch.setattr(selfupdate, "entry_fallback", lambda config: "1.0.0-aaaaaaaaaaaa")
        row = checks(service)["agent"]
        assert (row["code"], row["remedy"]) == ("agent_fallback", "agent_update")
    with subtests.test("an environment the agent refused"):
        service.config["runtime_env_file"] = str(tmp_path / "private" / "runtime.env")
        (tmp_path / "private").mkdir()
        (tmp_path / "private" / "config-reconcile.json").write_text(
            json.dumps({"error": "missing_bootstrap_variable", "changed": [], "kept": []})
        )
        row = checks(service)["environment"]
        assert (row["code"], row["remedy"]) == ("environment_refused", "infrastructure")


def test_a_failing_or_slow_check_never_hides_the_others(service):
    def broken(service):
        raise RuntimeError("/secret/path password=x")

    def slow(service):
        time.sleep(5)
        return diagnostics._result()

    def leaky(service):
        return {"code": "ok", "severity": "ok", "remedy": "none", "data": {"path": "/srv/x", "count": 2}}

    result = diagnostics.run(
        service,
        [
            ("broken", broken, 1.0),
            ("slow", slow, 0.2),
            ("leaky", leaky, 1.0),
            ("disk_space", diagnostics.disk_space, 2.0),
        ],
    )
    rows = {row["check"]: row for row in result["checks"]}
    assert (rows["broken"]["code"], rows["broken"]["severity"]) == ("check_failed", "error")
    assert rows["slow"]["code"] == "check_timeout" and rows["disk_space"]["severity"] == "ok"
    assert rows["leaky"]["data"] == {"count": 2}
    assert "secret" not in json.dumps(result) and "/srv" not in json.dumps(result)
    assert [row["severity"] for row in result["checks"]][:2] == ["error", "error"]  # The problems first.


def test_a_pending_operation_turns_the_marker_into_a_note(service, tmp_path):
    journal_operation(service, tmp_path, state="failed", stage="failed", error="migration_failed")
    Path(service.config["maintenance_marker"]).write_text("{}")
    row = checks(service)["maintenance"]
    assert (row["code"], row["severity"]) == ("maintenance_on", "warning")
