"""Diagnóstico and the repairs on the platform pages (#1233, #1234): the agent's codes become sentences and actions."""

import logging

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Diagnostics-Password!1233"
FRAGMENT = {"X-Skeleton-Fragment": "1"}


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="diagnostics@example.test", organization="diagnostics", name="Diagnostics", password=PASSWORD
    )
    return user


def check(name, code="ok", severity="ok", remedy="none", **data):
    return {"check": name, "code": code, "severity": severity, "remedy": remedy, "data": data}


class DiagnosticsAgent:
    def __init__(self, checks=(), repairs=(), refuse=None, items=()):
        self.calls, self.checks, self.repair_rows, self.refuse, self.items = (
            [],
            list(checks),
            list(repairs),
            refuse,
            items,
        )

    def _refused(self):
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 404 if self.refuse == "not_found" else 409)

    def diagnostics(self):
        self.calls.append("diagnostics")
        self._refused()
        return {"checked_at": "2026-12-13T10:00:00+00:00", "checks": self.checks}

    def repairs(self):
        return {"repairs": self.repair_rows}

    def prune_listing(self):
        self.calls.append("prune_listing")
        return {"items": list(self.items), "bytes": sum(item.get("bytes", 0) for item in self.items)}

    def repair(self, kind, *, actor_id, plan_id=None):
        self.calls.append((kind, actor_id, plan_id))
        self._refused()
        return {"state": "started", "kind": kind}


def agent(monkeypatch, **options):
    from skeleton.system import releases

    double = DiagnosticsAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def test_the_page_loads_the_checks_in_a_region_problems_first_with_their_action(admin, monkeypatch):
    double = agent(
        monkeypatch,
        checks=[
            check("disk_space", free_mb=10),
            check("release_drift", "local_file_drift", "error", "repair_release"),
            check("disk_space", "low_disk_space", "warning", "prune", free_mb=900, minimum_mb=512),
            check("unknown", "<b>odd</b>", "error", "none"),
            check("services", "services_failed", "fatal", "restart_services"),
        ],
        repairs=[
            {"kind": "prune", "actor_id": str(admin.pk), "result": "done", "at": "2026-12-13T09:00:00+00:00"},
            {"kind": "repair_release", "actor_id": None, "result": "repair_release_mismatch", "at": "x"},
        ],
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates-diagnostics"))
    assert page.status_code == 200 and double.calls == []
    assert reverse("platform:updates-diagnostics-panel") in page.content.decode()
    body = client.get(reverse("platform:updates-diagnostics-panel"), headers=FRAGMENT).content.decode()
    assert "Restam 900 MB livres" in body and "512 MB" in body
    assert body.index("Reconstruir a versão em uso") < body.index("Restam 900 MB")  # Errors first.
    assert reverse("platform:updates-repair", kwargs={"kind": "release"}) in body
    assert reverse("platform:updates-prune") in body
    assert "&lt;b&gt;" not in body and "<b>odd" not in body  # A code outside the closed shape is dropped.
    assert "fatal" not in body and "services_failed" not in body
    assert "2 verificações pedem atenção" in body
    assert "diagnostics@example.test" in body  # Who asked the repair.
    assert "Concluído" in body and "Recusado" in body


def test_an_agent_from_before_the_diagnostics_says_to_update_it(admin, monkeypatch):
    agent(monkeypatch, refuse="not_found")
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-diagnostics-panel"), headers=FRAGMENT).content.decode()
    assert "anterior ao diagnóstico" in body


@pytest.mark.parametrize(
    ("slug", "kind", "sentence"),
    [
        ("release", "repair_release", "idêntico, arquivo por arquivo"),
        ("restart-services", "restart_services", "Web, worker e agendador"),
        ("cancel-preparation", "cancel_preparation", "comando que ela roda"),
        ("prune", "prune", "prazo de retenção"),
    ],
)
def test_each_repair_is_confirmed_then_asked_with_who_asked_and_logged(
    admin, monkeypatch, caplog, slug, kind, sentence
):
    double = agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-repair", kwargs={"kind": slug})
    confirmation = client.get(url)
    assert confirmation.status_code == 200 and sentence in confirmation.content.decode()
    assert double.calls == []
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.post(url)
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-diagnostics")
    assert double.calls == [(kind, admin.pk, None)]
    [event] = [record for record in caplog.records if getattr(record, "event", None) == "deployment.repair_requested"]
    assert event.reason_code == kind


def test_an_unknown_repair_a_refusal_and_csrf(admin, monkeypatch):
    double = agent(monkeypatch, refuse="recovery_or_operation_pending")
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert client.get(reverse("platform:updates-repair", kwargs={"kind": "shell"})).status_code == 404
    assert client.post(reverse("platform:updates-repair", kwargs={"kind": "shell"})).status_code == 404
    response = client.post(reverse("platform:updates-repair", kwargs={"kind": "restart-services"}), follow=True)
    assert response.status_code == 200 and double.calls == [("restart_services", admin.pk, None)]
    assert "recovery_or_operation_pending" not in response.content.decode()
    strict = support.login(admin, password=PASSWORD, csrf=True)
    assert strict.post(reverse("platform:updates-repair", kwargs={"kind": "release"})).status_code == 403
    assert len(double.calls) == 1


def test_the_prune_page_lists_names_and_sizes(admin, monkeypatch):
    agent(
        monkeypatch,
        items=[
            {"kind": "release", "name": "3-0f8fad5b", "bytes": 4096},
            {"kind": "backup", "name": "../../etc/passwd", "bytes": 1},
            {"kind": "anything", "name": "x", "bytes": 1},
        ],
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-prune-panel"), headers=FRAGMENT).content.decode()
    assert "3-0f8fad5b" in body and ("4,0" in body or "4.0" in body)
    assert "passwd" not in body and ">x<" not in body
    assert reverse("platform:updates-repair", kwargs={"kind": "prune"}) in body


def test_the_pages_need_the_capability(admin, monkeypatch):
    from tests.integration.test_platform_update_plans import PASSWORD as AUDITOR_PASSWORD
    from tests.integration.test_platform_update_plans import auditor_of

    double = agent(monkeypatch)
    auditor = auditor_of(admin, "diagnostics-auditor@example.test")
    denied = support.login(auditor, password=AUDITOR_PASSWORD, csrf=False)
    for name in ("platform:updates-diagnostics", "platform:updates-diagnostics-panel", "platform:updates-prune"):
        assert denied.get(reverse(name)).status_code == 403
    url = reverse("platform:updates-repair", kwargs={"kind": "release"})
    assert denied.get(url).status_code == 403 and denied.post(url).status_code == 403
    assert double.calls == []
