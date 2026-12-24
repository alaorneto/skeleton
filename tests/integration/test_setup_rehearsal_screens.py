"""The CI's single-node rehearsal (#1520) against the real screens, without containers.

``tools/setup_rehearsal.py`` drives the setup and the first login by the names of the fields and the
addresses of the pages. Here the same code talks to Django's test client, so a change of a screen that
would break the job fails in this suite, in seconds, and says which step.
"""

import re

import pytest
from django.test import Client, override_settings

from tests.integration.test_setup import PASSWORD, setup_mode  # noqa: F401 - the fixture
from tools import setup_rehearsal
from tools.upgrade_rehearsal import Browser

pytestmark = pytest.mark.usefixtures("skeleton_db")


class ClientBrowser(Browser):
    """The rehearsal's browser with Django's test client as the wire."""

    def __init__(self):
        super().__init__("http://127.0.0.1", host="testserver")
        self.client = Client(enforce_csrf_checks=True)

    def _send(self, method, path, body, content_type):
        headers = {"HTTP_HOST": self.host, "HTTP_X_FORWARDED_PROTO": "https", "wsgi.url_scheme": "https"}
        if method == "POST":
            headers["HTTP_ORIGIN"] = self.origin
        response = self.client.generic(method, path, body or b"", content_type or "text/html", **headers)
        return response.status_code, response.get("Location", ""), response.content.decode()


@pytest.fixture
def environment():
    return {
        "REHEARSAL_PASSWORD": PASSWORD,
        "SKELETON_RUNTIME_DB_PASSWORD": "typed-runtime-password",
        "REDIS_PASSWORD": "typed-redis-password",
    }


def test_the_rehearsal_walks_the_whole_setup(setup_mode, environment, monkeypatch, tmp_path):  # noqa: F811
    import os
    from urllib.parse import urlsplit

    from skeleton.setup import database, preflight, tokens, views

    monkeypatch.setenv("SKELETON_SETUP_SCHEMA", "agent")  # As both single-node Compose files (#652).
    monkeypatch.setattr(preflight, "start_problems", lambda target, base_dir: [])
    monkeypatch.setattr(database, "confirm_schema", lambda dsn: [])
    monkeypatch.setattr(views, "_configured_files_root", lambda: str(tmp_path / "files"))
    sent = []

    class Mailbox:
        def send_messages(self, messages):
            sent.extend(messages)
            return len(messages)

    monkeypatch.setattr(views, "_email_connection", lambda url: Mailbox())
    monkeypatch.setattr(setup_rehearsal, "wait_open", lambda browser, timeout: None)
    runtime = urlsplit(os.environ["TEST_DATABASE_URL"])
    answers = setup_rehearsal.answers(environment)
    # The suite's own server instead of the Compose service names.
    dict(answers)["database"].update(
        db_host=runtime.hostname, db_port=str(runtime.port), db_name=runtime.path[1:], db_password=runtime.password
    )
    monkeypatch.setattr(setup_rehearsal, "answers", lambda environ: answers)
    environment["SETUP_TOKEN"] = tokens.token_file(setup_mode).read_text().strip()
    browser = ClientBrowser()
    # The process does not restart in the suite: what comes after the last page answers 503, not 404.
    with pytest.raises(SystemExit, match="still answers after it finished"):
        setup_rehearsal.run_setup(browser, environment, timeout=1)
    assert setup_mode.setup_state()["status"] == "completed"
    assert sent[0].to == [setup_rehearsal.OPERATOR]
    stored = setup_mode.settings()
    # What the pages suggested and the rehearsal did not type.
    assert stored["allowed_hosts"][0] == "testserver" and stored["public_url"][0] == "https://testserver"
    assert stored["trust_proxy"][0] == "true"


def test_a_refused_step_says_which_one_and_why(setup_mode, environment, monkeypatch):  # noqa: F811
    from skeleton.setup import tokens

    environment["SETUP_TOKEN"] = tokens.token_file(setup_mode).read_text().strip()
    monkeypatch.setattr(
        setup_rehearsal, "answers", lambda environ: [("instance", {"allowed_hosts": "https://wrong.example.test"})]
    )
    with pytest.raises(SystemExit, match="The step instance did not advance"):
        setup_rehearsal.run_setup(ClientBrowser(), environment, timeout=1)


def test_the_first_login_enrolls_the_second_factor_and_the_next_one_uses_it():
    from cryptography.fernet import Fernet

    from skeleton.accounts.services import bootstrap_identity

    bootstrap_identity(
        email=setup_rehearsal.OPERATOR, organization="primeira", name="Primeira organização", password=PASSWORD
    )
    with override_settings(SKELETON_REQUIRE_ADMIN_MFA=True, MFA_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
        first = ClientBrowser()
        secret = setup_rehearsal.enroll(first, setup_rehearsal.OPERATOR, PASSWORD)
        assert re.fullmatch(r"[A-Z2-7]{16,}", secret)
        setup_rehearsal.signed_in(first)
        # The code of the enrolment is spent; the next login waits for the next period in real life.
        from django.core.cache import cache

        cache.clear()
        later = ClientBrowser()
        later.login(setup_rehearsal.OPERATOR, PASSWORD, secret)
        setup_rehearsal.signed_in(later)


# ------------------------------------------------------------------------------- the nodes (#1521)


class EntryBrowser(Browser):
    """The browser at ``/node-entry/`` of a new server, with the agent's entry as the wire."""

    def __init__(self, entry):
        super().__init__("http://127.0.0.1:8001", host="localhost:8001", forwarded=False)
        self.entry = entry

    def _send(self, method, path, body, content_type):
        from urllib.parse import parse_qsl

        answer = self.entry.exchange(
            {
                "method": method,
                "path": path,
                "form": dict(parse_qsl((body or b"").decode(), keep_blank_values=True)),
                "cookie": self.cookies.get("skeleton_node_entry", ""),
                "secure": False,
                "local": True,
            }
        )
        cookie = answer["headers"].get("Set-Cookie", "")
        if cookie:
            name, _, value = cookie.split(";", 1)[0].partition("=")
            self.cookies[name] = value
        return answer["status"], answer["headers"].get("Location", ""), answer["html"]


@pytest.fixture
def nodes(monkeypatch):
    """``(browser at the instance, its agent)``: an instance that lacks only the followers' password."""
    from django.core.cache import cache

    from skeleton.web.platform import updates
    from tests.integration.test_platform_node_joins import Agent
    from tests.integration.test_platform_nodes import login

    agent = Agent()
    agent.checks[-1]["code"] = "node_credential_missing"
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "replicated")
    monkeypatch.setattr("skeleton.system.node_joins.agent_client", lambda: agent)
    monkeypatch.setattr("skeleton.instance.writer.agent_client", lambda: agent)
    monkeypatch.setattr(updates, "agent_client", lambda: agent)
    monkeypatch.setattr(setup_rehearsal, "POLL_S", 0)
    cache.clear()
    browser = ClientBrowser()
    browser.client = login("rehearsal-nodes@example.test", "rehearsal-nodes")
    yield browser, agent
    cache.clear()


def test_the_rehearsal_gives_the_password_and_includes_a_node_from_the_two_screens(nodes, tmp_path):
    from deployment_agent.node_entry import EntryRefused, NodeEntry
    from deployment_agent.sealing import public_bytes
    from skeleton.system.deployment_client import AgentError
    from skeleton_protocol import joining
    from tests.integration.test_platform_node_joins import join

    browser, agent = nodes

    def set_node_credential(password, **_):
        if password != "right-password-of-the-role":
            raise AgentError("agent_role_refused", 409)
        agent.checks[-1]["code"] = None

    agent.set_node_credential = set_node_credential
    setup_rehearsal.node_password(browser, "right-password-of-the-role")

    issued = {}
    agent.issue_node_join = lambda **sent: issued.update(sent)

    def approve(**sent):
        assert sent["fingerprint"] == agent.joins[0]["fingerprint"]
        agent.joins = [join("joined", node_id="node-two", selector=sent["selector"])]

    agent.approve_node_join = approve

    class Primary:
        host = "testserver"

        def call(self, action, body):
            if joining.digest(body["proof"]) != issued["digest"]:
                raise EntryRefused("join_refused")
            if action == "request":
                fingerprint = joining.fingerprint(body["selector"], public_bytes(body["public_key"]))
                agent.joins = [join(node_id="node-two", selector=body["selector"], fingerprint=fingerprint)]
            return {"state": "requested"}

    environ = {
        "SKELETON_AGENT_PRIVATE": str(tmp_path / "private"),
        "SKELETON_INSTANCE_DB": str(tmp_path / "instance.sqlite3"),
        "SKELETON_INSTANCE_KEY_FILE": str(tmp_path / "keys" / "master.key"),
    }
    entry = NodeEntry(environ, lambda: None, connect=lambda address, ca: Primary(), sleep=lambda seconds: None)
    server = EntryBrowser(entry)
    try:
        setup_rehearsal.include_node(browser, server, "node-two", entry.token, timeout=5)
    finally:
        server.submit(server.form(action="/node-entry/give-up"))  # Ends the thread that waits for the package.
    agent.joins = [join("failed", node_id="node-two", stage="database", error="node_join_database_unreachable")]
    assert "?node=node-two" in browser.get("/platform/nodes/panel/")


def test_the_rehearsal_changes_a_setting_and_rotates_the_key(nodes):
    browser, agent = nodes

    def saved(changes, **_):
        agent.config |= {"revision": 5, "pending": ["files_shared"]}
        return {"revision": 5, "applied": 4}

    def restarted(**_):
        agent.config |= {"applied": 5, "pending": []}

    agent.set_instance_config, agent.cluster_restart = saved, restarted
    setup_rehearsal.change_setting(browser, "files_shared", "true", timeout=5)
    assert agent.config["applied"] == 5
    setup_rehearsal.rotate_key(browser, timeout=5)
    assert agent.calls[-1][0] == "rotate_instance_key"
    agent.config |= {"pending": ["files_shared"], "failure": {"node": "no-3", "code": "node_join_failed", "at": ""}}
    with pytest.raises(SystemExit, match="was not applied"):
        setup_rehearsal.settled(browser, timeout=5)
