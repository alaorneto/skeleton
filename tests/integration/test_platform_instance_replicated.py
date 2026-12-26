"""/platform/instance/ with several nodes (#1528): the saved change, applying it, discarding it and its failure."""

import pytest
from cryptography.fernet import Fernet
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.instance.crypto import load_key, write_keys
from skeleton.instance.store import InstanceStore
from skeleton.system.deployment_client import AgentError
from skeleton.web.platform import updates
from skeleton_protocol.instance.crypto import encrypt

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Instance-replicated-Password-2026!"
SECRET = "private-smtp-password"


class Agent:
    def __init__(self):
        self.state = {
            "revision": 4,
            "applied": 4,
            "pending": [],
            "settings": {"default_from_email": "a@example.test", "email_url": None},
            "failure": None,
            "applying": None,
            "rotation": None,
            "rotated_at": None,
            "nodes": [
                {"node_id": "node-a", "revision": 4, "alive": True},
                {"node_id": "node-b", "revision": 4, "alive": True},
            ],
        }
        self.calls = []
        self.error = None

    def instance_config(self, **_):
        if self.error:
            raise self.error
        return self.state

    def set_instance_config(self, changes, *, expected_revision, actor_id):
        if expected_revision != self.state["revision"]:
            raise AgentError("instance_conflict", 409)
        self.calls.append(("set", changes, actor_id))
        return {"revision": expected_revision + 1, "applied": 4}

    def discard_instance_config(self, *, expected_revision, actor_id):
        self.calls.append(("discard", expected_revision, actor_id))
        return {"revision": 4, "applied": 4}

    def cluster_restart(self, **revision):
        self.calls.append(("restart", revision))
        return {}


@pytest.fixture
def agent(tmp_path, monkeypatch):
    key = tmp_path / "master.key"
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "replicated")
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(key))
    monkeypatch.delenv("DEFAULT_FROM_EMAIL", raising=False)
    monkeypatch.delenv("EMAIL_URL", raising=False)
    write_keys(key, [Fernet.generate_key()])
    InstanceStore(tmp_path / "instance.sqlite3").replace_all(
        {
            "default_from_email": ("a@example.test", False),
            "email_url": (encrypt(load_key(key), f"smtp://u:{SECRET}@smtp.example.test"), True),
        },
        revision=4,
        source="agent:replicated",
    )
    value = Agent()
    monkeypatch.setattr(updates, "agent_client", lambda: value)
    monkeypatch.setattr("skeleton.instance.writer.agent_client", lambda: value)
    return value


@pytest.fixture
def admin(agent):
    user, _ = bootstrap_identity(
        email="replicated@example.test", organization="replicated", name="Platform", password=PASSWORD
    )
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
    client.user = user
    return client


def keys_of(client, query=""):
    """What arrives after the page: the keys, from the agent."""
    return client.get(reverse("platform:instance-settings") + query).content.decode()


def write(client, key, value, revision="4", action="set"):
    return client.post(
        reverse("platform:instance-setting"),
        {"key": key, "value": value, "action": action, "expected_revision": revision},
    )


def test_a_write_is_a_revision_of_the_one_the_page_showed(agent, admin):
    page = admin.get(reverse("platform:instance")).content.decode()
    assert "valem em todos os nós depois de aplicadas" in page and reverse("platform:instance-settings") in page
    html = keys_of(admin)
    assert '<input type="hidden" name="expected_revision" value="4">' in html and SECRET not in html
    assert write(admin, "default_from_email", "b@example.test").status_code == 302
    assert agent.calls == [("set", {"default_from_email": "b@example.test"}, f"platform:{admin.user.pk}")]
    stale = write(admin, "default_from_email", "c@example.test", revision="3")
    assert stale.status_code == 409 and "A configuração mudou depois que esta página abriu" in stale.content.decode()
    assert write(admin, "default_from_email", "c@example.test", revision="").status_code == 400
    assert len(agent.calls) == 1


def test_a_generated_key_is_a_revision_and_never_replaces_one(agent, admin, monkeypatch):
    """#1544: the key goes to the agent encrypted, from the revision the page showed."""
    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS", raising=False)
    key = "app_secret_encryption_keys"
    assert 'value="generate"' in keys_of(admin)
    assert write(admin, key, "", revision="3", action="generate").status_code == 409
    assert write(admin, key, "", revision="", action="generate").status_code == 400
    assert agent.calls == []
    assert write(admin, key, "", action="generate").status_code == 302
    ((verb, changes, actor),) = agent.calls
    assert (verb, list(changes), actor) == ("set", [key], f"platform:{admin.user.pk}")
    assert changes[key].startswith("gAAAA")  # A Fernet token, never the key itself.
    agent.state["settings"][key] = None  # Saved on another page: set, value never told.
    assert write(admin, key, "", action="generate").status_code == 409
    assert len(agent.calls) == 1


def test_the_saved_change_is_shown_applied_and_discarded(agent, admin):
    agent.state.update(revision=5, pending=["default_from_email"])
    agent.state["settings"]["default_from_email"] = "b@example.test"
    html = keys_of(admin)
    row = html.split('id="setting-default_from_email"', 1)[1].split('class="setting-row"', 1)[0]
    assert "b@example.test" in row and "Ainda não aplicada" in row
    card = admin.get(reverse("platform:instance-changes")).content.decode()
    assert "1 chave mudou e ainda não vale" in card and reverse("platform:instance-restart") in card
    confirm = admin.get(reverse("platform:instance-restart")).content.decode()
    assert "Aplicar nos nós" in confirm and "default_from_email" in confirm
    assert 'name="expected_revision" value="5"' in confirm
    assert admin.post(reverse("platform:instance-restart"), {"expected_revision": "5"}).status_code == 302
    assert admin.get(reverse("platform:instance-discard")).status_code == 200
    assert admin.post(reverse("platform:instance-discard"), {"expected_revision": "5"}).status_code == 302
    assert agent.calls == [("restart", {"revision": 5}), ("discard", 5, f"platform:{admin.user.pk}")]


def test_the_failure_names_the_node_and_the_reason_and_the_progress_the_turn(agent, admin):
    agent.state.update(
        revision=5,
        pending=["cache_url"],
        failure={"revision": 5, "node": "node-b", "code": "instance_cache_unreachable", "at": None},
    )
    card = admin.get(reverse("platform:instance-changes")).content.decode()
    assert "node-b não ficou com a configuração nova" in card and "O nó não alcançou o Redis" in card
    agent.state.update(applying={"revision": 5, "node": "node-b"})
    agent.state["nodes"][0]["revision"] = 5
    card = admin.get(reverse("platform:instance-changes")).content.decode()
    assert "Aplicando nos nós: 1 de 2" in card and "Em andamento" in card
    assert "Alterar" not in keys_of(admin).split("setting-list", 1)[1]


def test_without_the_agent_the_page_only_reads(agent, admin):
    agent.error = AgentError("agent_unavailable")
    html = keys_of(admin)
    assert "a@example.test" in html and "Gravar valor" not in html
    assert (
        "O agente de deployment deste nó não respondeu"
        in admin.get(reverse("platform:instance-changes")).content.decode()
    )


def test_the_page_opens_without_the_agent_and_its_filters_reach_the_keys(agent, admin, monkeypatch):
    def never(**_):
        raise AssertionError("the page asked the agent")

    monkeypatch.setattr(agent, "instance_config", never)
    page = admin.get(reverse("platform:instance") + "?q=remetente&origem=instance").content.decode()
    assert reverse("platform:instance-settings") + "?q=remetente&amp;origem=instance" in page
    monkeypatch.undo()


def test_the_filters_apply_to_the_keys(agent, admin):
    html = keys_of(admin, "?q=default_from_email")
    assert "setting-default_from_email" in html and "setting-email_url" not in html


def test_only_the_platform_reaches_the_change(agent):
    for name in ("instance-changes", "instance-settings", "instance-discard"):
        assert Client().get(reverse(f"platform:{name}")).status_code == 302
