"""/platform/nodes/ (#939): the nodes of the instance, only from the local agent's socket."""

from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.system.deployment_client import sanitize_cluster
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
        cluster=answer(sanitize_cluster(cluster)), inventory=answer(inventory), update_status=lambda: {}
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
    assert reverse("platform:nodes") in admin.get(reverse("platform:insights")).content.decode()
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
