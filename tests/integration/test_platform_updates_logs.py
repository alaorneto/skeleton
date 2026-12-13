"""The log of a run on the platform pages (#1232): redacted by the agent, escaped here, every read logged."""

import logging
from uuid import uuid4

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Operation-logs-Password!1232"
FRAGMENT = {"X-Skeleton-Fragment": "1"}


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="operation-logs@example.test", organization="operation-logs", name="Logs", password=PASSWORD
    )
    return user


class LogsAgent:
    def __init__(self, answer=None, refuse=None):
        self.calls, self.answer, self.refuse = [], answer, refuse

    def operation_logs(self, run_id, step=None):
        self.calls.append((run_id, step))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 404 if self.refuse == "not_found" else 409)
        return self.answer


def agent(monkeypatch, **options):
    from skeleton.system import releases

    double = LogsAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def answer(run, text="<script>alert(1)</script> relation does not exist", redaction="ok"):
    return {
        "id": run,
        "steps": [{"name": "01-current_schema_invalid", "size": 12}, {"name": "02-migration_failed", "size": 40}],
        "redaction": redaction,
        "step": {"name": "02-migration_failed", "text": text, "truncated": True} if redaction == "ok" else None,
    }


def test_the_page_loads_the_log_in_a_region_and_logs_the_read(admin, monkeypatch, caplog):
    run = str(uuid4())
    double = agent(monkeypatch, answer=answer(run))
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates-logs", kwargs={"run_id": run}))
    assert page.status_code == 200 and double.calls == []  # The agent is asked only by the region.
    panel_url = reverse("platform:updates-logs-panel", kwargs={"run_id": run})
    assert panel_url in page.content.decode()
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        body = client.get(panel_url, headers=FRAGMENT).content.decode()
    assert double.calls == [(run, None)]
    assert "&lt;script&gt;alert(1)&lt;/script&gt; relation does not exist" in body and "<script>alert" not in body
    assert reverse("platform:updates-logs-step", kwargs={"run_id": run, "step": "01"}) in body
    [event] = [record for record in caplog.records if getattr(record, "event", None) == "deployment.logs_read"]
    assert event.target_sysid == run


def test_a_step_is_asked_by_its_number_only(admin, monkeypatch):
    run = str(uuid4())
    double = agent(monkeypatch, answer=answer(run))
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-logs-step", kwargs={"run_id": run, "step": "01"})
    assert client.get(url, headers=FRAGMENT).status_code == 200 and double.calls == [(run, "01")]
    bad = reverse("platform:updates-logs-step", kwargs={"run_id": run, "step": "1x"})
    assert client.get(bad, headers=FRAGMENT).status_code == 404 and len(double.calls) == 1


def test_without_redaction_no_text_is_shown(admin, monkeypatch):
    run = str(uuid4())
    agent(monkeypatch, answer=answer(run, redaction="unavailable"))
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-logs-panel", kwargs={"run_id": run}), headers=FRAGMENT)
    assert "não enviou o texto" in body.content.decode() and "<pre" not in body.content.decode()


def test_an_old_agent_or_a_run_without_log_says_so(admin, monkeypatch):
    run = str(uuid4())
    agent(monkeypatch, refuse="not_found")
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-logs-panel", kwargs={"run_id": run}), headers=FRAGMENT)
    assert "atualize o agente" in body.content.decode()


def test_without_a_recent_authentication_the_region_asks_for_it(admin, monkeypatch):
    from skeleton.accounts import reauthentication

    run = str(uuid4())
    double = agent(monkeypatch, answer=answer(run))
    client = support.login(admin, password=PASSWORD, csrf=False)
    monkeypatch.setattr(reauthentication, "has_recent_authentication", lambda request, **options: False)
    body = client.get(reverse("platform:updates-logs-panel", kwargs={"run_id": run}), headers=FRAGMENT)
    assert "confirme sua senha" in body.content.decode() and double.calls == []


def test_an_agent_build_failure_links_its_log(admin, monkeypatch):
    from skeleton.system.deployment_client import AgentError
    from skeleton.web.platform import updates

    run = str(uuid4())
    error = AgentError("agent_build_failed", 409, [{"code": "agent_build_failed", "log_id": run}])
    assert updates.log_id_of(error) == run
    assert updates.log_id_of(AgentError("agent_build_failed", 409, [{"code": "x", "log_id": "../etc"}])) is None
    assert updates.log_id_of(AgentError("agent_build_failed", 409)) is None


def test_without_the_capability_the_log_is_refused(admin, monkeypatch):
    from tests.integration.test_platform_update_plans import PASSWORD as AUDITOR_PASSWORD
    from tests.integration.test_platform_update_plans import auditor_of

    run = str(uuid4())
    double = agent(monkeypatch, answer=answer(run))
    denied = support.login(auditor_of(admin, "logs-auditor@example.test"), password=AUDITOR_PASSWORD, csrf=False)
    for name, kwargs in (
        ("platform:updates-logs", {"run_id": run}),
        ("platform:updates-logs-panel", {"run_id": run}),
        ("platform:updates-logs-step", {"run_id": run, "step": "01"}),
    ):
        assert denied.get(reverse(name, kwargs=kwargs)).status_code == 403
    assert double.calls == []


def test_a_failed_agent_build_says_its_cause(admin):
    from skeleton.system.deployment_client import AgentError
    from skeleton.web.platform import updates

    detail = {"code": "agent_selfcheck_failed", "cause": "selfcheck_journal_unreadable"}
    text, notice = updates.error_text(AgentError("agent_selfcheck_failed", 409, [detail]))
    assert "não lê o registro de operações" in text and not notice
    unknown = {"code": "agent_build_failed", "cause": "something_new"}
    assert updates.error_text(AgentError("agent_build_failed", 409, [unknown]))[0] == str(
        updates.ERROR_TEXT["agent_build_failed"]
    )


def test_the_agent_card_says_why_the_new_agent_did_not_stay_up(admin, monkeypatch):
    from skeleton.system import releases
    from skeleton.web.platform import updates

    class Inventory:
        def __init__(self, boot_error):
            self.boot_error = boot_error

        def inventory(self):
            agent = {"version": "1.2.0", "fallback": "1.3.0-aaaaaaaaaaaa", "boot_error": self.boot_error}
            return {"generation": 3, "core": {"version": "0.8.0"}, "apps": [], "agent": agent}

        def update_status(self, **options):
            return {}

        def cluster(self):
            return {"mode": "single"}

    client = support.login(admin, password=PASSWORD, csrf=False)
    panel = reverse("platform:updates-panel-platform")
    cases = (
        (
            {"candidate": "1.3.0-aaaaaaaaaaaa", "version": "1.3.0", "reason": "start_failed", "code": "invalid_state"},
            "1.3.0 parou ao iniciar",
        ),
        (
            {"candidate": "1.3.0-aaaaaaaaaaaa", "reason": "start_unconfirmed", "code": "brand_new_code"},
            "Código: brand_new_code",
        ),
        ({"candidate": "1.3.0-aaaaaaaaaaaa", "reason": "anything", "code": "<b>x</b>"}, None),
    )
    for boot_error, shown in cases:
        double = Inventory(boot_error)
        monkeypatch.setattr(releases, "agent_client", lambda double=double: double)
        monkeypatch.setattr(updates, "agent_client", lambda double=double: double)
        body = client.get(panel, headers=FRAGMENT).content.decode()
        assert "no servidor" not in body.split("1.3.0-aaaaaaaaaaaa", 1)[1][:600]
        if shown is None:
            assert "parou ao iniciar" not in body and "<b>x</b>" not in body
        else:
            assert shown in body


def test_the_agent_card_says_what_the_last_start_did_with_the_variables(admin, monkeypatch):
    """#1237: names only; an invalid variable says which, and that the previous values stay."""
    from skeleton.system import releases
    from skeleton.web.platform import updates

    class Inventory:
        def __init__(self, reconciled):
            self.reconciled = reconciled

        def inventory(self):
            value = {"generation": 3, "core": {"version": "0.8.0"}, "apps": [], "agent": {"version": "1.2.0"}}
            return {**value, "config_reconcile": self.reconciled}

        def update_status(self, **options):
            return {}

        def cluster(self):
            return {"mode": "single"}

    client = support.login(admin, password=PASSWORD, csrf=False)
    panel = reverse("platform:updates-panel-platform")
    cases = (
        ({"changed": ["runtime.env"], "kept": ["health_host"], "error": None}, ("runtime.env", "health_host")),
        (
            {
                "changed": [],
                "kept": [],
                "error": "missing_bootstrap_variable",
                "variable": "SKELETON_RUNTIME_DATABASE_URL",
            },
            ("configuração anterior", "SKELETON_RUNTIME_DATABASE_URL", "Falta uma variável"),
        ),
        ({"changed": [], "kept": [], "error": None}, ()),
    )
    for reconciled, shown in cases:
        double = Inventory(reconciled)
        monkeypatch.setattr(releases, "agent_client", lambda double=double: double)
        monkeypatch.setattr(updates, "agent_client", lambda double=double: double)
        body = client.get(panel, headers=FRAGMENT).content.decode()
        for text in shown:
            assert text in body
        if not shown:
            assert "variáveis do ambiente" not in body
