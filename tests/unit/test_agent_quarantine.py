"""An unreadable state file never keeps the agent down (#1235).

Listings of ``operations/`` and ``plans/`` move an unreadable file to ``quarantine/`` and go on;
reading one record by its id still fails closed; the maintenance marker stays, and the console
offers the actions of an active state conflict when the operation that wrote it was set aside.
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import recovery  # noqa: E402
from deployment_agent.storage import QUARANTINE, AgentError, atomic_json  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402

pytestmark = pytest.mark.posix
GOOD = "11111111-2222-4333-8444-555555555555"
BAD = "22222222-3333-4444-8555-666666666666"
PLAN = "33333333-4444-4555-8666-777777777777"


@pytest.fixture
def service(tmp_path):
    service = bare_service(tmp_path)
    service.drift_status = lambda state, max_age: (None, "2026-12-12T00:00:00+00:00")
    return service


def operation(operation_id, state="succeeded"):
    return {
        "id": operation_id,
        "operation": operation_id,
        "action": "install",
        "state": state,
        "stage": "done",
        "created_at": "2026-12-12T00:00:00+00:00",
        "updated_at": "2026-12-12T00:00:00+00:00",
        "events": [],
    }


def truncated(service, collection, key):
    path = service.store.path(collection, key)
    path.write_bytes(b'{"id": "' + key.encode() + b'", "state": "runn')
    return path


def quarantine_files(service):
    directory = service.store.root / QUARANTINE
    return sorted(path.name for path in directory.iterdir() if path.name != "index.json") if directory.is_dir() else []


def test_a_truncated_operation_no_longer_stops_the_start(service):
    """Regression: the start read the journal and raised ``invalid_state``, restarting the agent in a loop."""
    service.store.put("operations", GOOD, operation(GOOD))
    bad = truncated(service, "operations", BAD)
    service.reconcile_interrupted()  # What the daemon runs first at every start.
    inventory = service.inventory()
    assert [row["id"] for row in inventory["operations"]] == [GOOD]
    assert not bad.exists()
    assert len(quarantine_files(service)) == 1
    assert inventory["quarantine"]["count"] == 1
    entry = service.store.quarantined()[0]
    assert (entry["collection"], entry["record"], entry["reason"]) == ("operations", BAD, "unreadable")
    assert service.store.operation_states() == {GOOD: "succeeded"}


def test_a_truncated_plan_is_set_aside_and_the_others_listed(service):
    atomic_json(service.store.path("plans", GOOD), {"state": "ready"})
    truncated(service, "plans", PLAN)
    assert [plan_id for plan_id, _, _ in service.store.plans()] == [GOOD]
    assert [entry["collection"] for entry in service.store.quarantined()] == ["plans"]


def test_a_record_read_by_its_id_still_fails_closed(service):
    truncated(service, "operations", BAD)
    with pytest.raises(AgentError) as raised:
        service.store.get("operations", BAD)
    assert (raised.value.code, raised.value.status) == ("invalid_state", 409)


def test_content_without_the_fields_of_a_listing_is_set_aside(service):
    service.store.put("operations", BAD, {"id": BAD})  # JSON, but no state nor creation date.
    assert service.store.operations() == []
    assert service.store.quarantined()[0]["reason"] == "unexpected_content"


def test_readable_files_never_go_to_the_quarantine(service, subtests):
    service.store.put("operations", GOOD, operation(GOOD, "failed"))
    atomic_json(service.store.path("plans", PLAN), {"state": "ready"})
    with subtests.test(case="listings"):
        service.store.operations()
        service.store.operations(limit=1)
        service.store.plans()
        service.store.operation_states()
        service.reconcile_interrupted()
    with subtests.test(case="nothing moved"):
        assert quarantine_files(service) == []
        assert service.store.path("operations", GOOD).exists() and service.store.path("plans", PLAN).exists()
        assert "quarantine" not in service.inventory()


def test_each_file_set_aside_gets_a_name_of_its_own(service):
    for _ in range(3):
        truncated(service, "operations", BAD)
        service.store.operations()
    assert len(quarantine_files(service)) == 3
    assert len(service.store.quarantined()) == 3


def test_the_quarantine_keeps_the_maintenance_marker(service):
    marker = Path(service.config["maintenance_marker"])
    atomic_json(marker, {"stage": "migrated"}, 0o644)
    truncated(service, "operations", BAD)
    service.reconcile_interrupted()
    assert json.loads(marker.read_text()) == {"stage": "migrated"}
    assert recovery.pending_operation(service, service.state()) is None
    assert recovery.unreadable_operation(service) is True


def test_a_marker_whose_operation_was_set_aside_is_left_by_checking_again(service):
    """The console's "conferir de novo" (#1231) ends the maintenance when the active release agrees."""
    marker = Path(service.config["maintenance_marker"])
    atomic_json(marker, {"stage": "migrated"}, 0o644)
    truncated(service, "operations", BAD)
    service.store.operations()
    assert recovery.recheck_active(service) == {"state": "cleared"}
    assert not marker.exists()


def test_a_marker_without_a_quarantined_operation_is_not_left_that_way(service):
    marker = Path(service.config["maintenance_marker"])
    atomic_json(marker, {"stage": "migrated"}, 0o644)
    with pytest.raises(AgentError) as raised:
        recovery.recheck_active(service)
    assert raised.value.code == "no_active_state_conflict"
    assert marker.exists()


def test_an_older_quarantine_does_not_open_a_newer_marker(service):
    truncated(service, "operations", BAD)
    service.store.operations()
    index = service.store.root / QUARANTINE / "index.json"
    entries = json.loads(index.read_text())
    entries[0]["at"] = "2020-01-01T00:00:00+00:00"
    index.write_text(json.dumps(entries))
    atomic_json(Path(service.config["maintenance_marker"]), {"stage": "migrated"}, 0o644)
    assert recovery.unreadable_operation(service) is False
    assert "quarantine" not in service.inventory()  # Older than the notice window.
