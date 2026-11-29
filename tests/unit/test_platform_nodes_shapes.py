"""The closed shapes behind /platform/nodes/ (#939): services, problem and the age of the signal."""

from skeleton.system.deployment_client import sanitize_cluster, sanitize_services

DIGEST = "b" * 64


def test_services_keep_only_known_names_and_states():
    raw = {
        "web": {"state": "running", "release": "gen-3", "pid": 12},
        "worker": {"state": "exploded", "release": "gen-3"},
        "scheduler": {"state": "stopped", "release": "/releases/gen-3"},
        "shell": {"state": "running"},
    }
    assert sanitize_services(raw) == {
        "web": {"state": "running", "release": "gen-3"},
        "scheduler": {"state": "stopped", "release": ""},
    }
    assert sanitize_services("web") == {} and sanitize_services(None) == {}


def test_a_node_keeps_a_closed_problem_and_drops_anything_else():
    def node(**extra):
        cluster = sanitize_cluster({"mode": "cluster", "nodes": [{"node_id": "n1", "alive": True, **extra}]})
        return cluster["nodes"][0]

    assert node(problem="artifact_source_unreachable", problem_target=DIGEST)["problem_target"] == DIGEST
    assert node(problem="agent_update_failed")["problem"] == "agent_update_failed"
    assert "problem_target" not in node(problem="agent_update_failed", problem_target="short")
    assert "problem" not in node(problem="Not A Code!")
    assert node(heartbeat_age_s=12.5)["heartbeat_age_s"] == 12.5
    assert "heartbeat_age_s" not in node(heartbeat_age_s="12")
    assert node(services={"web": {"state": "weird"}})["services"] == {}


def test_the_age_of_the_last_signal_reads_as_a_short_sentence():
    from skeleton.web.platform.nodes_views import signal_age

    assert signal_age(2.4) == "há 2 s"
    assert signal_age(90) == "há 1 min 30 s"
    assert signal_age(120) == "há 2 min"
    assert signal_age(3600 + 300) == "há 1 h 5 min"
    assert signal_age(7200) == "há 2 h"
    for unknown in (None, True, "10", -1):
        assert signal_age(unknown) == ""
