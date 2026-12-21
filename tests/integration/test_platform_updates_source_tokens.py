"""The read token of a private source in /platform/updates/sources/ (#1043): write-only, never shown."""

import logging

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Source-tokens-Password!1043"
TOKEN = "github_pat_page-secret-0123456789"
URL = "platform:updates-sources"


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="source-tokens@example.test", organization="source-tokens", name="Tokens", password=PASSWORD
    )
    return user


class TokensAgent:
    """The agent's sources API, recorded; ``probe`` is what reading the saved source answers."""

    def __init__(self, *, rows=(), probe=None, default_token=False):
        self.calls = []
        self.probe = probe or {"id": "acme-apps", "state": "available", "error_code": None}
        self.listing = {
            "sources": list(rows),
            "publishers": ["skeleton", "acme"],
            "private_available": True,
            "default_token": default_token,
            "limit": 16,
        }

    def sources(self):
        return self.listing

    def set_source(self, **values):
        self.calls.append(("set", values))
        return self.listing

    def probe_source(self, source_id):
        self.calls.append(("probe", source_id))
        return self.probe

    def remove_source(self, source_id, *, actor_id):
        self.calls.append(("remove", source_id, actor_id))
        return self.listing


def tokens_agent(monkeypatch, **options):
    from skeleton.system import releases

    double = TokensAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def data(**changes):
    values = {
        "source_id": "acme-apps",
        "repository": "acme/apps",
        "publisher": "acme",
        "channel": "stable",
        "private": "on",
        "token": TOKEN,
        **changes,
    }
    return {key: value for key, value in values.items() if value is not None}


MANAGED = {
    "id": "acme-apps",
    "type": "github",
    "github": "acme/apps",
    "publisher": "acme",
    "channels": ["stable"],
    "private": True,
    "origin": "managed",
    "problem": None,
    "token": {"own": True, "uses": "source", "changed_at": "2026-11-30T10:00:00+00:00", "changed_by": None},
    "last_check": {"state": "unavailable", "error_code": "github_token_rejected", "checked_at": None},
}


@pytest.mark.parametrize("tab", ["sources", "publishers"])
def test_initial_get_is_independent_of_the_agent_and_panel_can_retry(admin, monkeypatch, tab):
    from skeleton.system import releases

    agent = TokensAgent()
    agent.publishers = lambda: {"publishers": [], "enabled": True}
    reads = []

    def intermittent():
        reads.append(tab)
        if len(reads) == 1:
            raise releases.DeploymentUnavailable("unavailable")
        return agent

    monkeypatch.setattr(releases, "agent_client", intermittent)
    client = support.login(admin, password=PASSWORD, csrf=False)
    route = f"platform:updates-{tab}"
    query = {"edit": "acme-apps"} if tab == "sources" else {}
    panel = reverse(route + "-panel", query=query)
    page = client.get(reverse(route), query)
    assert page.status_code == 200 and panel in page.content.decode() and not reads
    headers = {"X-Skeleton-Fragment": "1"}
    error = client.get(panel, headers=headers)
    assert error["X-Skeleton-Fragment"] == "1"
    assert "Tentar de novo" in error.content.decode() and panel in error.content.decode()
    success = client.get(panel, headers=headers)
    assert success["X-Skeleton-Fragment"] == "1"
    assert '<form method="post"' in success.content.decode() and TOKEN not in success.content.decode()
    assert reads == [tab, tab]


def test_source_revalidates_the_publishers_after_loading_the_form(admin, monkeypatch):
    agent = tokens_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert client.get(reverse(URL + "-panel")).status_code == 200
    agent.listing["publishers"] = ["skeleton"]
    response = client.post(reverse(URL), data())
    assert response.status_code == 400 and not agent.calls and TOKEN not in response.content.decode()


def test_the_token_field_is_write_only(admin, monkeypatch):
    tokens_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse(URL + "-panel")).content.decode()
    assert 'type="password"' in body and 'name="token"' in body and 'autocomplete="off"' in body
    response = client.post(reverse(URL), data(private=None))  # A token without "private": refused.
    assert response.status_code == 400 and TOKEN not in response.content.decode()


def test_saving_hands_the_token_once_then_reads_the_repository(admin, monkeypatch, caplog):
    double = tokens_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.post(reverse(URL), data(), follow=True)
    assert response.status_code == 200
    assert double.calls == [
        (
            "set",
            {
                "id": "acme-apps",
                "github": "acme/apps",
                "publisher": "acme",
                "channels": ["stable"],
                "private": True,
                "actor_id": admin.pk,
                "token": TOKEN,
                "remove_token": False,
            },
        ),
        ("probe", "acme-apps"),
    ]
    body = response.content.decode()
    assert "leu o repositório" in body and TOKEN not in body
    events = [record for record in caplog.records if getattr(record, "event", "") == "deployment.source_token_changed"]
    assert len(events) == 1 and events[0].reason_code == "acme-apps" and events[0].outcome == "replaced"
    assert all(TOKEN not in str(record.__dict__) for record in caplog.records)


def test_a_refused_token_is_said_without_the_value(admin, monkeypatch):
    tokens_agent(monkeypatch, probe={"id": "acme-apps", "state": "unavailable", "error_code": "github_token_rejected"})
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.post(reverse(URL), data(), follow=True).content.decode()
    assert "a leitura do repositório falhou" in body and "recusou o token" in body and TOKEN not in body


def test_the_list_says_whether_a_source_has_a_token_and_the_last_read(admin, monkeypatch):
    tokens_agent(monkeypatch, rows=[MANAGED], default_token=True)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse(URL + "-panel")).content.decode()
    assert "Token próprio" in body and "recusou o token" in body and "token padrão" in body
    assert reverse(URL) + "?edit=acme-apps" in body


def test_editing_keeps_or_removes_the_token_without_showing_it(admin, monkeypatch):
    double = tokens_agent(monkeypatch, rows=[MANAGED])
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(URL + "-panel") + "?edit=acme-apps")
    form = response.context["source_form"]
    assert form.initial["repository"] == "acme/apps" and form.initial["private"] is True
    assert "remove_token" in form.fields and 'value="' + TOKEN not in response.content.decode()
    client.post(reverse(URL), data(token=None))
    assert double.calls[-2][1]["token"] is None and double.calls[-2][1]["remove_token"] is False
    client.post(reverse(URL), data(token=None, remove_token="on"))
    assert double.calls[-2][1]["remove_token"] is True
    assert client.post(reverse(URL), data(remove_token="on")).status_code == 400


def test_a_token_change_needs_a_recent_authentication(admin, monkeypatch):
    double = tokens_agent(monkeypatch)
    strict = support.login(admin, password=PASSWORD)
    assert strict.post(reverse(URL), data()).status_code == 403  # No CSRF token.
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(reverse(URL), {**data(), "csrfmiddlewaretoken": strict.cookies["csrftoken"].value})
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    assert TOKEN not in response["Location"]
    assert double.calls == []
