"""The updates page asks for a newer agent only for a deployment protocol it does not run (#1145)."""

from skeleton.web.platform import updates
from skeleton.web.platform.updates_text import describe_problems
from skeleton_protocol.client import sanitize_cluster, sanitize_details


def card(version):
    return {"component_id": updates.CORE_COMPONENT, "steps": [{"version": version}]}


def test_a_documented_step_is_never_marked_by_its_line_for_an_agent_with_a_protocol(subtests):
    with subtests.test("agent with a protocol"):
        cards = updates.mark_agent_first([card("0.22.0"), card("0.19.9")], {"version": "0.18.0", "protocol": "1.0"})
        assert "agent_first" not in cards[0] and cards[1]["agent_first"]["to"] == "0.19.9"
    with subtests.test("agent before #1145"):
        (marked,) = updates.mark_agent_first([card("0.22.0")], {"version": "0.19.1"})
        assert marked["agent_first"] == {"from": "0.19.1", "to": "0.22.0", "self_update": False}


def test_a_fetched_release_asks_for_the_agent_only_when_its_protocol_is_not_run(monkeypatch, subtests):
    class Client:
        def inventory(self):
            return {"agent": {"version": "0.21.0"}}

    monkeypatch.setattr(updates, "agent_client", Client)
    release = {"kind": "release", "core": {"manifest": {"version": "0.22.0"}}}
    with subtests.test("runs it"):
        assert updates._agent_behind({**release, "agent": {"protocol": {"supported": True}}}) is None
    with subtests.test("does not run it"):
        artifact = {**release, "agent": {"protocol": {"supported": False, "required": "2.0"}}}
        assert updates._agent_behind(artifact) == {"version": "0.21.0"}
    with subtests.test("agent before #1145: its line"):
        assert updates._agent_behind(release) == {"version": "0.21.0"}


def test_a_newer_agent_of_the_same_major_is_an_optional_patch(subtests):
    def status(*rows):
        return {"releases": [{"component_id": updates.CORE_COMPONENT, "state": "available", **row} for row in rows]}

    agent = {"version": "0.21.0"}
    with subtests.test("patch"):
        offer = updates.agent_upgrade(status({"version": "0.21.2", "source_id": "official"}), agent)
        assert offer["patch"] is True and offer["security"] is False
    with subtests.test("recommended for security"):
        row = {"version": "0.22.0", "source_id": "official", "security": True}
        assert updates.agent_upgrade(status(row), agent)["security"] is True
    with subtests.test("another major"):
        assert updates.agent_upgrade(status({"version": "1.0.0", "source_id": "official"}), agent)["patch"] is False


def test_the_protocol_problem_names_both_protocols_and_the_node():
    (detail,) = sanitize_details(
        [
            {
                "code": "agent_protocol_unsupported",
                "component": "node-b",
                "required_protocol": "1.1",
                "supported": "1.0",
                "secret": "dropped",
            }
        ]
    )
    assert detail == {
        "code": "agent_protocol_unsupported",
        "component": "node-b",
        "required_protocol": "1.1",
        "supported": "1.0",
    }
    (problem,) = describe_problems([detail])
    assert all(value in str(problem["text"]) for value in ("1.1", "node-b", "1.0"))


def test_each_node_reports_its_protocol():
    cluster = sanitize_cluster(
        {
            "mode": "cluster",
            "nodes": [{"node_id": "a", "alive": True, "agent_version": "0.21.0", "agent_protocol": "1.0"}],
        }
    )
    assert cluster["nodes"][0]["agent_protocol"] == "1.0"
