"""/platform/nodes/ (#939): the nodes of the instance, only from the local agent's socket."""

from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.system.deployment_client import sanitize_cluster, sanitize_preparation
from skeleton.web.platform import updates
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Platform-nodes-Password-2026!"
DIGEST = "a" * 64
SERVICES = {
    "web": {"state": "running", "release": "gen-7"},
    "worker": {"state": "waiting", "release": "gen-7"},
    "scheduler": {"state": "failed", "release": "gen-7", "pid": 4242},
}
CLUSTER = {
    "mode": "cluster",
    "node_id": "node-a",
    "is_primary": True,
    "primary": {"node_id": "node-a", "epoch": 3, "renewed_age_s": 1.0, "cluster_url": "https://secret.internal"},
    "nodes": [
        {
            "node_id": "node-a",
            "role": "candidate",
            "release": "gen-7",
            "generation": 7,
            "agent_version": "0.9.0",
            "alive": True,
            "heartbeat_age_s": 2.4,
            "services": SERVICES,
            "cluster_url": "https://secret.internal",
        },
        {
            "node_id": "node-b",
            "role": "follower",
            "release": "gen-7",
            "generation": 7,
            "agent_version": "0.9.0",
            "alive": True,
            "heartbeat_age_s": 5.0,
            "services": {"web": {"state": "running", "release": "/releases/gen-7"}},
        },
        {
            "node_id": "node-c",
            "role": "follower",
            "release": "gen-7",
            "generation": 7,
            "agent_version": "0.9.0",
            "alive": False,
            "heartbeat_age_s": 90.0,
            "problem": "artifact_source_unreachable",
            "problem_target": DIGEST,
            "services": {},
        },
    ],
    "problem": None,
}
INVENTORY = {
    "generation": 4,
    "core": {"version": "0.9.0", "digest": DIGEST},
    "agent": {"version": "0.9.0", "self_update": True},
    "services": {"web": {"state": "running", "release": "gen-4"}, "worker": {"state": "stopped", "release": ""}},
    "apps": [],
}


@pytest.fixture
def admin():
    return login("platform-nodes@example.test", "platform-nodes")


def login(email, organization):
    user, _ = bootstrap_identity(email=email, organization=organization, name="Platform", password=PASSWORD)
    client = Client()
    client.get(reverse("account_login"))
    response = client.post(
        reverse("account_login"),
        {"login": user.email, "password": PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    assert response.status_code == 302
    return client


def agent(monkeypatch, cluster=CLUSTER, inventory=INVENTORY, fail=False):
    def answer(value):
        def call():
            if fail:
                raise OSError("socket missing")
            return value

        return call

    double = SimpleNamespace(
        cluster=answer(sanitize_cluster(cluster)),
        inventory=answer(inventory),
        update_status=lambda: {},
        node_preparation=lambda: sanitize_preparation({}),  # What an agent from before #1529 amounts to.
    )
    monkeypatch.setattr(updates, "agent_client", lambda: double)


def test_a_cluster_of_three_shows_who_is_alive_the_primary_and_the_services(admin, monkeypatch):
    agent(monkeypatch)
    response = admin.get(reverse("platform:nodes-panel"), headers={"X-Skeleton-Fragment": "1"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "2 de 3" in html and "época 3" in html
    assert "node-a" in html and "node-b" in html and "node-c" in html and "Primário" in html
    assert "Sem sinal" in html and "há 1 min 30 s" in html and "há 2 s" in html
    assert "No ar" in html and "Aguardando" in html and "Com falha" in html
    assert "O nó não conseguiu baixar o pacote da origem" in html
    # The node without a signal comes first, then the one with a failed service (#1492).
    assert html.index("node-c</span>") < html.index("node-a</span>") < html.index("node-b</span>")
    assert "O nó node-c não dá sinal há 1 min 30 s." in html and "O site continua no ar pelos outros nós." in html
    # Nothing internal: no URL of the old channel, path, whole digest or pid.
    for hidden in ("secret.internal", "/releases/", DIGEST, "4242", "pid"):
        assert hidden not in html, hidden


def test_a_single_node_shows_one_row_of_the_local_agent(admin, monkeypatch):
    agent(monkeypatch, cluster={"mode": "single"})
    html = support.with_regions(admin, reverse("platform:nodes"))
    assert "Instalação de um nó só" in html and "Este nó" in html and "1 de 1" in html
    assert "geração 4" in html and "No ar" in html and "Parado" in html
    assert DIGEST not in html


def test_an_unreachable_agent_shows_a_notice_and_no_error(admin, monkeypatch):
    agent(monkeypatch, fail=True)
    response = admin.get(reverse("platform:nodes-panel"), headers={"X-Skeleton-Fragment": "1"})
    assert response.status_code == 200
    assert "não respondeu" in response.content.decode()


def test_the_menu_links_the_page_and_a_person_without_the_capability_is_refused(admin, monkeypatch):
    agent(monkeypatch)
    # Nós is a tab of the Instância area (#1277): the tabs of any screen of the area link it.
    assert reverse("platform:nodes") in admin.get(reverse("platform:jobs")).content.decode()
    from tests.integration.appearance_support import login as member_login
    from tests.integration.appearance_support import member

    other = member_login(member("platform-nodes-member@example.test").email)
    assert other.get(reverse("platform:nodes")).status_code == 403


def test_the_updates_page_keeps_one_line_with_a_link_and_the_rolling_restart(admin, monkeypatch):
    agent(monkeypatch)
    html = support.with_regions(admin, reverse("platform:updates"))
    assert "3 de 3 nós vivos" not in html and "2 de 3 nós vivos" in html and "agentes na mesma versão" in html
    assert reverse("platform:nodes") in html and reverse("platform:updates-cluster-restart") in html
    assert "node-c" not in html  # The table moved to /platform/nodes/.


# ------------------------------------------------------------------ forget and handover (#1239)

SILENT = {
    **CLUSTER,
    "nodes": [
        *CLUSTER["nodes"][:2],
        {**CLUSTER["nodes"][2], "heartbeat_age_s": 900.0},
        {
            "node_id": "node-d",
            "role": "candidate",
            "release": "gen-7",
            "generation": 7,
            "agent_version": "0.9.0",
            "alive": True,
            "heartbeat_age_s": 3.0,
            "services": {},
        },
        {
            "node_id": "node-e",
            "role": "candidate",
            "release": "gen-6",
            "generation": 6,
            "agent_version": "0.9.0",
            "alive": True,
            "heartbeat_age_s": 3.0,
            "services": {},
        },
    ],
}


class ClusterActions:
    def __init__(self, refuse=None):
        self.calls, self.refuse = [], refuse

    def _answer(self, name, node_id, actor_id):
        self.calls.append((name, node_id, actor_id))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return {"state": "ok"}

    def cluster_forget(self, *, node_id, actor_id):
        return self._answer("forget", node_id, actor_id)

    def cluster_handover(self, *, node_id, actor_id):
        return self._answer("handover", node_id, actor_id)


def actions(monkeypatch, **options):
    from skeleton.system import releases

    double = ClusterActions(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def test_the_panel_offers_forget_for_a_silent_node_and_handover_for_a_ready_candidate(admin, monkeypatch):
    agent(monkeypatch, cluster=SILENT)
    html = admin.get(reverse("platform:nodes-panel"), headers={"X-Skeleton-Fragment": "1"}).content.decode()
    assert reverse("platform:nodes-forget", kwargs={"node_id": "node-c"}) in html  # 15 min without a heartbeat.
    assert reverse("platform:nodes-handover", kwargs={"node_id": "node-d"}) in html  # Alive candidate, same release.
    for absent in (
        reverse("platform:nodes-forget", kwargs={"node_id": "node-a"}),  # The primary.
        reverse("platform:nodes-forget", kwargs={"node_id": "node-d"}),  # Alive.
        reverse("platform:nodes-handover", kwargs={"node_id": "node-b"}),  # A follower.
        reverse("platform:nodes-handover", kwargs={"node_id": "node-e"}),  # Behind.
    ):
        assert absent not in html, absent
    agent(monkeypatch)  # node-c silent for 90 s only.
    html = admin.get(reverse("platform:nodes-panel"), headers={"X-Skeleton-Fragment": "1"}).content.decode()
    assert reverse("platform:nodes-forget", kwargs={"node_id": "node-c"}) not in html


@pytest.mark.parametrize(
    ("name", "call"), [("platform:nodes-forget", "forget"), ("platform:nodes-handover", "handover")]
)
def test_each_action_is_confirmed_then_asked_with_who_asked(admin, monkeypatch, name, call):
    double = actions(monkeypatch)
    url = reverse(name, kwargs={"node_id": "node-c"})
    confirmation = admin.get(url)
    assert confirmation.status_code == 200 and "node-c" in confirmation.content.decode() and double.calls == []
    response = admin.post(url)
    assert response.status_code == 302 and response["Location"] == reverse("platform:nodes")
    assert [(entry[0], entry[1]) for entry in double.calls] == [(call, "node-c")]


def test_a_refusal_is_said_and_bad_ids_and_people_without_the_capability_are_refused(admin, monkeypatch):
    double = actions(monkeypatch, refuse="node_recently_seen")
    page = admin.post(reverse("platform:nodes-forget", kwargs={"node_id": "node-c"}), follow=True).content.decode()
    assert len(double.calls) == 1 and "node_recently_seen" not in page
    assert admin.get(reverse("platform:nodes-forget", kwargs={"node_id": "Node_C"})).status_code == 404
    from tests.integration.test_platform_update_plans import PASSWORD as AUDITOR_PASSWORD
    from tests.integration.test_platform_update_plans import auditor_of

    owner, _ = bootstrap_identity(
        email="nodes-owner@example.test", organization="nodes-owner", name="Owner", password=PASSWORD
    )
    auditor = auditor_of(owner, "nodes-auditor@example.test")
    denied = support.login(auditor, password=AUDITOR_PASSWORD, csrf=False)
    for name in ("platform:nodes-forget", "platform:nodes-handover"):
        url = reverse(name, kwargs={"node_id": "node-c"})
        assert denied.get(url).status_code == 403 and denied.post(url).status_code == 403
    assert len(double.calls) == 1
