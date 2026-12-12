"""The rescue console behind the deployment gate, as Django relays it (#1229).

No database and no session: the relay runs inside ``MaintenanceMiddleware``. The agent's side of
the exchange is in tests/unit/test_agent_rescue.py and the launcher's in
tests/unit/test_launcher_maintenance.py.
"""

import json

import pytest
from django.http import HttpResponse
from django.test import RequestFactory, override_settings

from skeleton.deployment import DeploymentInventory, MaintenanceMiddleware
from skeleton.system import rescue
from skeleton.system.deployment_client import AgentClient, AgentError

PREFIX = rescue.PREFIX
FORM = "application/x-www-form-urlencoded"
GOOD = {"status": 200, "headers": {"Content-Security-Policy": "default-src 'none'"}, "html": "<p>console</p>"}


class Agent:
    """What the agent's socket would answer to ``rescue_exchange``: records the request."""

    def __init__(self):
        self.requests, self.answer = [], GOOD

    def __call__(self, **request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """The middleware with an agent configured: ``(middleware, marker, agent, requests that passed)``."""
    agent, passed = Agent(), []
    monkeypatch.setattr(AgentClient, "rescue_exchange", lambda client, **request: agent(**request))
    marker = tmp_path / "maintenance"
    marker.touch()
    values = {
        "SKELETON_MAINTENANCE_MARKER": str(marker),
        "SKELETON_DEPLOYMENT_STATE": DeploymentInventory(0, {}, (), (), ()),
        "SKELETON_AGENT_SOCKET": str(tmp_path / "agent.sock"),
        "SKELETON_AGENT_TOKEN_FILE": str(tmp_path / "agent.token"),
    }
    with override_settings(**values):
        yield (
            MaintenanceMiddleware(lambda request: passed.append(request) or HttpResponse("active")),
            marker,
            agent,
            passed,
        )


def test_behind_the_marker_the_prefix_goes_to_the_agent_and_nothing_else_does(gate, subtests):
    middleware, _, agent, passed = gate
    factory = RequestFactory()
    with subtests.test(case="a read"):
        request = factory.get(PREFIX, {"r": "started_abort"})
        request.COOKIES = {"sessionid": "secret", "csrftoken": "other"}
        response = middleware(request)
        assert (response.status_code, response.content) == (200, b"<p>console</p>")
        assert response["Content-Security-Policy"] == "default-src 'none'"
        assert response["Cache-Control"] == "no-store" and response["X-Frame-Options"] == "DENY"
        assert response["Referrer-Policy"] == "no-referrer" and "Retry-After" not in response
        assert agent.requests == [
            {"method": "GET", "path": PREFIX + "?r=started_abort", "form": {}, "cookie": "", "secure": False}
        ]
        assert request.skeleton_maintenance_response is True  # One fixed label in metrics, never the path.
    with subtests.test(case="a form with the console's cookie over https"):
        request = factory.post(PREFIX + "run", "csrf=t&action=abort&acknowledge=", content_type=FORM, secure=True)
        request.COOKIES = {"sessionid": "secret", rescue.COOKIE: "abc.def"}
        assert middleware(request).status_code == 200
        assert agent.requests[-1] == {
            "method": "POST",
            "path": PREFIX + "run",
            "form": {"csrf": "t", "action": "abort", "acknowledge": ""},
            "cookie": "abc.def",
            "secure": True,
        }
        assert "secret" not in json.dumps(agent.requests)  # The site's session never leaves this process.
    with subtests.test(case="head"):
        response = middleware(factory.head(PREFIX))
        assert response.status_code == 200 and response.content == b"" and agent.requests[-1]["method"] == "GET"
    with subtests.test(case="a redirect with the session"):
        cookie = "skeleton_rescue=abc; Path=/deployment-rescue/; HttpOnly; SameSite=Strict"
        agent.answer = {"status": 303, "headers": {"Location": PREFIX, "Set-Cookie": cookie}, "html": ""}
        response = middleware(factory.post(PREFIX + "login", "code=x", content_type=FORM))
        assert (response.status_code, response["Location"], response["Set-Cookie"]) == (303, PREFIX, cookie)
        agent.answer = GOOD
    with subtests.test(case="every other path keeps the maintenance answer"):
        seen = len(agent.requests)
        page = middleware(factory.get("/platform/updates/"))
        assert page.status_code == 503 and f'href="{PREFIX}"' in page.content.decode()
        assert "Sou administrador" in page.content.decode() and page["Retry-After"] == "60"
        assert middleware(factory.post("/deployment-rescue-other/", "a=1", content_type=FORM)).status_code == 503
        api = middleware(factory.get("/api/v1/me/"))
        assert api.status_code == 503 and "deployment-rescue" not in api.content.decode()
        assert len(agent.requests) == seen
    assert passed == []


def test_what_is_not_a_console_form_never_reaches_the_agent(gate, subtests):
    middleware, _, agent, passed = gate
    factory = RequestFactory()
    refused = {
        "json": (factory.post(PREFIX + "run", "{}", content_type="application/json"), 415),
        "multipart": (factory.post(PREFIX + "run", {"action": "abort"}), 415),
        "over 64 KiB": (factory.post(PREFIX + "run", "a=" + "x" * rescue.MAX_FORM_BYTES, content_type=FORM), 413),
        "a repeated field": (factory.post(PREFIX + "run", "action=abort&action=restore", content_type=FORM), 400),
        "not utf-8": (factory.post(PREFIX + "run", b"a=\xff", content_type=FORM), 400),
        "too many fields": (
            factory.post(PREFIX + "run", "&".join(f"f{index}=1" for index in range(17)), content_type=FORM),
            400,
        ),
        "another method": (factory.put(PREFIX + "run", "a=1", content_type=FORM), 405),
        "delete": (factory.delete(PREFIX), 405),
    }
    for case, (request, status) in refused.items():
        with subtests.test(case=case):
            response = middleware(request)
            page = response.content.decode()
            assert response.status_code == status and "<p>console</p>" not in page
            assert f'href="{PREFIX}"' in page and "Tentar de novo" in page and response["Cache-Control"] == "no-store"
    with subtests.test(case="without the last slash"):
        response = middleware(factory.get(PREFIX.rstrip("/")))
        assert (response.status_code, response["Location"]) == (302, PREFIX)
    assert agent.requests == [] and passed == []


def test_only_the_agents_closed_answer_is_passed_on(gate, subtests):
    middleware, _, agent, _ = gate
    factory = RequestFactory()
    broken = {
        "another header": {**GOOD, "headers": {"X-Accel-Redirect": "/files/"}},
        "a header that breaks the line": {**GOOD, "headers": {"Location": "/a\r\nSet-Cookie: x=1"}},
        "a header that is not text": {**GOOD, "headers": {"Location": 1}},
        "another status": {**GOOD, "status": 500},
        "a status that is not a number": {**GOOD, "status": "200"},
        "a status that is a boolean": {**GOOD, "status": True},
        "a page that is not text": {**GOOD, "html": None},
        "an extra field": {**GOOD, "run": "id"},
        "a missing field": {"status": 200, "html": ""},
    }
    for case, value in broken.items():
        with subtests.test(case=case):
            agent.answer = value
            response = middleware(factory.get(PREFIX))
            assert response.status_code == 503 and "não está disponível" in response.content.decode()
            assert "X-Accel-Redirect" not in response and response.get("Set-Cookie") is None
    errors = {
        "an agent without the console": (AgentError("not_found", 404), 404, "ainda não oferece"),
        "a request the agent could not read": (AgentError("invalid_rescue_request", 400), 400, "não pôde ser lido"),
        "the agent is down": (AgentError("agent_unavailable"), 503, "não está disponível"),
        "the agent is busy": (AgentError("agent_busy"), 503, "não está disponível"),
        "a refused token": (AgentError("unauthorized", 401), 503, "não está disponível"),
    }
    for case, (error, status, text) in errors.items():
        with subtests.test(case=case):
            agent.answer = error
            response = middleware(factory.get(PREFIX))
            page = response.content.decode()
            assert response.status_code == status and text in page and error.code not in page
    with subtests.test(case="no agent configured"), override_settings(SKELETON_AGENT_SOCKET=None):
        seen = len(agent.requests)
        assert middleware(factory.get(PREFIX)).status_code == 503 and len(agent.requests) == seen


def test_with_the_gate_open_the_console_is_not_served(gate):
    middleware, marker, agent, passed = gate
    marker.unlink()
    factory = RequestFactory()
    for request in (factory.get(PREFIX), factory.post(PREFIX + "run", "action=abort", content_type=FORM)):
        response = middleware(request)
        assert (response.status_code, response["Location"]) == (302, "/platform/updates/")
    assert agent.requests == [] and passed == []
    assert middleware(factory.get("/deployment-rescue-other/")).content == b"active" and len(passed) == 1
