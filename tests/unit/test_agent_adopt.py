"""What a new primary does with the window update a lost primary left on the bus (#1001).

The decisions only; the same paths against PostgreSQL, with a real follower converging, are in
``tests/integration/test_agent_rollout.py``.
"""

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import rollout  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402

pytestmark = pytest.mark.posix
APPLIED = [["sk_flows", "0009_submission_definition_version"]]


class Coordinator:
    is_primary = True
    epoch = 2
    problem = None

    def __init__(self, row, *, cluster="old", migrating=False):
        self.row, self.cluster, self.migrating, self.phases = row, cluster, migrating, []

    def last_rollout(self):
        return self.row

    def cluster_release(self):
        return {"release": self.cluster, "release_digest": "d"} if self.cluster else None

    def migration_running(self):
        return self.migrating

    def set_rollout_phase(self, operation_id, phase):
        self.phases.append((operation_id, phase))


def row(phase="drain", **fields):
    return {
        "operation_id": "op-1",
        "epoch": 1,
        "mode": "window",
        "phase": phase,
        "release": "new",
        "base_applied": APPLIED,
        **fields,
    }


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    result.backend.probe = lambda release: {"applied": APPLIED}
    return result


def adopt(service, coordinator):
    service.coordinator = coordinator
    return rollout.adopt(service), coordinator


def test_each_unsettled_rollout_is_settled_or_waits_as_it_should(service, subtests):
    cases = {
        "the migrations rolled back: every node back": (row(), {}, "back", None),
        "nothing stopped yet": (row("prepare"), {}, "done", None),
        "committed: the cluster runs the new release": (row("cutover"), {"cluster": "new"}, "done", None),
        "the lost primary was aborting": (row("abort", base_applied=None), {}, "back", None),
        "the database changed": (row(base_applied=[]), {}, None, "previous_primary_holds_operation"),
        "a rollout of an older agent (no base)": (row(base_applied=None), {}, None, "previous_primary_holds_operation"),
        "a migration still runs": (row(), {"migrating": True}, None, "migration_in_progress"),
    }
    for case, (unsettled, options, outcome, problem) in cases.items():
        with subtests.test(case=case):
            result, coordinator = adopt(service, Coordinator(unsettled, **options))
            assert (result, coordinator.problem) == (outcome, problem)
            assert coordinator.phases == ([("op-1", "done")] if outcome else [])


def test_nothing_to_adopt(service, subtests):
    cases = {
        "no rollout at all": None,
        "settled already": row("done"),
        "a rolling update (old and new serve the same database)": row(mode="rolling"),
        "this primary's own epoch": row(epoch=2),
    }
    for case, last in cases.items():
        with subtests.test(case=case):
            result, coordinator = adopt(service, Coordinator(last))
            assert result is None and coordinator.phases == [] and coordinator.problem is None


def test_an_operation_of_this_nodes_own_journal_is_left_to_its_own_rollback(service, tmp_path):
    from tests.unit.agent_helpers import journal_operation

    operation = journal_operation(service, tmp_path, state="interrupted", stage="interrupted")
    result, coordinator = adopt(service, Coordinator(row(operation_id=operation["id"])))
    assert result is None and coordinator.phases == []  # rollback_interrupted has its journal and backup.


def test_a_follower_is_never_the_one_to_adopt(service):
    coordinator = Coordinator(row())
    coordinator.is_primary = False
    assert adopt(service, coordinator) == (None, coordinator) and coordinator.phases == []
