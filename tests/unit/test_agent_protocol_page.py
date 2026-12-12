"""The updates page asks for a newer agent only for a deployment protocol it does not run (#1145)."""

from skeleton.web.platform import updates
from skeleton.web.platform.updates_text import describe_problems
from skeleton_protocol.client import sanitize_cluster, sanitize_details


def card(version):
    return {"component_id": updates.CORE_COMPONENT, "steps": [{"version": version}]}


def test_a_documented_step_is_never_marked_by_its_line_for_an_agent_with_a_protocol(subtests):
    with subtests.test("agent with a protocol"):
        (documented,) = updates.mark_agent_first([card("1.1.0")], {"version": "1.0.0", "protocol": "1.0"})
        (older,) = updates.mark_agent_first([card("0.19.9")], {"version": "0.18.0", "protocol": "1.0"})
        assert "agent_first" not in documented and older["agent_first"]["to"] == "0.19.9"
    with subtests.test("transition agent (#1209): replaced by each core line of major 0"):
        (marked,) = updates.mark_agent_first([card("0.22.0")], {"version": "0.21.0", "protocol": "1.0"})
        assert marked["agent_first"] == {"from": "0.21.0", "to": "0.22.0", "self_update": False}
        (patch,) = updates.mark_agent_first([card("0.21.1")], {"version": "0.21.0", "protocol": "1.0"})
        assert "agent_first" not in patch  # Same line: the fetched package decides (_agent_behind).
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
    with subtests.test("a newer transition agent comes first (#1209)"):
        offer = {"version": "0.22.0", "update_required": True, "protocol": {"supported": True, "required": "1.0"}}
        assert updates._agent_behind({**release, "agent": offer}) == {"version": "0.21.0"}
    with subtests.test("not newer"):
        offer = {"version": "0.22.0", "update_required": False, "protocol": {"supported": True, "required": "1.0"}}
        assert updates._agent_behind({**release, "agent": offer}) is None
    with subtests.test("an agent of its own major stays an optional patch"):
        offer = {"version": "1.0.1", "update_required": True, "protocol": {"supported": True, "required": "1.0"}}
        assert updates._agent_behind({**release, "agent": offer}) is None


def test_a_transition_agent_first_shows_no_protocol_problem(monkeypatch, rf):
    """#1209: the page names the agent version the release brings, not a protocol it already runs."""
    captured = {}

    def render(request, template, context):
        captured.update(template=template, **context)
        return context

    monkeypatch.setattr(updates, "render", render)
    monkeypatch.setattr(updates, "_context", lambda area, **values: values)
    offer = {
        "version": "0.22.0",
        "update_required": True,
        "protocol": {"supported": True, "required": "1.0", "agent": "1.0"},
    }
    artifact = {"kind": "release", "digest": "d" * 64, "agent": offer}
    updates._agent_first(rf.post("/"), artifact, {"version": "0.21.0", "self_update": False})
    assert captured["template"].endswith("agent-first.html") and captured["protocol"] == {}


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


def agent_row(version, protocol, *, patch=False, security=False, source_id="official"):
    return {"version": version, "protocol": protocol, "patch": patch, "security": security, "source_id": source_id}


def test_the_agent_index_rows_keep_a_closed_shape_newest_first():
    status = {
        "agents": [
            agent_row("1.0.1", "1.0", patch=True),
            "nope",
            agent_row("not a version", "1.0"),
            agent_row("1.2.0", "1.2", patch=True, security=True),
            {**agent_row("2.0.0", "2.0"), "secret": "dropped"},
            agent_row("1.3.0", ""),
        ]
    }
    rows = updates.agent_rows(status)
    assert [row["version"] for row in rows] == ["2.0.0", "1.2.0", "1.0.1"]
    assert set(rows[0]) == {"version", "source_id", "protocol", "patch", "security", "parsed"}
    assert updates.agent_rows(None) == [] and updates.agent_rows({"agents": "x"}) == []


def test_an_agent_with_its_own_packages_is_offered_only_a_patch_of_its_major(subtests):
    agent = {"version": "1.0.0", "protocol": "1.0", "self_update": True}
    with subtests.test("newest patch"):
        status = {"agents": [agent_row("2.0.0", "2.0"), agent_row("1.0.2", "1.0", patch=True, security=True)]}
        assert updates.agent_upgrade(status, agent) == {
            "version": "1.0.2",
            "source_id": "official",
            "self_update": True,
            "patch": True,
            "security": True,
            "package": True,
        }
    with subtests.test("a new major waits for a core that needs it"):
        assert updates.agent_upgrade({"agents": [agent_row("2.0.0", "2.0")]}, agent) is None
    with subtests.test("a transition agent without a package: the newest core release (#1209)"):
        status = {
            "agents": [],
            "releases": [
                {
                    "component_id": updates.CORE_COMPONENT,
                    "state": "available",
                    "version": "0.22.1",
                    "source_id": "official",
                }
            ],
        }
        offer = updates.agent_upgrade(status, {"version": "0.21.0", "protocol": "1.0", "self_update": True})
        assert (offer["version"], offer["patch"]) == ("0.22.1", True) and "package" not in offer
        assert updates.agent_upgrade(status, agent) is None  # An agent 1.x is never offered a core release.


def test_a_new_major_of_the_agent_is_picked_only_for_the_protocol_a_release_needs(monkeypatch, subtests):
    status = {"agents": [agent_row("2.1.0", "2.1"), agent_row("2.0.3", "2.0"), agent_row("1.0.4", "1.0", patch=True)]}

    class Client:
        def update_status(self):
            return status

    monkeypatch.setattr(updates, "agent_client", Client)
    for required, expected in {"2.0": "2.1.0", "2.1": "2.1.0", "1.0": "1.0.4", "2.2": None, "3.0": None}.items():
        with subtests.test(required):
            row = updates.agent_package_for(required)
            assert (row and row["version"]) == expected

    class Down:
        def update_status(self):
            raise OSError("down")

    monkeypatch.setattr(updates, "agent_client", Down)
    assert updates.agent_package_for("2.0") is None
