"""The agent's update advice (#1242) and the agent it installs before any plan (#1241)."""

import json
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import advice, catalogue, selfupdate  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation  # noqa: E402

pytestmark = pytest.mark.posix

CORE = "django-skeleton"
STEP = {"version": "0.23.0", "source_id": "official", "apps": [], "apps_all": [], "skipped_versions": []}
PATHS = [{"component_id": CORE, "installed": "0.22.0", "latest": "0.23.0", "steps": [STEP], "targets": []}]


@pytest.fixture
def service(tmp_path):
    return bare_service(tmp_path)


@pytest.fixture
def status(monkeypatch):
    """The catalogue's answer the advice reads; the tests change it per case."""
    value = {"paths": PATHS, "releases": [], "agents": [], "sources": [{"id": "official", "error_code": None}]}
    calls = []

    def update_status(service):
        calls.append(1)
        return json.loads(json.dumps(value))

    monkeypatch.setattr(catalogue, "update_status", update_status)
    monkeypatch.setattr(selfupdate, "agent_version", lambda: "1.2.0")
    return {"value": value, "calls": calls}


def actions(result):
    return [row["action"] for row in result["actions"]]


def test_an_idle_installation_is_advised_to_prepare_with_the_agents_paths(service, status):
    result = advice.compute(service)
    assert (result["format"], result["state"], result["agent_first"]) == (1, "idle", None)
    assert result["paths"] == PATHS
    assert actions(result) == ["prepare", "check_sources", "upload_package"]
    assert set(result["agent"]) == {"version", "protocol", "self_update"}
    assert all(set(row["requires"]) <= set(advice.REQUIREMENTS) for row in result["actions"])
    assert {row["action"] for row in result["actions"]} <= set(advice.ACTIONS)


def test_a_newer_agent_of_the_same_major_comes_first(service, status, subtests):
    status["value"]["agents"] = [
        {"version": "2.0.0", "source_id": "official", "patch": False, "security": False},  # A new major: never offered.
        {"version": "1.3.0", "source_id": "official", "patch": True, "security": True},
    ]
    with subtests.test("with agent_root"):
        service.config["agent_root"] = str(service.store.root / "agent")
        result = advice.compute(service)
        assert result["state"] == "agent_first"
        assert result["agent_first"] == {
            "version": "1.3.0",
            "source_id": "official",
            "package": "agent",
            "security": True,
        }
        assert actions(result)[:2] == ["update_agent", "prepare"]
        assert result["actions"][0]["requires"] == ["recent_authentication", "self_update"]
    with subtests.test("agent of the image only: told, and the plan goes on with this one"):
        service.config.pop("agent_root")
        result = advice.compute(service)
        assert result["state"] == "idle" and result["agent_first"]["version"] == "1.3.0"
        assert result["actions"][0]["requires"] == ["recent_authentication", "image_update"]
    with subtests.test("nothing newer"):
        status["value"]["agents"] = [{"version": "2.0.0", "source_id": "official", "patch": False}]
        assert advice.compute(service)["agent_first"] is None


def test_a_transition_agent_takes_the_one_in_the_newest_release_package(service, status, monkeypatch):
    # #1209: the 0.21 transition agent refused the 0.22 wheels; the 0.22 release package carries the right one.
    monkeypatch.setattr(selfupdate, "agent_version", lambda: "0.21.0")
    service.config["agent_root"] = str(service.store.root / "agent")
    status["value"]["releases"] = [
        {"component_id": CORE, "version": "0.22.0", "source_id": "official", "state": "available"},
        {"component_id": CORE, "version": "0.21.1", "source_id": "official", "state": "available"},
        {"component_id": CORE, "version": "0.23.0", "source_id": "official", "state": "incompatible"},
        {"component_id": "acme", "version": "9.0.0", "source_id": "official", "state": "available"},
    ]
    result = advice.compute(service)
    assert result["state"] == "agent_first"
    assert result["agent_first"] == {
        "version": "0.22.0",
        "source_id": "official",
        "package": "release",
        "security": False,
    }


def test_the_paths_of_the_incidents_come_as_the_catalogue_computed_them(service, status):
    # #1125: one direct step over lines without compatible apps; #1210: the suite moves with its members.
    status["value"]["paths"] = [
        {
            "component_id": CORE,
            "installed": "0.16.0",
            "latest": "0.19.0",
            "steps": [
                {
                    "version": "0.19.0",
                    "source_id": "official",
                    "skipped_versions": ["0.17.0", "0.18.0"],
                    "apps": [
                        {"component_id": "acme", "version": "1.1.0", "action": "update", "kind": "suite"},
                        {"component_id": "acme_a", "version": "1.1.0", "action": "update", "kind": "app"},
                    ],
                }
            ],
            "targets": [],
        },
        {"component_id": "acme_b", "installed": "1.0.0", "steps": [], "blocked": "apps_incompatible"},
    ]
    result = advice.compute(service)
    assert result["paths"] == status["value"]["paths"]
    assert {"component_id": "acme_b", "code": "apps_incompatible"} in result["blocks"]


def test_a_pending_operation_leaves_recovery_as_the_only_action(service, status, tmp_path, subtests):
    status["value"]["agents"] = [{"version": "1.3.0", "source_id": "official", "patch": True}]
    service.config["agent_root"] = str(service.store.root / "agent")
    with subtests.test("interrupted"):
        operation = journal_operation(service, tmp_path, state="interrupted")
        result = advice.compute(service)
        assert (result["state"], result["agent_first"]) == ("needs_recovery", None)
        assert result["actions"] == [
            {"action": "recover", "operation_id": operation["id"], "requires": ["recent_authentication"]}
        ]
        service.store.put("operations", operation["id"], {**operation, "state": "failed"})
    with subtests.test("gate closed after a failure: that operation is the one to recover"):
        Path(service.config["maintenance_marker"]).write_text("{}")
        result = advice.compute(service)
        assert result["state"] == "needs_recovery"
        assert result["actions"] == [
            {"action": "recover", "operation_id": operation["id"], "requires": ["recent_authentication"]}
        ]
        Path(service.config["maintenance_marker"]).unlink()


def test_a_closed_gate_without_an_operation_sends_to_the_rescue_console(service, status):
    Path(service.config["maintenance_marker"]).write_text("{}")
    result = advice.compute(service)
    assert result["actions"] == [
        {"action": "recover", "operation_id": None, "requires": ["recent_authentication", "rescue_console"]}
    ]


def test_an_operation_or_a_preparation_in_flight_is_busy_and_offers_nothing(service, status, tmp_path, subtests):
    status["value"]["agents"] = [{"version": "1.3.0", "source_id": "official", "patch": True}]
    service.config["agent_root"] = str(service.store.root / "agent")
    with subtests.test("running"):
        operation = journal_operation(service, tmp_path, state="running")
        result = advice.compute(service)
        assert (result["state"], result["agent_first"], result["actions"]) == ("busy", None, [])
        service.store.put("operations", operation["id"], {**operation, "state": "succeeded"})
    with subtests.test("preparing"):
        service.store.put("plans", "11111111-1111-4111-8111-111111111111", {"state": "preparing"})
        assert advice.compute(service)["state"] == "busy"


def test_an_unreadable_catalogue_is_a_block_never_a_failure(service, status, monkeypatch):
    def broken(service):
        raise AgentError("catalogue_unavailable", 503)

    monkeypatch.setattr(catalogue, "update_status", broken)
    result = advice.compute(service)
    assert result["paths"] == [] and result["agent_first"] is None
    assert {"source_id": None, "code": "catalogue_unavailable"} in result["blocks"]
    assert actions(result) == ["check_sources", "upload_package"]


def test_the_advice_is_kept_until_what_it_depends_on_changes(service, status):
    first = advice.advice(service)
    assert advice.advice(service) == first and len(status["calls"]) == 1
    Path(service.config["maintenance_marker"]).write_text("{}")
    assert advice.advice(service)["state"] == "needs_recovery" and len(status["calls"]) == 2
    first["paths"].clear()  # A caller changing its copy never changes the cache.
    Path(service.config["maintenance_marker"]).unlink()
    assert advice.advice(service)["paths"] == PATHS
