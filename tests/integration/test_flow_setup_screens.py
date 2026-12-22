"""Setting up a flow without keys or transitions (#1487): start, edit, publish and unblock."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from skeleton.tenancy.context import system_context
from tests.integration.test_flow_drafts import client, data_specification
from tests.integration.test_flow_operations import prepare
from tests.integration.test_flow_service_api import as_app, call, my_task, scenario, service

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]
TABLE = "example_notes.note"


def stored(scenario, label):
    from skeleton.flows.models import FlowDraft

    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        return FlowDraft.objects.get(label=label)


def approval(scenario, http, *, intent="publish", label="Compra de material", **data):
    url = reverse("flows:new", args=[scenario.a.pk]) + "?start=approval"
    values = {"label": label, "subject_table": TABLE, "refusal": "return", "intent": intent, "people": [], **data}
    return http.post(url, values)


def draft_of(scenario, specification=None):
    from skeleton.flows.definitions import save_draft

    return call(
        scenario,
        lambda actor: save_draft(actor, specification=specification or data_specification()),
        user=scenario.admin_a,
    )


def test_the_start_offers_three_ways_and_only_to_who_administers_flows(scenario):
    url = reverse("flows:new", args=[scenario.a.pk])
    admin = client(scenario.admin_a)
    body = admin.get(url).content.decode()
    for words in ("Aprovação simples", "Duplicar um fluxo", "Começar do zero"):
        assert words in body
    for start in ("approval", "copy", "blank"):
        assert admin.get(url, {"start": start}).status_code == 200
        assert client(scenario.member).get(url, {"start": start}).status_code == 404
    assert admin.get(url, {"copy": "example_notes.approval"}).status_code == 404  # The app does not offer it.


def test_a_simple_approval_is_published_in_one_submission_and_runs(scenario):
    from skeleton.flows.models import FlowDefinition, FlowStepAssignment

    admin = client(scenario.admin_a)
    done = approval(scenario, admin, people=[scenario.member.pk], deadline=2, deadline_unit="days")
    assert done.status_code == 302, done.content.decode()
    draft = stored(scenario, "Compra de material")
    assert draft.published_version == 1 and draft.key == "example_notes.compra_de_material"
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        chosen = FlowStepAssignment.objects.get(flow_key=draft.key, step_key="approval")
        definition = FlowDefinition.objects.get(key=draft.key)
    assert chosen.people == [str(scenario.member.pk)]
    # The definition keeps no person: who approves is the organization's configuration.
    assert str(scenario.member.pk) not in str(definition.specification)
    assert str(scenario.member.pk) not in str(draft.specification)
    detail = admin.get(done.url).content.decode()
    assert "Quando for recusada, vai para “Corrigir o pedido”" in detail and "Funcionando" in detail
    call(
        scenario,
        lambda actor: as_app(service.start)(actor=actor, flow_key=draft.key, subject_id=scenario.note.pk),
        user=scenario.admin_a,
    )
    task = my_task(scenario)
    call(
        scenario,
        lambda actor: service.decide_task(
            actor=actor, task_id=task.sysid, expected_revision=task.revision, decision="rejected", comment="Falta nota"
        ),
    )
    assert my_task(scenario, user=scenario.admin_a).step_key == "fix"


def test_a_refused_approval_leaves_nothing_behind(scenario):
    from skeleton.flows.models import FlowDraft

    admin = client(scenario.admin_a)
    assert approval(scenario, admin).status_code == 400  # Nobody approves.
    assert approval(scenario, admin, people=[scenario.admin_b.pk]).status_code == 400  # Another organization.
    assert approval(scenario, client(scenario.member), people=[scenario.member.pk]).status_code == 404
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        assert not FlowDraft.objects.exists()


def test_people_chosen_in_the_editor_wait_for_the_publication(scenario):
    from skeleton.flows.models import FlowStepAssignment
    from skeleton.flows.responsibilities import configure

    admin = client(scenario.admin_a)
    approval(scenario, admin, people=[scenario.member.pk])
    draft = stored(scenario, "Compra de material")
    url = reverse("flows:editor", args=[scenario.a.pk, draft.pk])

    def in_use():
        with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
            return FlowStepAssignment.objects.get(flow_key=draft.key)

    index = next(i for i, step in enumerate(draft.specification["steps"]) if step["key"] == "approval")
    step = f"{url}?part=steps&index={index}"
    assert admin.get(step).status_code == 200
    values = {
        "label": "Aprovação",
        "kind": "approval",
        "assignment": "chosen",
        "policy": "any",
        "people": [scenario.admin_a.pk],
        "editing": "1",
        "intent": "save",
        "revision": draft.revision,
    }
    assert admin.post(step, values).status_code == 302
    assert admin.post(step, values).status_code == 409
    assert in_use().people == [str(scenario.member.pk)]
    current = in_use().revision
    # Someone changes who approves meanwhile: publishing does not write over it.
    call(
        scenario,
        lambda actor: configure(
            actor=actor,
            flow_key=draft.key,
            step_key="approval",
            groups=[],
            people=[scenario.member.pk, scenario.admin_a.pk],
            mode="queue",
            expected_revision=current,
        ),
        user=scenario.admin_a,
    )
    revision = stored(scenario, "Compra de material").revision
    refused = admin.post(url, {"intent": "publish", "revision": revision}, follow=True)
    assert "mudou depois que você escolheu" in refused.content.decode()
    assert len(in_use().people) == 2 and stored(scenario, "Compra de material").published_version == 1
    revision = stored(scenario, "Compra de material").revision
    assert admin.post(step, {**values, "revision": revision, "intent": "publish"}).status_code == 302
    assert in_use().people == [str(scenario.admin_a.pk)]
    assert stored(scenario, "Compra de material").published_version == 2


def test_the_editor_speaks_of_steps_and_says_what_is_missing(scenario):
    from skeleton.flows.models import FlowDraft

    specification = data_specification()
    specification["transitions"] = [t for t in specification["transitions"] if t.get("on") != "rejected"]
    item = draft_of(scenario, specification)
    admin = client(scenario.admin_a)
    url = reverse("flows:editor", args=[scenario.a.pk, item.sysid])
    steps = admin.get(url).content.decode()
    assert "Falta para publicar" in steps and "quando for recusada" in steps
    paths = admin.get(url, {"part": "transitions"}).content.decode()
    assert "Quando for recusada" in paths and "Escolher para onde" in paths
    assert admin.get(url, {"part": "forms"}).status_code == 200
    listed = admin.get(reverse("flows:drafts", args=[scenario.a.pk])).content.decode()
    assert "Falta 1 coisa" in listed and "Continuar" in listed
    # The missing path is one form away.
    saved = admin.post(
        url + "?part=transitions",
        {"source": "review", "on": "rejected", "target": "fill", "revision": item.revision, "editing": "1"},
    )
    assert saved.status_code == 302
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        assert any(t.get("on") == "rejected" for t in FlowDraft.objects.get(pk=item.sysid).specification["transitions"])
    assert "Pronto para publicar" in admin.get(reverse("flows:drafts", args=[scenario.a.pk])).content.decode()


def test_removing_a_step_says_the_consequence_and_takes_its_paths(scenario):
    item = draft_of(scenario)
    admin = client(scenario.admin_a)
    url = reverse("flows:editor", args=[scenario.a.pk, item.sysid])
    steps = item.specification["steps"]
    index = next(i for i, step in enumerate(steps) if step["key"] == "review")
    through = [t for t in item.specification["transitions"] if "review" in (t["source"], t["target"])]
    asked = admin.get(url, {"part": "steps", "index": index, "remove": 1}).content.decode()
    assert f"Os {len(through)} caminhos que passam por ela também saem do rascunho." in asked
    start = next(i for i, step in enumerate(steps) if step["kind"] == "start")
    assert admin.get(url, {"part": "steps", "index": start, "remove": 1}).status_code == 404
    target = f"{url}?part=steps&index={index}"
    assert admin.post(target, {"intent": "remove", "revision": item.revision + 4}).status_code == 409
    assert client(scenario.member).post(target, {"intent": "remove", "revision": item.revision}).status_code == 404
    assert admin.post(target, {"intent": "remove", "revision": item.revision}).status_code == 302
    after = stored(scenario, item.label).specification
    assert "review" not in {step["key"] for step in after["steps"]}
    assert not [t for t in after["transitions"] if "review" in (t["source"], t["target"])]


def test_a_copy_carries_who_does_each_step_and_leaves_the_original(scenario):
    admin = client(scenario.admin_a)
    approval(scenario, admin, people=[scenario.member.pk])
    original = stored(scenario, "Compra de material")
    url = reverse("flows:new", args=[scenario.a.pk])
    assert "2 etapas, com aprovação" in admin.get(url, {"start": "copy"}).content.decode()
    made = admin.post(url + "?start=copy", {"source": original.key, "label": "Compra urgente"})
    assert made.status_code == 302, made.content.decode()
    copy = stored(scenario, "Compra urgente")
    assert copy.published_version is None and copy.key != original.key
    assert copy.specification["step_assignments"]["approval"]["people"] == [str(scenario.member.pk)]
    assert stored(scenario, "Compra de material").revision == original.revision
    foreign = client(scenario.admin_b).post(
        reverse("flows:new", args=[scenario.b.pk]) + "?start=copy", {"source": original.key, "label": "Roubada"}
    )
    assert foreign.status_code == 400


def test_the_catalog_shows_what_to_fix_and_the_names_behind_a_step(scenario):
    from skeleton.access.models import AccessGroup

    admin = client(scenario.admin_a)
    approval(scenario, admin, people=[scenario.member.pk])
    draft = stored(scenario, "Compra de material")
    target = reverse("flows:assignments", args=[scenario.a.pk, draft.key, "approval"])
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        empty = AccessGroup.objects.create(organization=scenario.a, name="Compras", code="compras")
        name = scenario.member.profile.display_name
    listed = admin.get(reverse("flows:catalog", args=[scenario.a.pk])).content.decode()
    assert "Funcionando" in listed and "Novo fluxo" in listed and f"?copy={draft.key}" in listed
    seen = admin.get(target).content.decode()
    assert "Hoje chega a 1 pessoa" in seen and "Escolhida aqui" in seen and name in seen
    assert admin.post(target, {"groups": [empty.pk], "mode": "queue", "revision": 1}).status_code == 302
    listed = admin.get(reverse("flows:catalog", args=[scenario.a.pk])).content.decode()
    assert "Etapa sem responsável" in listed and target in listed and "Escolher quem faz" in listed


def test_operations_hand_over_and_retry_from_the_list(scenario):
    from skeleton.flows.models import FlowInstance, FlowTask

    failing, _, late = prepare(scenario)
    admin = client(scenario.admin_a)
    page = reverse("flows:operations", args=[scenario.a.pk])
    body = admin.get(page).content.decode()
    assert body.index("Atribuir") < body.index("Tentar de novo") < body.index("Passar adiante")
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        waiting = FlowTask.objects.get(status="open", assignee__isnull=True)
        failed = FlowInstance.objects.get(pk=failing.sysid)
    url = f"{page}?task={waiting.pk}"
    assert "Entregar a tarefa" in admin.get(url).content.decode()
    values = {"to_user_id": scenario.member.pk, "revision": waiting.revision}
    assert client(scenario.member).post(url, values).status_code == 403
    assert client(scenario.admin_b).post(url, values).status_code == 404
    assert admin.post(url, {**values, "to_user_id": scenario.admin_b.pk}).status_code == 400
    assert admin.post(url, {**values, "revision": waiting.revision + 3}).status_code == 409
    assert admin.post(url, values).status_code == 302
    with system_context(reason="test:flow-setup", organization_id=scenario.a.pk):
        assert FlowTask.objects.get(pk=waiting.pk).assignee_id == scenario.member.pk
    gone = admin.get(url)  # Assigned meanwhile: back to the list instead of an error.
    assert gone.status_code == 302 and gone.url == page
    retry = reverse("flows:instance-action", args=[scenario.a.pk, failing.sysid, "retry"])
    answer = admin.post(retry, {"revision": failed.revision, "next": "operations"})
    assert answer.status_code == 302 and answer.url == page
    assert admin.post(retry, {"revision": failed.revision}).url != page
    assert str(late.sysid) in admin.get(page).content.decode()


def test_the_lists_do_not_query_once_per_row(scenario):
    admin = client(scenario.admin_a)
    approval(scenario, admin, people=[scenario.member.pk])
    pages = [reverse(f"flows:{name}", args=[scenario.a.pk]) for name in ("catalog", "drafts")]

    def count():
        with CaptureQueriesContext(connection) as seen:
            for page in pages:
                assert admin.get(page).status_code == 200
        return len(seen.captured_queries)

    count()  # Warm caches first.
    few = count()
    for number in range(3):
        approval(scenario, admin, label=f"Outro {number}", people=[scenario.member.pk])
    assert count() == few


def test_absences_say_their_situation(scenario):
    from skeleton.flows.absences import register_absence

    now = timezone.now()
    call(
        scenario,
        lambda actor: register_absence(
            actor,
            user_id=scenario.member.pk,
            substitute_id=scenario.admin_a.pk,
            starts_at=now + timedelta(days=2),
            ends_at=now + timedelta(days=4),
        ),
        user=scenario.admin_a,
    )
    page = reverse("flows:absences", args=[scenario.a.pk])
    assert "Agendada" in client(scenario.admin_a).get(page).content.decode()
    assert client(scenario.member).get(page).status_code == 404
