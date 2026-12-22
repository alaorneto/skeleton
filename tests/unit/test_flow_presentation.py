"""The words of the task lists and of the process page (#1484), without a database."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from skeleton.flows import presentation
from skeleton.flows import registry as flows
from skeleton.flows.spec import FlowSpec
from skeleton.flows.validation import structural_problems

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)  # Monday, 12:00 in São Paulo.


@pytest.fixture(autouse=True)
def _local_time():
    with timezone.override("America/Sao_Paulo"):
        yield


def spec(**step):
    form = flows.Form(
        flows.Field("what", "str", label="O que comprar", summary=True),
        flows.Field("amount", "decimal", label="Valor", summary=True),
        flows.Field("urgent", "bool", label="Urgente"),
        flows.Field("remark", "text", label="Reservado", sensitive=True, summary=True),
        flows.Field("kind", "choice", label="Tipo", choices=(("a", "Compra"), ("b", "Serviço"))),
    )
    return FlowSpec(
        key="example_notes.words",
        version=1,
        label="Solicitação",
        owner_app="example_notes",
        subject_table="example_notes.note",
        steps=(
            flows.start("start"),
            flows.task("fill", label="Preencher", assignees=(flows.Assignment.starter(),), form=form, **step),
            flows.end("done"),
        ),
        transitions=(flows.Transition("start", "fill"), flows.Transition("fill", "done")),
    )


def test_the_summary_names_numbers_and_never_a_sensitive_field():
    data = {"what": "Material", "amount": "1200.00", "urgent": True, "remark": "segredo", "kind": "a"}
    assert presentation.summary(spec(), data) == ["Material", "Valor: 1.200,00"]
    fields = spec().data_fields()
    assert presentation.value_text(fields["kind"], "b") == "Serviço"
    assert presentation.value_text(fields["urgent"], False) == "Não"
    assert presentation.value_text(fields["amount"], "sem número") == "sem número"
    assert presentation.value_text(SimpleNamespace(type="user"), "x", {}) == "Pessoa indisponível"


@pytest.mark.parametrize(
    ("moment", "code", "words"),
    [
        (None, "", "sem prazo"),
        (NOW - timedelta(days=3), "overdue", "atrasada desde sexta, 18/12"),
        (NOW - timedelta(days=1), "overdue", "atrasada desde ontem, 20/12"),
        (NOW + timedelta(hours=2), "due_today", "prazo: hoje, às 14:00"),
        (NOW + timedelta(days=1), "due_tomorrow", "prazo: amanhã, 22/12, às 12:00"),
        (NOW + timedelta(days=30), "", "prazo: 20/01/2027, às 12:00"),
    ],
)
def test_deadlines_read_as_days(moment, code, words):
    assert presentation.due_code(moment, now=NOW) == code
    assert presentation.due_words(moment, now=NOW) == words


def test_the_state_of_a_task_says_the_deadline_before_who_has_it():
    def task(**values):
        return SimpleNamespace(**{"status": "open", "due_at": None, "assignee_id": 1, **values})

    assert presentation.task_state(task(due_at=NOW - timedelta(days=1)), user_id=1, now=NOW) == "overdue"
    assert presentation.task_state(task(), user_id=1, now=NOW) == "mine"
    assert presentation.task_state(task(), user_id=2, now=NOW) == "assigned"
    assert presentation.task_state(task(assignee_id=None), user_id=2, now=NOW) == "queued"
    assert presentation.task_state(task(status="completed", due_at=NOW - timedelta(days=1)), now=NOW) == "completed"


def test_a_history_kind_without_words_reads_as_a_change_and_not_as_its_code():
    assert presentation.history_title("task_created", "Aprovar compra") == "Tarefa criada: Aprovar compra"
    assert presentation.history_title("something_new") == "Mudança no processo"


def test_the_description_of_a_step_is_presentation_only():
    """Empty, it stays out of the canonical form, so no flow frozen before it changes its digest."""
    plain, described = spec(), spec(description="Confira os dados e escolha o prazo.")
    assert "description" not in plain.to_json()["steps"][1]
    assert presentation.required_words(plain.step("fill")) == (
        "Preencher: O que comprar, Valor, Urgente, Reservado, Tipo."
    )
    assert FlowSpec.from_json(described.to_json()) == described
    assert presentation.required_words(described.step("fill")) == "Confira os dados e escolha o prazo."
    assert structural_problems(described) == []
    assert any("description" in item for item in structural_problems(spec(description="x" * 501)))
