"""The task page groups the fields by action and reassigns with its own form (#949, #959)."""

import pytest
from django.urls import reverse

from skeleton.access.models import MemberRole, Role
from skeleton.flows import registry as flows
from skeleton.flows import services
from skeleton.flows.models import FlowInstance, FlowTask
from skeleton.tenancy.context import system_context
from tests import support
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = pytest.mark.needs_example_app
PASSWORD = "Fixture-only-password-2026!"
KEY = "example_notes.task_page"
REQUEST = flows.Form(
    flows.Field(
        "audience",
        "choice",
        label="Público",
        required=True,
        choices=(("internal", "Interno"), ("public", "Público externo")),
        section="Pedido",
    ),
    flows.Field("amount", "decimal", label="Valor", section="Pedido"),
)
WITHDRAWAL = flows.Form(flows.Field("withdrawal_reason", "text", label="Motivo da desistência", max_length=500))


@pytest.fixture
def world(skeleton_db, monkeypatch):
    from skeleton.flows import registry

    for name in ("_flows", "_handlers", "_conditions", "_assignments"):
        monkeypatch.setattr(registry, name, {})
    monkeypatch.setattr(registry, "_duplicates", [])
    flows.register_flow(
        flows.FlowSpec(
            key=KEY,
            version=1,
            label="Fluxo da tarefa",
            owner_app="example_notes",
            subject_table="example_notes.note",
            steps=(
                flows.start("start"),
                flows.task("prepare", label="Preparar", assignees=(flows.Assignment.starter(),), form=REQUEST),
                flows.approval("review", label="Revisar", assignees=(flows.Assignment.role("note_reviewer"),)),
                flows.end("done", outcome="approved"),
                flows.end("withdrawn", outcome="withdrawn"),
            ),
            transitions=(
                flows.Transition("start", "prepare"),
                flows.Transition("prepare", "review", key="submit", label="Enviar"),
                flows.Transition(
                    "prepare", "withdrawn", key="withdraw", label="Desistir", form=WITHDRAWAL, danger=True
                ),
                flows.Transition("review", "done", on="approved"),
                flows.Transition("review", "prepare", on="rejected"),
            ),
        )
    )
    fixture = build_security_fixture()
    with system_context(reason="test:flow-task-page", organization_id=fixture.a.pk):
        reviewer = Role(organization=fixture.a, code="note_reviewer", name="Revisor")
        reviewer.save()
        MemberRole(organization=fixture.a, membership=fixture.bob_membership, role=reviewer).save()
    with actor_tenant(fixture.alice, fixture.a):
        instance, _ = services.start_instance(KEY, subject_id=fixture.private.pk, actor=fixture.alice)
        fixture.instance_id = instance.pk
        fixture.task_id = FlowTask.objects.get(instance=instance).pk
    return fixture


def login(user):
    return support.login(user, password=PASSWORD)


def page_url(world, task_id=None):
    return reverse("flows:task", kwargs={"organization_id": world.a.pk, "sysid": task_id or world.task_id})


def post(client, address, data):
    return client.post(address, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, **data})


def open_task(world):
    with actor_tenant(world.admin, world.a):
        return FlowTask.objects.get(instance_id=world.instance_id, status="open")


def test_fields_of_another_action_sit_under_its_legend(world):
    alice = login(world.alice)
    html = alice.get(page_url(world)).content.decode()
    assert "<legend>Pedido</legend>" in html and "<legend>Para “Desistir”</legend>" in html
    pedido, rest = html.split("<legend>Pedido</legend>", 1)[1].split("<legend>Para “Desistir”</legend>", 1)
    assert 'name="audience"' in pedido and 'name="withdrawal_reason"' not in pedido
    assert 'name="withdrawal_reason"' in rest
    # Two labelled options are radio cards, with no empty card for a required choice.
    assert "Público externo" in pedido and "Não informar" not in pedido and 'type="radio"' in pedido
    assert 'inputmode="decimal"' in pedido


def test_each_action_sends_only_its_fields_and_decimal_takes_the_comma(world):
    alice = login(world.alice)
    task = open_task(world)
    sent = post(
        alice,
        page_url(world),
        {
            "operation": "submit",
            "revision": task.revision,
            "audience": "public",
            "amount": "1.234,50",
            "withdrawal_reason": "não vale para Enviar",
        },
    )
    assert sent.status_code == 302
    with actor_tenant(world.admin, world.a):
        data = FlowInstance.objects.get(pk=world.instance_id).data
    assert data["amount"] == "1234.50" and data["audience"] == "public"
    assert "withdrawal_reason" not in data


def test_a_danger_action_is_red_and_never_the_primary_button(world):
    html = login(world.alice).get(page_url(world)).content.decode()
    assert 'value="withdraw" class="btn btn-danger-outline"' in html
    assert 'value="submit" class="btn btn-primary"' in html
    assert "data-confirms" in html


def test_the_withdrawal_is_confirmed_before_it_runs_and_keeps_its_reason(world):
    alice = login(world.alice)
    task = open_task(world)
    values = {
        "operation": "withdraw",
        "revision": task.revision,
        "audience": "internal",
        "withdrawal_reason": "Mudou o plano\nem duas linhas",
    }
    # The first POST only shows the confirmation, with what was typed sent back.
    asked = post(alice, page_url(world), values)
    html = asked.content.decode()
    assert asked.status_code == 200 and "não pode ser desfeito" in html
    assert 'name="confirmed" value="1"' in html and 'name="withdrawal_reason"' in html
    assert open_task(world).status == "open"
    # An invalid action is refused on the task page, without a confirmation.
    refused = post(alice, page_url(world), {**values, "audience": "nenhum"})
    assert refused.status_code == 400 and 'name="confirmed"' not in refused.content.decode()
    # The confirmation POSTs the same values, and only then the task completes.
    done = post(alice, page_url(world), {**values, "confirmed": "1"})
    assert done.status_code == 302
    with actor_tenant(world.admin, world.a):
        instance = FlowInstance.objects.get(pk=world.instance_id)
    assert instance.outcome == "withdrawn" and instance.data["withdrawal_reason"] == "Mudou o plano\nem duas linhas"


def test_reassignment_has_its_own_form_and_shows_its_errors_there(world):
    admin = login(world.admin)
    html = admin.get(page_url(world)).content.decode()
    # It opens from "Mais ações": in the side panel, or on the page itself without JavaScript (#1484).
    assert 'href="?reassign=1" data-side-panel' in html and 'id="flow-reassign"' not in html
    html = admin.get(page_url(world) + "?reassign=1").content.decode()
    assert "data-side-panel-content" in html
    card = html.split('id="flow-reassign"', 1)[1]
    assert 'name="reassign-to_user"' in card and "data-combobox" in card and "<textarea" in card
    assert "Pessoa (UUID)" not in html
    task = open_task(world)
    refused = post(
        admin,
        page_url(world),
        {"operation": "reassign", "revision": task.revision, "reassign-to_user": str(world.outsider.pk)},
    )
    assert refused.status_code == 400
    assert refused.context["reassign_form"].errors.get("to_user")
    assert not refused.context["form"].is_bound  # The task form is not the one that failed.
    moved = post(
        admin,
        page_url(world),
        {
            "operation": "reassign",
            "revision": task.revision,
            "reassign-to_user": str(world.bob.pk),
            "reassign-comment": "Assume, por favor",
        },
    )
    assert moved.status_code == 302
    with actor_tenant(world.admin, world.a):
        assert FlowTask.objects.get(pk=task.pk).assignee_id == world.bob.pk


def test_rejecting_an_approval_is_a_decision(world):
    alice, bob = login(world.alice), login(world.bob)
    task = open_task(world)
    post(alice, page_url(world), {"operation": "submit", "revision": task.revision, "audience": "internal"})
    review = open_task(world)
    post(bob, page_url(world, review.pk), {"operation": "claim", "revision": review.revision})
    html = bob.get(page_url(world, review.pk)).content.decode()
    form = html.split("data-decision", 1)
    assert len(form) == 2 and "Rejeitar" in form[1] and "btn-danger-outline" in form[1]
    # The process data reads with the labels of the declared fields.
    data = html.split('id="flow-data"', 1)[1].split("</section>", 1)[0]
    assert "<dt>Público</dt><dd>Interno</dd>" in data
