import pytest
from django.urls import reverse

from tests.integration.test_flow_drafts import client
from tests.integration.test_flow_service_api import approval_spec, call, fill, my_task, scenario, service, start

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]


def test_catalog_and_steps(scenario):
    key = approval_spec().key
    org = scenario.a.pk
    admin = client(scenario.admin_a)
    member = client(scenario.member)
    receipt = start(scenario)
    fill(scenario, remark="privado1390")
    for name, args in (("catalog", []), ("catalog-detail", [key]), ("api-catalog", []), ("api-catalog-detail", [key])):
        url = reverse("flows:" + name, args=[org, *args])
        res = admin.get(url)
        assert res.status_code == 200 and key in res.content.decode() and b"privado1390" not in res.content
        assert member.get(url).status_code == 404
    url = reverse("flows:api-steps", args=[org, receipt.sysid])
    assert b"privado1390" in admin.get(url).content
    assert "Informação restrita" in member.get(url).content.decode()
    assert b"privado1390" not in member.get(url).content
    processes = call(
        scenario,
        lambda actor: service.subject_processes(actor=actor, table_key="example_notes.note", sysid=scenario.note.pk),
    )
    assert processes[0].steps[0].responsible
    review = my_task(scenario, user=scenario.admin_a, scope="available")
    body = admin.get(reverse("flows:global-tasks") + "?approvals=1").content.decode()
    assert str(review.sysid) in body and "Assumir" in body and "privado1390" not in body
    response = admin.post(
        reverse("flows:task", args=[org, review.sysid]),
        {"revision": review.revision, "operation": "approved", "inbox": "global"},
    )
    assert response.status_code == 302 and response.url == reverse("flows:global-tasks")
    assert b"privado1390" not in admin.get(url).content
    stale = admin.post(
        reverse("flows:task", args=[org, review.sysid]),
        {"revision": review.revision, "operation": "rejected", "inbox": "global"},
    )
    assert stale.status_code == 409 and "Esta tarefa mudou" in stale.content.decode()
    assert str(review.sysid) not in admin.get(reverse("flows:global-tasks")).content.decode()
    first = admin.get(url, {"page_size": 1}).json()
    assert len(first["results"]) == 1 and first["next_cursor"]
    second = admin.get(url, {"page_size": 1, "cursor": first["next_cursor"]}).json()
    assert second["results"][0]["sequence"] > first["results"][0]["sequence"]


def test_editor_and_assignment_cas(scenario):
    from skeleton.audit.models import AuditEvent
    from skeleton.flows.models import FlowDraft, FlowStepAssignment
    from skeleton.tenancy.context import tenant_context

    org = scenario.a.pk
    admin = client(scenario.admin_a)
    new = reverse("flows:new", args=[org])
    assert admin.get(new).status_code == 200
    key = "example_notes.from_form"
    response = admin.post(new, dict(key=key, label="Teste por formulário", subject_table="example_notes.note"))
    assert response.status_code == 302
    url = response.url
    assert admin.get(url).status_code == 200

    def draft():
        with tenant_context(organization_id=org, actor=scenario.admin_a, source="test:editor"):
            return FlowDraft.objects.get(key=key)

    def add(part, **data):
        revision = draft().revision
        res = admin.post(url + "?part=" + part, {"revision": revision, **data})
        assert res.status_code == 302
        assert draft().revision == revision + 1

    add("steps", kind="task", key="fill")
    assert admin.post(url, dict(intent="save", revision=1, key="stale", kind="task")).status_code == 409
    add("s1", name="reason", type="str", label="Motivo", required="on")
    add("steps", kind="exclusive", key="route")
    add("steps", kind="approval", key="review", assignment="starter")
    add("steps", kind="end", key="done", outcome="done")
    add("transitions", source="start", target="fill")
    add("transitions", source="fill", target="route", key="submit")
    add(
        "transitions", source="route", target="review", combine="replace", operator="eq", field="reason", value="pedido"
    )
    add("transitions", source="route", target="done", default="on")
    add("transitions", source="review", target="done", on="approved")
    add("transitions", source="review", target="fill", on="rejected")
    assert admin.post(url, dict(intent="publish", revision=draft().revision)).status_code == 302
    from django.core.exceptions import PermissionDenied

    from skeleton.flows.responsibilities import configure

    with tenant_context(organization_id=org, actor=scenario.member, source="test:editor"):
        with pytest.raises(PermissionDenied):
            configure(
                actor=scenario.admin_a,
                flow_key=key,
                step_key="review",
                expected_revision=0,
                groups=[],
                people=[scenario.member.pk],
                mode="people",
            )
    target = reverse("flows:assignments", args=[org, key, "review"])
    assert admin.get(target).status_code == 200
    assert client(scenario.member).get(target).status_code == 404
    data = dict(people=[scenario.member.pk, scenario.admin_a.pk], mode="people", revision=0)
    assert admin.post(target, {**data, "revision": "invalid"}).status_code == 400
    preview = admin.post(target, {**data, "operation": "preview"})
    assert "2 pessoa" in preview.content.decode()
    assert admin.post(target, {**data, "groups": [scenario.b.pk]}).status_code == 400
    assert admin.post(target, data).status_code == 302
    assert admin.post(target, data).status_code == 409
    with tenant_context(organization_id=org, actor=scenario.admin_a, source="test:editor"):
        row = FlowStepAssignment.objects.get(flow_key=key)
        assert len(row.people) == 2
        assert AuditEvent.objects.filter(record_sysid=row.pk).exists()
    with tenant_context(organization_id=scenario.b.pk, actor=scenario.admin_b, source="test:editor"):
        assert not FlowStepAssignment.objects.exists()
    detail = admin.get(reverse("flows:catalog-detail", args=[org, key]))
    assert detail.status_code == 200 and "reason = pedido" in detail.content.decode()
    assert admin.post(target, {**data, "revision": 1, "people": ["invalid"]}).status_code == 400
    assert client(scenario.member).get(reverse("flows:catalog-detail", args=[org, key])).status_code == 404
    from tests.integration.test_flow_service_api import as_app

    receipt = call(
        scenario, lambda actor: as_app(service.start)(actor=actor, flow_key=key, subject_id=scenario.note.pk)
    )
    task = my_task(scenario)
    call(
        scenario,
        lambda actor: service.complete_task(
            actor=actor,
            task_id=task.sysid,
            expected_revision=task.revision,
            action="submit",
            data=(("reason", "pedido"),),
        ),
    )
    from skeleton.flows.models import FlowTask

    with tenant_context(organization_id=org, actor=scenario.admin_a, source="test:editor"):
        assert FlowTask.objects.filter(instance_id=receipt.sysid, status="open").count() == 2
    assert admin.post(target, dict(operation="reset", revision=1)).status_code == 302
    with tenant_context(organization_id=org, actor=scenario.admin_a, source="test:editor"):
        assert FlowTask.objects.filter(instance_id=receipt.sysid, status="open").count() == 2


def test_platform_catalog(skeleton_db):
    from skeleton.accounts.services import bootstrap_identity
    from skeleton.testing.service_api import FIXTURE_PASSWORD

    user, org = bootstrap_identity(
        email="flows-platform@example.test",
        organization="platform-flows",
        name="Invisível no catálogo",
        password=FIXTURE_PASSWORD,
    )
    http = client(user)
    for url in (reverse("platform:flows"), reverse("platform:flow-detail", args=["example_notes.publication"])):
        response = http.get(url)
        assert response.status_code == 200
        assert "example_notes.publication" in response.content.decode()


def test_platform_lock_and_disabled_app(scenario):
    from skeleton.accounts.services import bootstrap_identity
    from skeleton.flows.definitions import publish_draft, save_draft
    from skeleton.testing.service_api import FIXTURE_PASSWORD
    from tests.integration.test_flow_drafts import data_specification
    from tests.integration.test_setting_locks import lock

    admin = client(scenario.admin_a)
    item = call(scenario, lambda actor: save_draft(actor, specification=data_specification()), user=scenario.admin_a)
    call(
        scenario,
        lambda actor: publish_draft(actor, draft_id=item.sysid, expected_revision=item.revision),
        user=scenario.admin_a,
    )
    target = reverse("flows:assignments", args=[scenario.a.pk, item.key, "review"])
    platform, _ = bootstrap_identity(
        email="assignment-lock@example.test", organization="assignment-lock", name="Test", password=FIXTURE_PASSWORD
    )
    lock(platform, scenario.a, "flows.assignments", None)
    assert admin.get(target).status_code == 200
    assert admin.post(target, dict(people=[scenario.admin_a.pk], revision=0, mode="people")).status_code == 403
    assert client(scenario.member).get(reverse("platform:flows")).status_code == 404
    with scenario.application_disabled():
        assert admin.get(target).status_code == 404
        assert admin.get(reverse("flows:editor", args=[scenario.a.pk, item.sysid])).status_code == 404


def test_assignment_search_only_returns_local_groups_and_people(scenario):
    from skeleton.access.models import AccessGroup
    from skeleton.accounts.models import UserProfile
    from skeleton.tenancy.context import system_context

    for org, person in ((scenario.a, scenario.member), (scenario.b, scenario.admin_b)):
        with system_context(reason="test:flow-search", organization_id=org.pk):
            AccessGroup.objects.create(organization=org, name="Operações", code="ops")
            profile = UserProfile.objects.get(user=person)
            profile.display_name = "Beatriz Souza"
            profile.save(update_fields={"display_name"})
    admin = client(scenario.admin_a)
    for kind, term, label in (("groups", "operacoes", "Operações"), ("people", "Beatriz", "Beatriz Souza")):
        url = reverse("flows:search", args=[scenario.a.pk, kind])
        assert client(scenario.member).post(url, {"q": term}).status_code == 404
        [result] = admin.post(url, {"q": term}).json()["results"]
        assert result["label"] == label
        if kind == "people":
            assert result["value"] == str(scenario.member.pk)
