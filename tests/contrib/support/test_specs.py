"""Declarations of the support tickets without the database (#1285): queues and the two flows."""

from skeleton.contrib.support import flows
from skeleton.contrib.support.queues import PLATFORM_QUEUE, QueueSpec, get_queue, queue_problems


def test_queue_declarations_are_validated(subtests):
    valid = QueueSpec(
        key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="TI", categories=(("rede", "Rede"),)
    )
    assert queue_problems(valid) == []
    cases = {
        "not a spec": object(),
        "key outside the owner": QueueSpec(key="other.it", owner_app="acme_desk", label="TI", prefix="TI"),
        "key format": QueueSpec(key="Acme.It", owner_app="Acme", label="TI", prefix="TI"),
        "prefix": QueueSpec(key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="ti"),
        "platform audience of another app": QueueSpec(
            key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="TI", audience="platform"
        ),
        "unknown audience": QueueSpec(key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="TI", audience="x"),
        "no label": QueueSpec(key="acme_desk.it", owner_app="acme_desk", label="", prefix="TI"),
        "category id": QueueSpec(
            key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="TI", categories=(("Rede X", "Rede"),)
        ),
        "duplicate category": QueueSpec(
            key="acme_desk.it", owner_app="acme_desk", label="TI", prefix="TI", categories=(("a", "A"), ("a", "B"))
        ),
    }
    for name, spec in cases.items():
        with subtests.test(name):
            assert queue_problems(spec)


def test_the_platform_queue_and_its_numbering():
    queue = get_queue(PLATFORM_QUEUE)
    assert queue.is_platform and queue.prefix == "CH"
    assert queue.sequence_key == "skeleton_support.q.skeleton_support.platform"


def test_both_flows_wait_on_the_same_signals():
    for spec in (flows.PLATFORM_TICKET_FLOW, flows.ORGANIZATION_TICKET_FLOW):
        assert spec.start_action == "read" and spec.number_sequence in ("", None)
        waits = {step.key: step for step in spec.steps if getattr(step, "signal", "")}
        assert {step.signal for step in waits.values()} == {
            flows.SIGNAL_AGENT,
            flows.SIGNAL_REQUESTER,
            flows.SIGNAL_RESOLUTION,
        }
    assert flows.flow_key_for(True) == flows.PLATFORM_TICKET and flows.flow_key_for(False) == flows.ORGANIZATION_TICKET
