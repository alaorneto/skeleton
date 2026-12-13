"""The agent comes first (#1241): "Preparar" installs the newer agent the agent's advice names, then the plan.

The agent is a double that answers ``GET /updates/advice`` (#1242); the page only follows it.
"""

import pytest
from django.urls import reverse

from skeleton.system.deployment_client import AgentError
from tests import support
from tests.integration.test_platform_set_updates import PLAN_ID, SetAgent, sets, status, step
from tests.integration.test_platform_updates_release import PASSWORD, continuation, release_fetch

pytestmark = pytest.mark.usefixtures("skeleton_db")

AGENT_DIGEST = "e" * 64
CORE_STEP = {"kind": "core_step", "version": "0.7.0", "source_id": "official", "scope": "all"}


def advice(state="agent_first", first=None, **extra):
    first = first if first is not None else {"version": "1.3.0", "source_id": "official", "package": "agent"}
    return {
        "format": 1,
        "state": state,
        "agent": {"version": "1.2.0", "protocol": "1.0", "self_update": True},
        "agent_first": first if state == "agent_first" else None,
        "paths": status([step("0.7.0")])["paths"],
        "blocks": [],
        "actions": [{"action": "prepare", "requires": ["recent_authentication"]}],
        **extra,
    }


class AdviceAgent(SetAgent):
    def __init__(self, *args, advice=None, refuse_fetch=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.advice_value, self.refuse_fetch = advice, refuse_fetch

    def advice(self):
        self.calls.append("advice")
        return self.advice_value

    def fetch_release(self, **identifiers):
        if identifiers["component_id"] != "skeleton-deployment-agent":
            return super().fetch_release(**identifiers)
        self.calls.append(("fetch_agent", identifiers))
        if self.refuse_fetch:
            raise AgentError(self.refuse_fetch, 409)
        return {"kind": "agent", "digest": AGENT_DIGEST, "version": identifiers["version"]}

    def update_agent(self, digest, *, actor_id):
        self.calls.append(("update_agent", digest))
        return {"state": "restarting", "version": "1.3.0" if digest == AGENT_DIGEST else "0.7.0"}


@pytest.fixture
def admin():
    from skeleton.accounts.services import bootstrap_identity

    user, _ = bootstrap_identity(
        email="agent-first@example.test", organization="agent-first", name="Agente", password=PASSWORD
    )
    return user


def agent(monkeypatch, **options):
    from skeleton.system import releases
    from skeleton.web.platform import updates

    double = AdviceAgent(status=status([step("0.7.0")]), fetched=release_fetch("0.7.0"), **options)
    double.agent = {"version": "1.2.0", "protocol": "1.0", "self_update": True}
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def updates_of(double):
    return [call[1] for call in double.calls if isinstance(call, tuple) and call[0] == "update_agent"]


def test_preparing_installs_the_newer_agent_and_comes_back_to_the_same_plan(admin, monkeypatch, subtests):
    double = agent(monkeypatch, advice=advice())
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("the agent package goes first, with no extra click"):
        response = client.post(reverse("platform:updates-set"), CORE_STEP)
        assert response["Location"] == reverse("platform:updates-agent-wait")
        assert updates_of(double) == [AGENT_DIGEST] and sets(double) == []
        kept = continuation(client)
        assert (kept["required"], kept["optional"], kept["scope"]) == ("1.3.0", True, "all")
    with subtests.test("still the old agent: the page waits"):
        assert client.get(reverse("platform:updates-agent-wait")).status_code == 200
    with subtests.test("the new agent answers: the plan of the same set"):
        double.agent["version"] = "1.3.0"
        response = client.get(reverse("platform:updates-agent-wait"))
        assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
        assert sets(double) == [{key: value for key, value in CORE_STEP.items()}]
        assert continuation(client) is None


def test_an_apps_plan_also_waits_for_the_agent_and_asks_for_the_same_set(admin, monkeypatch):
    double = agent(monkeypatch, advice=advice())
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-set"), {"kind": "apps_update_all"})
    assert response["Location"] == reverse("platform:updates-agent-wait") and sets(double) == []
    assert continuation(client)["selection"] == {"kind": "apps_update_all"}
    double.agent["version"] = "1.3.0"
    client.get(reverse("platform:updates-agent-wait"))
    assert sets(double) == [{"kind": "apps_update_all"}]


def test_a_transition_agent_takes_the_agent_of_the_release_package(admin, monkeypatch):
    # #1209: the advice names a core release; its package carries the agent to install.
    first = {"version": "0.7.0", "source_id": "official", "package": "release"}
    double = agent(monkeypatch, advice=advice(first=first))
    client = support.login(admin, password=PASSWORD, csrf=False)
    client.post(reverse("platform:updates-set"), CORE_STEP)
    assert updates_of(double) == [release_fetch("0.7.0")["digest"]]
    assert continuation(client)["required"] == "0.7.0"


def test_without_a_newer_agent_the_flow_is_the_one_of_before(admin, monkeypatch, subtests):
    for name, value in (
        ("idle", advice(state="idle")),
        ("an operation runs: never an agent swap", advice(state="busy", actions=[])),
        ("an older agent without advice", None),
        ("an advice of another format", {**advice(), "format": 2}),
    ):
        with subtests.test(name):
            double = agent(monkeypatch, advice=value)
            client = support.login(admin, password=PASSWORD, csrf=False)
            response = client.post(reverse("platform:updates-set"), CORE_STEP)
            assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
            assert updates_of(double) == []


def test_an_agent_that_cannot_be_fetched_is_never_installed_and_the_plan_goes_on(admin, monkeypatch):
    # An agent signed by a publisher this installation does not trust: the agent refuses the package.
    double = agent(monkeypatch, advice=advice(), refuse_fetch="publisher_not_allowed")
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-set"), CORE_STEP, follow=True)
    assert updates_of(double) == [] and sets(double) == [CORE_STEP]
    assert "O plano segue com o agente atual." in response.content.decode()


def test_a_new_agent_that_did_not_stay_up_lets_the_plan_go_on_with_the_current_one(admin, monkeypatch, subtests):
    double = agent(monkeypatch, advice=advice())
    client = support.login(admin, password=PASSWORD, csrf=False)
    client.post(reverse("platform:updates-set"), CORE_STEP)
    double.agent["boot_error"] = {"version": "1.3.0", "reason": "start_failed", "code": "invalid_state"}
    with subtests.test("the box says done"):
        state = client.get(reverse("platform:updates-agent-wait-status")).json()
        assert state["state"] == "done"
    with subtests.test("the page goes on to the plan with a warning"):
        response = client.get(reverse("platform:updates-agent-wait"), follow=True)
        assert sets(double) == [CORE_STEP]
        assert "não chegou à versão 1.3.0" in response.content.decode()


def test_in_a_cluster_the_plan_waits_for_every_node(admin, monkeypatch):
    cluster = {
        "mode": "cluster",
        "nodes": [
            {"node_id": "a", "alive": True, "agent_version": "1.3.0"},
            {"node_id": "b", "alive": True, "agent_version": "1.2.0"},
        ],
    }
    double = agent(monkeypatch, advice=advice(), cluster=cluster)
    client = support.login(admin, password=PASSWORD, csrf=False)
    client.post(reverse("platform:updates-set"), CORE_STEP)
    double.agent["version"] = "1.3.0"
    assert client.get(reverse("platform:updates-agent-wait")).status_code == 200 and sets(double) == []
    double.cluster_status["nodes"][1]["agent_version"] = "1.3.0"
    client.get(reverse("platform:updates-agent-wait"))
    assert sets(double) == [CORE_STEP]


def test_the_panel_offers_the_agent_the_advice_names(admin, monkeypatch):
    agent(monkeypatch, advice=advice())
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = support.with_regions(client, reverse("platform:updates"))
    assert "Atualizar agente para 1.3.0" in body
    assert "Este passo começa atualizando o agente de deployment (1.2.0 → 1.3.0)" in body
