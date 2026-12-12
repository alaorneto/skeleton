"""Resgate in /platform/updates/ (#1230) and the agent's own restart and rollback (#1231).

The agent keeps the rescue codes and decides who enters its console; the platform only asks for a
code (shown once), lists the valid ones without their values, revokes them and ends the sessions.
"""

import logging
from uuid import uuid4

import pytest
from django.urls import reverse

from skeleton.system import releases
from skeleton.system.deployment_client import AgentError
from skeleton.web.platform import updates
from tests import support
from tests.integration.test_platform_update_plans import PASSWORD, admin, auditor_of, plan, record, state  # noqa: F401

pytestmark = pytest.mark.usefixtures("skeleton_db")
FRAGMENT = {"X-Skeleton-Fragment": "1"}
CODE = "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY-Z2345"
TICKET = "eyJraW5kIjoiYXBwcm92ZXIifQ.c2lnbmF0dXJl"
PAGE, PANEL = "platform:updates-rescue", "platform:updates-rescue-panel"
GENERATE, REVOKE, SESSIONS = (
    "platform:updates-rescue-code",
    "platform:updates-rescue-revoke",
    "platform:updates-rescue-sessions",
)


class RescueAgent:
    """The agent's rescue API, recorded; ``refuse`` makes every call fail with that code."""

    def __init__(self, *, codes=(), events=(), refuse=None, ticket=None, agent=None):
        self.calls, self.refuse = [], refuse
        self.codes, self.events = list(codes), list(events)
        self.ticket = (
            ticket
            if ticket is not None
            else {
                "name": "skeleton_rescue",
                "value": TICKET,
                "path": "/deployment-rescue/",
                "max_age": 86400,
            }
        )
        self.agent = agent or {"version": "1.2.0", "self_update": True, "protocol": "1.0", "features": ["rescue"]}

    def _call(self, *call):
        self.calls.append(call)
        if self.refuse:
            raise AgentError(self.refuse, 404 if self.refuse == "not_found" else 409)

    def rescue_codes(self):
        self._call("rescue_codes")
        return {"codes": self.codes, "events": self.events, "limit": 5, "days": 7}

    def add_rescue_code(self, *, actor_id):
        self._call("add_rescue_code", actor_id)
        return {
            "id": "0a1b2c3d",
            "code": CODE,
            "created_at": "2026-12-12T10:00:00+00:00",
            "expires_at": "2026-12-19T10:00:00+00:00",
        }

    def revoke_rescue_code(self, code_id, *, actor_id):
        self._call("revoke_rescue_code", code_id, actor_id)
        return {"codes": []}

    def revoke_rescue_sessions(self, *, actor_id):
        self._call("revoke_rescue_sessions", actor_id)
        return {"state": "revoked"}

    def rescue_ticket(self, operation_id, *, actor_id):
        self._call("rescue_ticket", str(operation_id), actor_id)
        return self.ticket

    def agent_restart(self):
        self._call("agent_restart")
        return {"state": "restarting"}

    def agent_rollback(self):
        self._call("agent_rollback")
        return {"state": "restarting"}

    def inventory(self):
        return {"generation": 3, "core": {"version": "0.8.0"}, "apps": [], "agent": self.agent}

    def update_status(self, **options):
        return {}

    def cluster(self):
        return {"mode": "single"}

    def submit(self, **values):
        self.calls.append(("submit", values["operation_id"]))
        raise OSError("The delivery is not what these tests look at.")


def rescue_agent(monkeypatch, **options):
    double = RescueAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def stale(client):
    """The same session, authenticated long ago."""
    session = client.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    return client


def security_events(caplog, prefix="deployment."):
    return [record for record in caplog.records if getattr(record, "event", "").startswith(prefix)]


def test_the_tab_explains_the_console_without_asking_the_agent(admin, monkeypatch, subtests):  # noqa: F811
    double = rescue_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(PAGE))
    body = response.content.decode()
    with subtests.test("the page"):
        assert response.status_code == 200 and double.calls == []
        assert "http://testserver/deployment-rescue/" in body and reverse(PANEL) in body
        assert 'aria-current="page"' in body and ">Resgate<" in body
    with subtests.test("the tab is among the platform's"):
        assert reverse(PAGE) in client.get(reverse("platform:updates")).content.decode()
    with subtests.test("without the capability"):
        denied = support.login(auditor_of(admin, "rescue-auditor@example.test"), password=PASSWORD, csrf=False)
        for name in (
            PAGE,
            PANEL,
            REVOKE,
            SESSIONS,
            "platform:updates-agent-restart",
            "platform:updates-agent-rollback",
        ):
            assert denied.get(reverse(name)).status_code == 403
        for name in (GENERATE, REVOKE, SESSIONS, "platform:updates-agent-restart", "platform:updates-agent-rollback"):
            assert denied.post(reverse(name), {"id": "0a1b2c3d"}).status_code == 403
        assert double.calls == []


def test_the_panel_lists_the_codes_without_values_and_what_happened(admin, monkeypatch, subtests):  # noqa: F811
    codes = [
        {"id": "0a1b2c3d", "created_at": "2026-12-10T10:00:00+00:00", "expires_at": "2026-12-17T10:00:00+00:00"},
        {"id": "not an id", "created_at": "x", "expires_at": "x", "sha256": "f" * 64},
    ]
    events = [
        {"at": "2026-12-11T10:00:00+00:00", "event": "code_added", "code_id": "0a1b2c3d", "actor_id": str(admin.pk)},
        {"at": "2026-12-11T11:00:00+00:00", "event": "action_failed", "action": "restore", "result": "restore_failed"},
        {"at": "2026-12-11T12:00:00+00:00", "event": "invented", "result": "<script>"},
    ]
    double = rescue_agent(monkeypatch, codes=codes, events=events)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(PANEL), headers=FRAGMENT)
    body = response.content.decode()
    with subtests.test("only the panel"):
        assert response.status_code == 200 and "<html" not in body and "no-store" in response["Cache-Control"]
        assert double.calls == [("rescue_codes",)]
    with subtests.test("the codes by id, never a value or a hash"):
        assert "0a1b2c3d" in body and "f" * 64 not in body and "not an id" not in body
        assert reverse(REVOKE) + "?id=0a1b2c3d" in body
    with subtests.test("the history names who and what, only from the closed sets"):
        assert "Código gerado" in body and admin.email in body
        assert "Ação falhou" in body and "restaurar o backup" in body and "restore_failed" in body
        assert "invented" not in body and "script" not in body
    with subtests.test("at the limit, no new code"):
        full = [{"id": f"{n:08x}", "created_at": "", "expires_at": ""} for n in range(5)]
        rescue_agent(monkeypatch, codes=full)
        assert response.context["can_generate"] is True and " disabled" not in body
        at_limit = client.get(reverse(PANEL), headers=FRAGMENT)
        assert at_limit.context["can_generate"] is False and " disabled" in at_limit.content.decode()
    with subtests.test("empty"):
        rescue_agent(monkeypatch)
        body = client.get(reverse(PANEL), headers=FRAGMENT).content.decode()
        assert "Nenhum código de resgate válido" in body and "Nada aconteceu no console" in body


def test_an_agent_without_the_console_or_down_says_so_in_the_panel(admin, monkeypatch, subtests):  # noqa: F811
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("an agent from before the console"):
        rescue_agent(monkeypatch, refuse="not_found")
        body = client.get(reverse(PANEL), headers=FRAGMENT).content.decode()
        assert "anterior ao console de resgate" in body and "Gerar código" not in body
    with subtests.test("the agent down"):
        monkeypatch.setattr(
            releases, "agent_client", lambda: (_ for _ in ()).throw(releases.DeploymentUnavailable("x"))
        )
        body = client.get(reverse(PANEL), headers=FRAGMENT).content.decode()
        assert "data-deferred-retry" in body and "Gerar código" not in body


def test_a_code_is_shown_once_and_never_logged(admin, monkeypatch, caplog, subtests):  # noqa: F811
    double = rescue_agent(monkeypatch)
    url = reverse(GENERATE)
    with subtests.test("without CSRF"):
        assert support.login(admin, password=PASSWORD).post(url).status_code == 403
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("only by POST"):
        assert client.get(url).status_code == 405
    with subtests.test("without a recent authentication"):
        assert stale(client).post(url)["Location"].startswith(reverse("account_reauthenticate"))
        assert double.calls == []
    client = support.login(admin, password=PASSWORD, csrf=False)
    with caplog.at_level(logging.INFO):
        response = client.post(url)
    body = response.content.decode()
    with subtests.test("the code, in this answer only"):
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert CODE in body and "http://testserver/deployment-rescue/" in body
        assert double.calls == [("add_rescue_code", admin.pk)]
        assert CODE not in client.get(reverse(PAGE)).content.decode()
        assert CODE not in str(dict(client.session.items()))
    with subtests.test("the log has the id, never the code"):
        events = security_events(caplog, "deployment.rescue_code_added")
        assert len(events) == 1 and events[0].reason_code == "0a1b2c3d"
        assert all(CODE not in record.getMessage() and CODE not in str(record.__dict__) for record in caplog.records)
    with subtests.test("a refusal goes back to the tab with its sentence"):
        rescue_agent(monkeypatch, refuse="rescue_code_limit")
        response = client.post(url, follow=True)
        assert response.redirect_chain[-1][0] == reverse(PAGE)
        assert "Já existem cinco códigos de resgate válidos" in response.content.decode()
    with subtests.test("an answer without a code is an error, not a blank page"):
        double = rescue_agent(monkeypatch)
        double.add_rescue_code = lambda *, actor_id: {"id": "0a1b2c3d"}
        assert client.post(url).status_code == 302


def test_revoking_a_code_and_ending_the_sessions_ask_first(admin, monkeypatch, caplog, subtests):  # noqa: F811
    double = rescue_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("the confirmation names the code and asks nothing of the agent"):
        response = client.get(reverse(REVOKE), {"id": "0a1b2c3d"})
        assert response.status_code == 200 and "0a1b2c3d" in response.content.decode() and double.calls == []
        assert client.get(reverse(REVOKE), {"id": "../etc"}).status_code == 404
        assert client.post(reverse(REVOKE), {"id": "../etc"}).status_code == 400
    with subtests.test("without a recent authentication"):
        other = stale(support.login(admin, password=PASSWORD, csrf=False))
        assert other.post(reverse(REVOKE), {"id": "0a1b2c3d"})["Location"].startswith(reverse("account_reauthenticate"))
        assert other.post(reverse(SESSIONS))["Location"].startswith(reverse("account_reauthenticate"))
        assert double.calls == []
    with subtests.test("revoked"), caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.post(reverse(REVOKE), {"id": "0a1b2c3d"}, follow=True)
        assert double.calls == [("revoke_rescue_code", "0a1b2c3d", admin.pk)]
        assert "Código de resgate revogado." in response.content.decode()
        assert [event.reason_code for event in security_events(caplog, "deployment.rescue_code_revoked")] == [
            "0a1b2c3d"
        ]
    with subtests.test("a code that is already gone is not an error"):
        rescue_agent(monkeypatch, refuse="not_found")
        response = client.post(reverse(REVOKE), {"id": "0a1b2c3d"}, follow=True)
        assert "já tinha sido usado, revogado ou vencido" in response.content.decode()
    with subtests.test("every session ends, and this browser forgets its own"):
        double = rescue_agent(monkeypatch)
        assert "Encerrar sessões" in client.get(reverse(SESSIONS)).content.decode() and double.calls == []
        response = client.post(reverse(SESSIONS))
        assert response.status_code == 302 and double.calls == [("revoke_rescue_sessions", admin.pk)]
        cookie = response.cookies["skeleton_rescue"]
        assert cookie.value == "" and cookie["path"] == "/deployment-rescue/" and cookie["max-age"] == 0


def approve(client, row):
    data = {"revision": row.revision, "plan_digest": row.plan_digest}
    return client.post(reverse("platform:updates-operation", args=[row.pk]), data)


def test_who_approves_gets_the_session_of_the_console(admin, monkeypatch, caplog, subtests):  # noqa: F811
    row = record(admin, monkeypatch, plan(str(uuid4())))
    double = rescue_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("a confirmation of another plan gives nothing"):
        response = client.post(
            reverse("platform:updates-operation", args=[row.pk]), {"revision": 1, "plan_digest": "0"}
        )
        assert "skeleton_rescue" not in response.cookies and double.calls == []
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = approve(client, row)
    with subtests.test("the cookie reaches only the console, never a script"):
        assert response.status_code == 302 and state(row) != "preview"
        assert ("rescue_ticket", str(row.pk), admin.pk) in double.calls
        cookie = response.cookies["skeleton_rescue"]
        assert cookie.value == TICKET and cookie["path"] == "/deployment-rescue/" and cookie["max-age"] == 86400
        assert cookie["httponly"] is True and cookie["samesite"] == "Strict" and not cookie["secure"]
    with subtests.test("the log names the operation, never the ticket"):
        events = security_events(caplog, "deployment.rescue_ticket_issued")
        assert len(events) == 1 and events[0].target_sysid == str(row.pk)
        assert all(TICKET not in str(record.__dict__) for record in caplog.records)
        assert TICKET not in str(dict(client.session.items()))
    with subtests.test("the operation page says where to go if the site stays in maintenance"):
        double.operation = lambda operation_id: (_ for _ in ()).throw(OSError("down"))
        body = client.get(reverse("platform:updates-operation", args=[row.pk])).content.decode()
        assert "/deployment-rescue/" in body and reverse(PAGE) in body


def test_over_https_the_cookie_is_secure(admin, monkeypatch):  # noqa: F811
    row = record(admin, monkeypatch, plan(str(uuid4())))
    rescue_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    data = {"revision": row.revision, "plan_digest": row.plan_digest}
    response = client.post(reverse("platform:updates-operation", args=[row.pk]), data, secure=True)
    assert response.cookies["skeleton_rescue"]["secure"] is True


@pytest.mark.parametrize(
    "ticket",
    [
        "refused",
        {},
        {"name": "sessionid", "value": TICKET, "path": "/deployment-rescue/", "max_age": 60},
        {"name": "skeleton_rescue", "value": TICKET, "path": "/", "max_age": 60},
        {"name": "skeleton_rescue", "value": "a b; Path=/", "path": "/deployment-rescue/", "max_age": 60},
        {"name": "skeleton_rescue", "value": TICKET, "path": "/deployment-rescue/", "max_age": 10**9},
        {"name": "skeleton_rescue", "value": TICKET, "path": "/deployment-rescue/", "max_age": True},
    ],
)
def test_the_approval_never_depends_on_the_ticket(admin, monkeypatch, ticket):  # noqa: F811
    row = record(admin, monkeypatch, plan(str(uuid4())))
    if ticket == "refused":
        double = rescue_agent(monkeypatch)
        double.rescue_ticket = lambda operation_id, *, actor_id: (_ for _ in ()).throw(AgentError("not_found", 404))
    else:
        rescue_agent(monkeypatch, ticket=ticket)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = approve(client, row)
    assert response.status_code == 302 and "skeleton_rescue" not in response.cookies
    assert state(row) != "preview"  # Approved all the same: an old or silent agent only means no cookie.


def test_the_agent_card_restarts_and_rolls_the_agent_back(admin, monkeypatch, caplog, subtests):  # noqa: F811
    panel = reverse("platform:updates-panel-platform")
    restart, rollback = reverse("platform:updates-agent-restart"), reverse("platform:updates-agent-rollback")
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("an agent from before these routes offers neither"):
        rescue_agent(monkeypatch, agent={"version": "1.1.0", "self_update": True, "protocol": "1.0"})
        body = client.get(panel, headers=FRAGMENT).content.decode()
        assert restart not in body and rollback not in body
    with subtests.test("restart always, rollback only with a previous version"):
        rescue_agent(monkeypatch)
        body = client.get(panel, headers=FRAGMENT).content.decode()
        assert restart in body and rollback not in body
        previous = {
            "version": "1.2.0",
            "self_update": True,
            "protocol": "1.0",
            "features": ["rescue"],
            "previous": "1.1.0",
        }
        double = rescue_agent(monkeypatch, agent=previous)
        body = client.get(panel, headers=FRAGMENT).content.decode()
        assert rollback in body and "Voltar o agente para 1.1.0" in body
    with subtests.test("each asks first"):
        for url, text in ((restart, "Reiniciar o agente"), (rollback, "Voltar o agente à versão anterior")):
            assert text in client.get(url).content.decode()
        assert double.calls == []
    with subtests.test("without CSRF or a recent authentication"):
        assert support.login(admin, password=PASSWORD).post(restart).status_code == 403
        other = stale(support.login(admin, password=PASSWORD, csrf=False))
        for url in (restart, rollback):
            assert other.post(url)["Location"].startswith(reverse("account_reauthenticate"))
        assert double.calls == []
    with subtests.test("done, and logged"), caplog.at_level(logging.INFO, logger="skeleton.security"):
        for url in (restart, rollback):
            response = client.post(url)
            assert response.status_code == 302 and response["Location"] == reverse("platform:updates")
        assert double.calls == [("agent_restart",), ("agent_rollback",)]
        names = [record.event for record in security_events(caplog, "deployment.agent_")]
        assert names == ["deployment.agent_restart_requested", "deployment.agent_rollback_requested"]
    with subtests.test("a refusal is a sentence on the page"):
        rescue_agent(monkeypatch, refuse="agent_rollback_unavailable")
        body = client.post(rollback, follow=True).content.decode()
        assert "não guarda uma versão anterior" in body
