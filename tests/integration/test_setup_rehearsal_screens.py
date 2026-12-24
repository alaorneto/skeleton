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
