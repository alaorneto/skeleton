"""The platform's overview (#1491): what needs the administrator by severity, and the agent's part after."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from skeleton.accounts.services import bootstrap_identity
from skeleton.jobs.models import Job
from skeleton.system import releases
from skeleton.system.deployment_client import sanitize_cluster
from skeleton.system.models import DeploymentOperation
from skeleton.tenancy.context import request_context, system_context
from skeleton.web.platform import updates
from tests import support

PASSWORD = "Platform-overview-Password-2026!"
FRAGMENT = {"X-Skeleton-Fragment": "1"}


@pytest.fixture
def platform(skeleton_db, settings):
    settings.SKELETON_AGENT_SOCKET = "/run/agent.sock"
    admin, organization = bootstrap_identity(
        email="root@overview.example.test", organization="overview-root", name="Root", password=PASSWORD
    )
    return admin, organization, support.login(admin, password=PASSWORD, csrf=False)


def operation(admin, state, component="org.example.notes", version="2.1.0"):
    digest = "d" * 64
    with request_context(actor=admin, request_id=uuid4(), source="test:overview"):
        return DeploymentOperation.objects.create(
            operation="core_update" if component == "django-skeleton" else "update",
            state=state,
            stage=state,
            expected_generation=1,
            plan={
                "action": "core_update" if component == "django-skeleton" else "update",
                "artifacts": [digest],
                "components": [{"component_id": component, "version": version, "digest": digest}],
            },
            plan_digest="c" * 64,
        )


def titles(client):
    page = client.get(reverse("platform:overview"))
    assert page.status_code == 200
    return [(item["tone"], str(item["title"])) for item in page.context["items"]], page


def test_nothing_pending_says_so_and_never_asks_the_agent(platform, monkeypatch):
    _, _, client = platform

    def refuse():
        raise AssertionError("the page waited for the agent")

    monkeypatch.setattr(releases, "agent_client", refuse)
    monkeypatch.setattr(updates, "agent_client", refuse)
    items, page = titles(client)
    html = page.content.decode()
    assert items == [] and "Tudo certo" in html and "nada precisa de você agora" in html
    assert reverse("platform:overview-state") in html  # The agent's part loads after.


def test_what_needs_the_administrator_comes_by_severity(platform):
    from skeleton.accounts.models import ErasureRequest

    admin, organization, client = platform
    failed = operation(admin, "failed")
    ready = operation(admin, "preview", component="django-skeleton", version="0.29.0")
    with system_context(reason="test:overview-jobs"):
        Job.objects.create(job_type="system.default_apps", state=Job.State.DEAD, run_after=timezone.now())
    with request_context(actor=admin, request_id=uuid4(), source="test:overview-erasure"):
        ErasureRequest(user_id=admin.pk).save()
    items, page = titles(client)
    assert [tone for tone, _ in items] == ["danger", "danger", "warning", "brand"]
    assert "org.example.notes 2.1.0" in items[0][1] and items[1][1] == "1 job esgotado"
    assert "0.29.0" in items[3][1]
    html = page.content.decode()
    assert "&lt;time" not in html
    assert "4 assuntos precisam de você, 2 com urgência" in " ".join(html.split())
    assert reverse("platform:updates-operation", args=[failed.pk]) in html
    assert reverse("platform:updates-operation", args=[ready.pk]) in html
    # The same app updated later: the failure no longer asks for anything.
    operation(admin, "succeeded")
    assert not any("falhou" in title for _, title in titles(client)[0])


def test_an_old_failure_stays_only_in_the_history(platform, monkeypatch):
    from skeleton.web.platform import overview_views

    admin, _, client = platform
    operation(admin, "failed")
    assert titles(client)[0]
    later = timezone.now() + timedelta(days=overview_views.FAILED_DAYS + 1)
    monkeypatch.setattr(overview_views.timezone, "now", lambda: later)
    row = DeploymentOperation.objects.get()
    assert overview_views._failed_operations([row]) == []


def test_the_state_region_reads_nodes_disk_and_services(platform, monkeypatch):
    _, _, client = platform
    node = {"role": "candidate", "release": "gen-7", "generation": 7, "agent_version": "0.9.0", "services": {}}
    cluster = {
        "mode": "cluster",
        "node_id": "no-1",
        "primary": {"node_id": "no-1", "epoch": 3},
        "nodes": [
            {**node, "node_id": "no-1", "alive": True, "heartbeat_age_s": 2.0},
            {**node, "node_id": "no-3", "alive": False, "heartbeat_age_s": 2400.0},
        ],
    }
    checks = [
        {"check": "disk_space", "code": "low_disk_space", "severity": "warning", "remedy": "prune"}
        | {"data": {"free_mb": 900, "minimum_mb": 500}},
        {"check": "services", "code": "ok", "severity": "ok", "remedy": "none", "data": {}},
        {"check": "database", "code": "ok", "severity": "ok", "remedy": "none", "data": {}},
    ]
    double = SimpleNamespace(
        cluster=lambda: sanitize_cluster(cluster), diagnostics=lambda: {"checks": checks}, update_status=lambda: {}
    )
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    url = reverse("platform:overview-state")
    html = client.get(url, headers=FRAGMENT).content.decode()
    assert "1 de 2 com sinal" in html and "no-3" in html and "Restam 900 MB" in html and "Tudo funcionando" in html
    assert "<h1>" in client.get(url).content.decode()  # Without JavaScript, a page of its own.

    def down():
        raise OSError("socket missing")

    double.cluster = down
    silent = client.get(url, headers=FRAGMENT)
    assert silent.status_code == 200 and "O site continua no ar" in silent.content.decode()
