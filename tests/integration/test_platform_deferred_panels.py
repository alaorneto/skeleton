"""The update and nodes pages never wait for the agent: what it says arrives in panels (#1165)."""

from uuid import uuid4

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.accounts.platform import grant_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.system import releases
from skeleton.tenancy.context import request_context, system_context
from skeleton.web.platform import updates
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Deferred-panels-Password-2026!"
PAGES = ("platform:updates", "platform:updates-apps", "platform:nodes")
PANELS = {  # Each panel and the page it belongs to.
    "platform:updates-panel-platform": "platform:updates",
    "platform:updates-panel-cluster": "platform:updates",
    "platform:updates-panel-apps": "platform:updates-apps",
    "platform:nodes-panel": "platform:nodes",
}
FRAGMENT = {"X-Skeleton-Fragment": "1"}


class SilentAgent:
    """An agent that never answers: any call is a failure of the test, or the panel's error."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            raise releases.DeploymentUnavailable("down")

        return call


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="deferred-panels@example.test", organization="deferred-panels", name="Panels", password=PASSWORD
    )
    return user


@pytest.fixture
def agent(monkeypatch):
    double = SilentAgent()
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def test_the_pages_answer_without_asking_the_agent(admin, agent, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    for name in PAGES:
        with subtests.test(name):
            body = client.get(reverse(name)).content.decode()
            assert "data-deferred-url" in body and agent.calls == []


def test_a_panel_with_the_agent_down_says_so_and_offers_to_try_again(admin, agent, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    for name in PANELS:
        with subtests.test(name):
            response = client.get(reverse(name), headers=FRAGMENT)
            body = response.content.decode()
            assert response.status_code == 200 and "no-store" in response["Cache-Control"]
            assert "<html" not in body  # Only the panel, which site.js puts in place.
            if name != "platform:updates-panel-cluster":  # The cluster line just hides itself.
                assert "não respondeu" in body or "não está disponível" in body
    with subtests.test("the full-page fallback, without JavaScript, still has the platform layout"):
        body = client.get(reverse("platform:updates-panel-platform")).content.decode()
        assert "<html" in body and "data-deferred-retry" in body


def test_the_panels_keep_the_guard_of_their_page(admin, agent, subtests):
    """A panel answers whoever its page answers: anonymous goes to log in, the rest as the page."""
    from tests.integration.appearance_support import login as member_login
    from tests.integration.appearance_support import member

    with system_context(reason="test:deferred-panels-auditor"):
        auditor = create_identity(email="panels-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:deferred-panels"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    people = {
        "auditor": support.login(auditor, password=PASSWORD, csrf=False),
        "member": member_login(member("panels-member@example.test").email),
    }
    for name, page in PANELS.items():
        with subtests.test(f"anonymous: {name}"):
            response = Client().get(reverse(name), headers=FRAGMENT)
            assert response.status_code == 302 and response["Location"].startswith(reverse("account_login"))
        for who, client in people.items():
            with subtests.test(f"{who}: {name}"):
                expected = client.get(reverse(page)).status_code
                assert client.get(reverse(name), headers=FRAGMENT).status_code == expected
    with subtests.test("who may not operate updates never reaches the agent through a panel"):
        agent.calls.clear()
        for name in (
            "platform:updates-panel-platform",
            "platform:updates-panel-cluster",
            "platform:updates-panel-apps",
        ):
            assert people["auditor"].get(reverse(name), headers=FRAGMENT).status_code == 403
        assert agent.calls == []


def test_a_malformed_target_never_reaches_the_agent(admin, agent):
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-panel-platform-target", args=["not a version!"])
    response = client.get(url, headers=FRAGMENT)
    assert response.status_code == 404 and agent.calls == []
