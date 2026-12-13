"""Ajustes do agente on the platform pages (#1238): value and origin, one form per key, CAS and history."""

import logging

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Agent-settings-Password!1238"
FRAGMENT = {"X-Skeleton-Fragment": "1"}
PAGE, PANEL = "platform:updates-agent-settings", "platform:updates-agent-settings-panel"


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="agent-settings@example.test", organization="agent-settings", name="Settings", password=PASSWORD
    )
    return user


class SettingsAgent:
    def __init__(self, refuse=None):
        self.calls, self.refuse, self.revision = [], refuse, 2
        self.values = {
            "auto_rollback": (True, "file"),
            "backup": ({"mode": "pg_dump", "restore_point": True}, "default"),
            "recovery_paths": (["/srv/media"], "screen"),
            "update_check_interval": (21600, "default"),
            "rehearsal_max_bytes": (2 * 1024**3, "default"),
        }

    def agent_settings(self):
        if self.refuse == "not_found":
            from skeleton.system.deployment_client import AgentError

            raise AgentError("not_found", 404)
        return {
            "revision": self.revision,
            "settings": [{"key": key, "value": value, "origin": origin} for key, (value, origin) in self.values.items()]
            + [{"key": "allow_version_jumps", "value": True, "origin": "file"}],
            "history": [
                {
                    "key": "recovery_paths",
                    "from": [],
                    "to": ["/srv/media"],
                    "actor_id": None,
                    "at": "2026-12-13T10:00:00+00:00",
                }
            ],
        }

    def set_agent_setting(self, *, key, value, revision, actor_id):
        self.calls.append((key, value, revision, actor_id))
        if self.refuse and self.refuse != "not_found":
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return self.agent_settings()


def agent(monkeypatch, **options):
    from skeleton.system import releases

    double = SettingsAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def test_the_page_shows_each_setting_its_origin_and_a_form_with_the_revision(admin, monkeypatch):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse(PAGE))
    assert page.status_code == 200 and double.calls == [] and reverse(PANEL) in page.content.decode()
    body = client.get(reverse(PANEL), headers=FRAGMENT).content.decode()
    for text in ("Rollback automático", "Ligado", "Arquivo do agente", "Esta tela", "Padrão", "/srv/media", "2048 MB"):
        assert text in body
    assert "allow_version_jumps" not in body  # Off the closed list: never shown.
    assert 'name="revision" value="2"' in body
    assert reverse("platform:updates-agent-setting", kwargs={"key": "auto_rollback"}) in body
    assert "Voltar ao arquivo do agente" in body  # recovery_paths comes from the screen.
    assert "Histórico de ajustes" in body and "→" in body


@pytest.mark.parametrize(
    ("key", "data", "value"),
    [
        ("auto_rollback", {"auto_rollback": "false"}, False),
        ("update_check_interval", {"update_check_interval": "0"}, 0),
        ("rehearsal_max_bytes", {"rehearsal_max_mb": "512"}, 512 * 1024 * 1024),
        ("recovery_paths", {"recovery_paths": "/srv/media\n\n/srv/uploads \n"}, ["/srv/media", "/srv/uploads"]),
        (
            "backup",
            {"backup_mode": "external", "acknowledge_continuous_backup": "on"},
            {"mode": "external", "restore_point": False, "acknowledge_continuous_backup": True},
        ),
        ("recovery_paths", {"reset": "1"}, None),
    ],
)
def test_a_setting_is_sent_with_the_revision_read_and_logged(admin, monkeypatch, caplog, key, data, value):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.post(reverse("platform:updates-agent-setting", kwargs={"key": key}), {"revision": 2, **data})
    assert response.status_code == 302 and response["Location"] == reverse(PAGE)
    assert double.calls == [(key, value, 2, admin.pk)]
    [event] = [record for record in caplog.records if getattr(record, "event", None) == "deployment.setting_changed"]
    assert event.reason_code == key


def test_invalid_values_a_conflict_and_unknown_keys(admin, monkeypatch):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-agent-setting", kwargs={"key": "backup"})
    page = client.post(url, {"revision": 2, "backup_mode": "external"}, follow=True).content.decode()
    assert "backup contínuo" in page and double.calls == []
    assert (
        client.post(
            reverse("platform:updates-agent-setting", kwargs={"key": "allow_version_jumps"}), {"revision": 2}
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("platform:updates-agent-setting", kwargs={"key": "auto_rollback"}), {"auto_rollback": "true"}
        ).status_code
        == 302
    )
    assert double.calls == []  # Without the revision, nothing reaches the agent.
    conflicted = agent(monkeypatch, refuse="settings_conflict")
    page = client.post(
        reverse("platform:updates-agent-setting", kwargs={"key": "auto_rollback"}),
        {"revision": 1, "auto_rollback": "false"},
        follow=True,
    ).content.decode()
    assert len(conflicted.calls) == 1 and "settings_conflict" not in page


def test_csrf_capability_and_an_old_agent(admin, monkeypatch):
    from tests.integration.test_platform_update_plans import PASSWORD as AUDITOR_PASSWORD
    from tests.integration.test_platform_update_plans import auditor_of

    double = agent(monkeypatch)
    url = reverse("platform:updates-agent-setting", kwargs={"key": "auto_rollback"})
    strict = support.login(admin, password=PASSWORD, csrf=True)
    assert strict.post(url, {"revision": 2, "auto_rollback": "false"}).status_code == 403
    auditor = auditor_of(admin, "agent-settings-auditor@example.test")
    denied = support.login(auditor, password=AUDITOR_PASSWORD, csrf=False)
    assert denied.get(reverse(PAGE)).status_code == 403 and denied.get(reverse(PANEL)).status_code == 403
    assert denied.post(url, {"revision": 2, "auto_rollback": "false"}).status_code == 403
    assert double.calls == []
    agent(monkeypatch, refuse="not_found")
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert "anterior aos ajustes" in client.get(reverse(PANEL), headers=FRAGMENT).content.decode()
