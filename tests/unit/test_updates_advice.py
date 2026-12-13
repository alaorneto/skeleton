"""The screen keeps only the advice shape it knows (#1242): anything else is unavailable or dropped."""

from skeleton.web.platform import updates
from skeleton.web.platform.updates_advice import agent_first_mark, agent_upgrade_offer, read_advice, sanitize

GOOD = {
    "format": 1,
    "state": "agent_first",
    "operation_id": None,
    "agent": {"version": "1.2.0", "protocol": "1.0", "self_update": True},
    "agent_first": {"version": "1.3.0", "source_id": "official", "package": "agent", "security": True},
    "paths": [],
    "blocks": [{"component_id": "acme", "code": "apps_incompatible"}],
    "actions": [
        {"action": "update_agent", "version": "1.3.0", "requires": ["recent_authentication", "self_update"]},
        {"action": "prepare", "requires": ["recent_authentication"]},
    ],
}


def test_a_known_advice_is_kept_in_its_closed_shape():
    advice = sanitize(GOOD)
    assert advice["state"] == "agent_first" and advice["agent_first"]["security"] is True
    assert [row["action"] for row in advice["actions"]] == ["update_agent", "prepare"]
    assert advice["blocks"] == [{"code": "apps_incompatible", "component_id": "acme", "source_id": None}]
    assert agent_first_mark(advice) == {"from": "1.2.0", "to": "1.3.0", "self_update": True}
    assert agent_upgrade_offer(advice)["version"] == "1.3.0"


def test_an_advice_out_of_shape_is_unavailable(subtests):
    for name, value in (
        ("not a dict", ["advice"]),
        ("another format", {**GOOD, "format": 2}),
        ("unknown state", {**GOOD, "state": "maybe"}),
        ("no agent", {**GOOD, "agent": None}),
        ("paths not a list", {**GOOD, "paths": {}}),
    ):
        with subtests.test(name):
            assert sanitize(value) is None


def test_unknown_actions_and_malformed_items_are_never_drawn(subtests):
    with subtests.test("unknown action"):
        advice = sanitize({**GOOD, "actions": [{"action": "format_disk", "requires": []}]})
        assert advice["actions"] == []
    with subtests.test("unknown requirement"):
        advice = sanitize({**GOOD, "actions": [{"action": "prepare", "requires": ["root_password"]}]})
        assert advice["actions"] == []
    with subtests.test("agent to install with a bad version or package"):
        for first in ({**GOOD["agent_first"], "version": "x"}, {**GOOD["agent_first"], "package": "image"}):
            assert sanitize({**GOOD, "agent_first": first})["agent_first"] is None
    with subtests.test("a block code that is not a code"):
        assert sanitize({**GOOD, "blocks": [{"code": "<b>no</b>"}]})["blocks"] == []
    with subtests.test("a recovery operation id that is not a UUID"):
        rows = [{"action": "recover", "operation_id": "../x", "requires": ["recent_authentication"]}]
        assert sanitize({**GOOD, "actions": rows})["actions"][0]["operation_id"] is None


def test_an_agent_without_advice_or_down_gives_none(monkeypatch, subtests):
    class Old:
        def advice(self):
            from skeleton.system.deployment_client import AgentError

            raise AgentError("not_found", 404)

    class Down:
        def advice(self):
            raise OSError("down")

    for name, client in (("not_found", Old), ("down", Down), ("no method", object)):
        with subtests.test(name):
            monkeypatch.setattr(updates, "agent_client", client)
            assert read_advice() is None
