"""Restoring the last valid list of sources and of publishers from the platform pages (#1235)."""

import logging

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Restore-lists-Password!1235"


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="restore-lists@example.test", organization="restore-lists", name="Restore", password=PASSWORD
    )
    return user


class ListsAgent:
    """The agent's sources and publishers API, with a broken list; ``refuse`` makes restoring fail."""

    def __init__(self, *, sources_error=None, publishers_error=None, refuse=None):
        self.calls, self.refuse = [], refuse
        self.sources_listing = {
            "sources": [{"id": "official", "type": "url", "channels": ["stable"], "origin": "config"}],
            "publishers": ["skeleton"],
            "private_available": True,
            "default_token": False,
            "limit": 16,
            "error": sources_error,
        }
        self.publishers_listing = {
            "publishers": [],
            "history": [],
            "enabled": True,
            "limit": 16,
            "error": publishers_error,
        }

    def sources(self):
        return self.sources_listing

    def publishers(self):
        return self.publishers_listing

    def _restore(self, kind, actor_id):
        self.calls.append((kind, actor_id))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return self.sources_listing if kind == "sources" else self.publishers_listing

    def restore_sources(self, *, actor_id):
        return self._restore("sources", actor_id)

    def restore_publishers(self, *, actor_id):
        return self._restore("publishers", actor_id)


def agent(monkeypatch, **options):
    from skeleton.system import releases

    double = ListsAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


@pytest.mark.parametrize(
    ("page", "restore", "options"),
    [
        ("platform:updates-sources", "platform:updates-sources-restore", {"sources_error": "invalid_managed_sources"}),
        (
            "platform:updates-publishers",
            "platform:updates-publishers-restore",
            {"publishers_error": "invalid_managed_publishers"},
        ),
    ],
)
def test_a_broken_list_offers_the_restore_and_the_page_still_opens(admin, monkeypatch, page, restore, options):
    agent(monkeypatch, **options)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(page + "-panel"))
    body = response.content.decode()
    assert response.status_code == 200
    assert reverse(restore) in body
    assert "sources.json" not in body and "publishers.json" not in body  # Never "edit the file on the server".


def test_an_intact_list_offers_no_restore(admin, monkeypatch):
    agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    for page, restore in (
        ("platform:updates-sources", "platform:updates-sources-restore"),
        ("platform:updates-publishers", "platform:updates-publishers-restore"),
    ):
        assert reverse(restore) not in client.get(reverse(page + "-panel")).content.decode()


@pytest.mark.parametrize(
    ("restore", "page", "kind", "event"),
    [
        ("platform:updates-sources-restore", "platform:updates-sources", "sources", "deployment.sources_restored"),
        (
            "platform:updates-publishers-restore",
            "platform:updates-publishers",
            "publishers",
            "deployment.publishers_restored",
        ),
    ],
)
def test_restore_is_confirmed_then_asked_to_the_agent_and_logged(
    admin, monkeypatch, caplog, restore, page, kind, event
):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    confirmation = client.get(reverse(restore))
    assert confirmation.status_code == 200 and "quarentena" in confirmation.content.decode()
    assert double.calls == []
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.post(reverse(restore))
    assert response.status_code == 302 and response["Location"] == reverse(page)
    assert double.calls == [(kind, admin.pk)]
    assert any(getattr(record, "event", None) == event for record in caplog.records)


def test_a_refused_restore_is_said_on_the_page(admin, monkeypatch):
    agent(monkeypatch, refuse="managed_sources_valid")
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-sources-restore"), follow=True)
    assert "não há o que restaurar" in response.content.decode()


def test_restore_needs_a_post_with_csrf(admin, monkeypatch):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=True)
    assert client.post(reverse("platform:updates-sources-restore")).status_code == 403
    assert double.calls == []


def test_the_agent_panel_warns_about_files_set_aside(admin, monkeypatch):
    from skeleton.system import releases
    from skeleton.web.platform import updates

    class Inventory(ListsAgent):
        def __init__(self, quarantine):
            super().__init__()
            self.quarantine = quarantine

        def inventory(self):
            value = {"generation": 3, "core": {"version": "0.8.0"}, "apps": [], "agent": {"version": "1.2.0"}}
            return {**value, "quarantine": self.quarantine} if self.quarantine else value

        def update_status(self, **options):
            return {}

        def cluster(self):
            return {"mode": "single"}

    client = support.login(admin, password=PASSWORD, csrf=False)
    panel = reverse("platform:updates-panel-platform")
    for quarantine, shown in (({"count": 2, "last_at": "2026-12-12T10:00:00+00:00"}, True), (None, False)):
        double = Inventory(quarantine)
        monkeypatch.setattr(releases, "agent_client", lambda double=double: double)
        monkeypatch.setattr(updates, "agent_client", lambda double=double: double)
        body = client.get(panel, headers={"X-Skeleton-Fragment": "1"}).content.decode()
        assert ("arquivos de estado ilegíveis" in body) is shown
