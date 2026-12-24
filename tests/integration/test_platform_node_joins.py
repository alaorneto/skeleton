"""Including a node from the platform (#1529-#1531): the preparation, the password, the code, the approval, the key."""

import json

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from skeleton.system.deployment_client import AgentError
from skeleton.system.node_joins import OPEN_KEY
from skeleton.web.platform import updates
from skeleton_protocol import joining
from skeleton_protocol.client import sanitize_cluster, sanitize_joins, sanitize_preparation
from tests.integration.test_platform_nodes import CLUSTER, login

pytestmark = pytest.mark.usefixtures("skeleton_db")
SECRET = "role-password-of-the-agent"
PUBLIC = "A" * 43 + "="
AT = "2026-12-24T12:00:00+00:00"


def join(state="requested", **values):
    return {
        "selector": "K7QD", "node_id": "no-2", "state": state, "fingerprint": "K7QD-2M9X-RT4B", "agent_version": "1",
        "stage": "", "error": "", "cancellable": state in ("open", "requested", "approved"), "created_at": AT,
        "expires_at": AT, "changed_at": AT, **values,
    }  # fmt: skip


class Agent:
    def __init__(self):
        self.calls, self.joins, self.error = [], [], None
        self.checks = [{"name": name, "code": None} for name in ("mode", "database", "cache", "files", "credential")]
        self.config = {
            "revision": 4, "applied": 4, "pending": [], "settings": {}, "failure": None, "applying": None,
            "rotation": None, "rotation_waiting": [], "rotated_at": None,
            "nodes": [{"node_id": "node-a", "revision": 4, "alive": True}, {"node_id": "no-3", "alive": False}],
        }  # fmt: skip

    def cluster(self):
        return sanitize_cluster(CLUSTER)

    def node_preparation(self):
        return sanitize_preparation({"ready": all(not item["code"] for item in self.checks), "checks": self.checks})

    def node_joins(self):
        return sanitize_joins({"joins": self.joins})

    def instance_config(self, **_):
        return self.config

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if self.error:
                raise self.error
            return {"state": "requested", "leak": SECRET}

        return call


@pytest.fixture
def agent(monkeypatch):
    value = Agent()
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "replicated")
    for target in ("skeleton.system.node_joins.agent_client", "skeleton.web.node_join.agent_client"):
        monkeypatch.setattr(target, lambda: value)
    monkeypatch.setattr(updates, "agent_client", lambda: value)
    cache.clear()
    yield value
    cache.clear()


@pytest.fixture
def admin():
    return login("node-joins@example.test", "node-joins")


@pytest.fixture
def reader():
    from tests.integration.appearance_support import login as member_login
    from tests.integration.appearance_support import member

    return member_login(member("node-joins-member@example.test").email)


def panel(client):
    return client.get(reverse("platform:nodes-panel"), headers={"X-Skeleton-Fragment": "1"}).content.decode()


def expire_login(client):
    session = client.session
    session["account_authentication_methods"] = []
    session.save()


# ------------------------------------------------------------------------------- the preparation and the password


def test_the_page_names_what_is_missing_and_offers_the_inclusion_only_when_ready(admin, agent):
    agent.checks[1]["code"], agent.checks[2]["code"] = "database_local", "cache_without_tls"
    agent.checks[4]["code"] = "node_credential_missing"
    html = panel(admin)
    assert "Para receber outro nó" in html and "Mude DATABASE_URL" in html and "rediss://" in html
    assert "Informar senha" in html and "Falta" in html and "Pronto" in html
    assert reverse("platform:nodes-join") not in html
    for item in agent.checks:
        item["code"] = None
    html = panel(admin)
    assert reverse("platform:nodes-join") in html and "Para receber outro nó" not in html


def test_an_agent_from_before_the_inclusion_leaves_the_page_as_it_was(admin, agent, monkeypatch):
    def unknown(*_):
        raise AgentError("not_found", 404)

    monkeypatch.setattr(Agent, "node_preparation", unknown)
    monkeypatch.setattr(Agent, "node_joins", unknown)
    html = panel(admin)
    assert "node-a" in html and "Para receber outro nó" not in html
    assert reverse("platform:nodes-join") not in html


def test_the_password_goes_once_to_the_agent_and_never_comes_back(admin, agent, caplog):
    url = reverse("platform:nodes-credential")
    assert "skeleton_agent" in admin.get(url).content.decode()
    agent.error = AgentError("agent_role_refused", 409)
    refused = admin.post(url, {"password": SECRET})
    assert refused.status_code == 409 and "não aceitou esta senha" in refused.content.decode()
    assert SECRET not in refused.content.decode()
    agent.error = None
    assert admin.post(url, {"password": SECRET}).status_code == 302
    assert agent.calls[-1][1] == (SECRET,)
    assert SECRET not in panel(admin) and SECRET not in caplog.text


def test_an_old_login_confirms_the_identity_before_the_form_and_the_session_never_holds_the_password(admin, agent):
    url = reverse("platform:nodes-credential")
    expire_login(admin)
    answer = admin.post(url, {"password": SECRET})
    assert answer.status_code == 302 and answer["Location"] == url and not agent.calls
    assert SECRET not in json.dumps(dict(admin.session.items()), default=str)
    assert "reauthenticate" in admin.get(url)["Location"]
    assert SECRET not in json.dumps(dict(admin.session.items()), default=str)


# ------------------------------------------------------------------------------- the code and the approval


def test_the_code_is_shown_once_and_the_agent_only_gets_its_digest(admin, agent):
    response = admin.post(reverse("platform:nodes-join"), {"node_id": "no-2"})
    html = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    name, _, sent = agent.calls[-1]
    code = html.split('id="node-join-code"', 1)[1].split(">", 1)[1].split("<", 1)[0]
    selector, proof = joining.split(code)
    assert name == "issue_node_join" and sent["selector"] == selector and sent["digest"] == joining.digest(proof)
    assert code not in repr(sent) and proof not in repr(sent) and cache.get(OPEN_KEY) == 1
    assert "compose.node.yaml" in html and "/node-entry/" in html
    assert code not in admin.get(reverse("platform:nodes-join")).content.decode() and code not in panel(admin)


def test_a_name_that_cannot_be_used_is_said_on_the_field(admin, agent):
    url = reverse("platform:nodes-join")
    assert admin.post(url, {"node_id": "Nó 2"}).status_code == 400 and not agent.calls
    agent.error = AgentError("node_already_admitted", 409)
    refused = admin.post(url, {"node_id": "no-2"})
    assert refused.status_code == 409 and "Já existe um nó com este nome" in refused.content.decode()
    assert cache.get(OPEN_KEY) is None


def test_the_request_shows_the_fingerprint_and_the_approval_sends_the_one_the_person_saw(admin, agent):
    agent.joins = [join()]
    html, url = panel(admin), reverse("platform:nodes-join-approve", args=["K7QD"])
    assert "no-2 pede para entrar" in html and "K7QD-2M9X-RT4B" in html and url in html
    confirmation = admin.get(url).content.decode()
    assert "O que o servidor recebe" in confirmation and "K7QD-2M9X-RT4B" in confirmation
    assert not agent.calls
    fields = {"fingerprint": "K7QD-2M9X-RT4B", "node_id": "no-2"}
    assert admin.post(url, fields).status_code == 302
    name, _, sent = agent.calls[-1]
    assert name == "approve_node_join" and sent["fingerprint"] == "K7QD-2M9X-RT4B" and sent["selector"] == "K7QD"
    agent.joins = [join("cancelled")]
    assert admin.get(url).status_code == 302  # Nothing to decide any more.


def test_the_inclusions_say_how_far_each_one_got_and_the_next_step(admin, agent):
    agent.joins = [
        join("failed", node_id="no-3", selector="AAAA", stage="database", error="node_join_database_unreachable"),
        join("open", node_id="no-4", selector="BBBB", fingerprint=None),
        join("delivered", stage="configuration"),
    ]
    html = panel(admin)
    assert "não alcançou o banco" in html and f"{reverse('platform:nodes-join')}?node=no-3" in html
    assert "ainda sem uso" in html and reverse("platform:nodes-join-cancel", args=["BBBB"]) in html
    assert "instala a versão da instância" in html
    assert admin.post(reverse("platform:nodes-join-cancel", args=["BBBB"])).status_code == 302
    assert agent.calls[-1][0] == "cancel_node_join"


def test_a_package_nobody_confirmed_is_said_and_a_lost_delivery_can_be_cancelled(admin, agent):
    agent.joins = [
        join("expired", node_id="no-3", selector="AAAA", error="node_join_taken"),
        join("delivered", stage="configuration", cancellable=True),
    ]
    html = panel(admin)
    assert "gire a chave mestra" in html and reverse("platform:nodes-join-cancel", args=["K7QD"]) in html
    agent.joins[1]["cancellable"] = False
    assert reverse("platform:nodes-join-cancel", args=["K7QD"]) not in panel(admin)


def test_the_public_route_closes_with_the_last_inclusion(admin, agent):
    cache.set(OPEN_KEY, 1)
    agent.joins = [join("open"), join("cancelled", selector="AAAA")]
    panel(admin)
    assert cache.get(OPEN_KEY) == 1
    agent.joins = [join("cancelled")]
    assert admin.post(reverse("platform:nodes-join-cancel", args=["K7QD"])).status_code == 302
    assert cache.get(OPEN_KEY) is None


def test_every_step_needs_the_capability_and_a_recent_login(admin, reader, agent):
    urls = [
        reverse("platform:nodes-credential"),
        reverse("platform:nodes-join"),
        reverse("platform:nodes-join-approve", args=["K7QD"]),
        reverse("platform:nodes-join-cancel", args=["K7QD"]),
        reverse("platform:instance-key"),
    ]
    assert [reader.post(url).status_code for url in urls] == [403] * 5
    expire_login(admin)
    for url in urls[1:]:
        response = admin.post(url, {"node_id": "no-2", "fingerprint": "x"})
        assert response.status_code == 302 and "reauthenticate" in response["Location"], url
    assert not agent.calls


# ------------------------------------------------------------------------------- the public route


def step(action="status", *, secure=True, client=None, raw=None, **values):
    body = {"v": 1, "selector": "K7QD", "proof": "a" * 64}
    if action == "request":
        body |= {"public_key": PUBLIC, "agent_version": "1.0"}
    data = raw if raw is not None else json.dumps(body | values)
    client = client or Client(enforce_csrf_checks=True)
    return client.post(f"/node-join/{action}/", data, content_type="application/json", secure=secure)


def test_the_route_exists_only_over_https_while_a_node_is_joining(agent, monkeypatch):
    assert step().status_code == 404
    cache.set(OPEN_KEY, 1)
    assert step().status_code == 200
    assert step(secure=False).status_code in (301, 404)
    assert step("approve").status_code == 404
    assert Client().get("/node-join/status/", secure=True).status_code == 405
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "cluster")
    assert step().status_code == 404
    assert Client().get("/node-entry/", secure=True)["Location"] == "/"


def test_the_route_answers_only_the_state_and_the_sealed_package(agent):
    cache.set(OPEN_KEY, 1)
    response = step("request")
    assert response.json() == {"state": "requested"} and response["Cache-Control"].startswith("no-store")
    assert agent.calls[-1][1][0] == {
        "action": "request", "selector": "K7QD", "proof": "a" * 64, "public_key": PUBLIC, "agent_version": "1.0"
    }  # fmt: skip


def test_every_refusal_is_the_same_and_a_bad_body_never_reaches_the_agent(agent):
    cache.set(OPEN_KEY, 1)
    bad = [
        step(raw="{"), step(raw="[]"), step(raw="x" * 5000), step(raw="[" * 3000), step(v=2), step(extra="x"),
        step(selector="../x"), step(proof="A" * 64), step(proof=1),
    ]  # fmt: skip
    assert not agent.calls
    agent.error = AgentError("join_refused", 403)
    answers = {(item.status_code, item.content) for item in [*bad, step()]}
    assert answers == {(403, b'{"error": "join_refused"}')}
    agent.error = AgentError("primary_unreachable", 503)
    assert (step().status_code, step().json()) == (503, {"error": "join_unavailable"})


def test_one_address_is_limited(agent):
    cache.set(OPEN_KEY, 1)
    statuses = [step("request").status_code for _ in range(25)]
    assert statuses[:10] == [200] * 10 and 429 in statuses and len(agent.calls) <= 20


# ------------------------------------------------------------------------------- the key and the forgotten node


def test_the_key_rotation_is_confirmed_and_says_which_node_it_waits_for(admin, agent):
    url = reverse("platform:instance-key")
    html = admin.get(url).content.decode()
    assert "Girar a chave mestra?" in html and "Em uso em 1 nó" in html
    assert admin.post(url).status_code == 302 and agent.calls[-1][0] == "rotate_instance_key"
    agent.config |= {"rotation": "distribute", "rotation_waiting": ["no-3"]}
    card = admin.get(reverse("platform:instance-changes")).content.decode()
    assert "Girando a chave mestra" in card and "Falta no-3, sem sinal" in card
    assert admin.get(url).status_code == 302


def test_forgetting_says_what_it_does_not_undo_only_with_one_configuration(admin, agent, monkeypatch):
    url = reverse("platform:nodes-forget", args=["node-c"])
    html = admin.get(url).content.decode()
    assert "ele precisa de um código novo" in html and "Esquecer não basta" in html
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "cluster")
    html = admin.get(url).content.decode()
    assert "entra de novo sozinho" in html and "Esquecer não basta" not in html


def test_the_command_rotates_through_the_agent(agent, monkeypatch, tmp_path):
    from django.core.management import CommandError, call_command

    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "master.key"))
    monkeypatch.setattr("skeleton.instance.writer.agent_client", lambda: agent)
    call_command("instance", "rotate-key")
    assert agent.calls[-1][0] == "rotate_instance_key" and not (tmp_path / "master.key").exists()
    with pytest.raises(CommandError):
        call_command("instance", "rotate-key", "--drop-old")
