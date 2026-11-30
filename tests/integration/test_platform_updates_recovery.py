"""The recovery of a failed operation from the updates page (#1005): the guard of an approval."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.urls import reverse

from skeleton.system import releases
from skeleton.system.models import DeploymentOperation
from skeleton.tenancy.context import request_context, system_context
from tests import support
from tests.integration.test_platform_update_plans import PASSWORD, admin, auditor_of  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures("skeleton_db")


@pytest.fixture
def failed(admin):  # noqa: F811 - the imported fixture
    with request_context(actor=admin, request_id=uuid4(), source="test:update-recovery"):
        row = DeploymentOperation(
            operation="core_update", expected_generation=3, plan_digest="e" * 64, plan={"generation": 3, "id": "p"}
        )
        row.save()
        row.state, row.stage, row.error_code = "failed", "auto_rollback_failed", "migration_failed"
        row.save(update_fields={"state", "stage", "error_code"})
    return row


@pytest.fixture
def agent(monkeypatch):
    calls = []
    double = SimpleNamespace(
        recover=lambda operation_id, action, **flags: (
            calls.append((operation_id, action, flags)) or {"id": operation_id}
        ),
        operation=lambda operation_id: {"id": operation_id, "state": "failed"},
    )
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return calls


def current(row):
    with system_context(reason="test:update-recovery-read"):
        return DeploymentOperation.objects.get(pk=row.pk)


def test_the_recovery_needs_csrf_the_capability_and_a_recent_authentication(admin, failed, agent, subtests):  # noqa: F811
    url = reverse("platform:updates-recover", args=[failed.pk])
    body = {"revision": failed.revision, "action": "restore"}
    with subtests.test("without CSRF"):
        assert support.login(admin, password=PASSWORD).post(url, body).status_code == 403
    with subtests.test("without the capability"):
        denied = support.login(auditor_of(admin, "recovery-auditor@example.test"), password=PASSWORD, csrf=False)
        assert denied.post(url, body).status_code == 403
    with subtests.test("without a recent authentication"):
        client = support.login(admin, password=PASSWORD, csrf=False)
        session = client.session
        session["account_authentication_methods"][-1]["at"] = 0
        session.save()
        assert client.post(url, body)["Location"].startswith(reverse("account_reauthenticate"))
    assert agent == [] and current(failed).stage == "auto_rollback_failed"  # Nothing reached the agent.


def test_the_recovery_reaches_the_agent_and_is_audited(admin, failed, agent):  # noqa: F811
    from skeleton.audit.models import AuditEvent

    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates-operation", args=[failed.pk])).content.decode()
    assert reverse("platform:updates-recover", args=[failed.pk]) in page
    response = client.post(
        reverse("platform:updates-recover", args=[failed.pk]),
        {"revision": failed.revision, "action": "restore", "acknowledge_new_writes": "on"},
    )
    assert response["Location"] == reverse("platform:updates-operation", args=[failed.pk])
    assert agent == [(str(failed.pk), "restore", {"acknowledge_new_writes": True})]
    assert current(failed).stage == "recovery_requested"
    with request_context(actor=admin, request_id=uuid4(), source="test:update-recovery-audit"):
        events = AuditEvent.objects.filter(record_sysid=failed.pk, operation="update")
        stages = [event.changes["stage"]["new"] for event in events.order_by("created_at") if "stage" in event.changes]
        assert stages[-1] == "recovery_requested"


def test_a_stale_revision_or_an_unknown_action_writes_nothing(admin, failed, agent):  # noqa: F811
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-recover", args=[failed.pk])
    assert client.post(url, {"revision": failed.revision, "action": "drop"}).status_code == 400
    client.post(url, {"revision": failed.revision + 3, "action": "abort"})
    assert agent == [] and current(failed).stage == "auto_rollback_failed"
