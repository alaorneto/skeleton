"""Option labels, width and section of flow form fields (#959): an additive, compatible extension."""

import dataclasses
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.template.loader import render_to_string
from django.utils import translation

from skeleton.flows import registry as flows
from skeleton.flows import views
from skeleton.flows.spec import FlowSpec
from skeleton.flows.validation import structural_problems
from skeleton.service_api.flows import FormFieldInfo, TaskAction, _fields
from tools.flow_fixtures import review_spec, review_steps


def info(name, kind, *, required=False, choices=(), labels=(), width=0, section="", value=None):
    return FormFieldInfo(
        name=name,
        type=kind,
        label=name.capitalize(),
        required=required,
        sensitive=False,
        choices=tuple(choices),
        help_text="",
        max_length=0,
        value=value,
        choice_labels=tuple(labels),
        width=width,
        section=section,
    )


def test_choices_take_plain_values_or_value_label_pairs():
    plain = flows.Field("audience", "choice", choices=("internal", "public"))
    assert plain.choices == ("internal", "public") and plain.choice_labels == ()
    paired = flows.Field("audience", "choice", choices=(("internal", "Interno"), ("public", "Público")))
    assert paired.choices == ("internal", "public")
    assert paired.choice_labels == ("Interno", "Público")
    mixed = flows.Field("size", "choice", choices=("s", ("m", "Médio")))
    assert mixed.choices == ("s", "m") and mixed.choice_labels == ("s", "Médio")


def test_a_flow_without_the_new_attributes_keeps_its_canonical_form_and_digest():
    spec = review_spec()
    canonical = spec.canonical()
    for name in ("choice_labels", "width", "section"):
        assert f'"{name}"' not in canonical
    assert FlowSpec.from_json(json.loads(json.dumps(spec.to_json()))).digest() == spec.digest()


def test_the_new_attributes_round_trip_and_change_the_digest():
    steps = review_steps()
    form = flows.Form(
        flows.Field("audience", "choice", choices=(("internal", "Interno"), ("public", "Público")), section="Pedido"),
        flows.Field("summary", "str", width=8, section="Pedido"),
    )
    steps["prepare"] = dataclasses.replace(steps["prepare"], form=form)
    spec = review_spec(steps=steps)
    restored = FlowSpec.from_json(json.loads(json.dumps(spec.to_json())))
    assert restored == spec and restored.digest() == spec.digest()
    field = restored.step("prepare").form.fields[0]
    assert field.choice_labels == ("Interno", "Público") and field.section == "Pedido"
    assert restored.step("prepare").form.fields[1].width == 8
    assert spec.digest() != review_spec().digest()


@pytest.mark.parametrize(
    "field,problem",
    [
        (flows.Field("kind", "choice", choices=("a", "b"), choice_labels=("A",)), "one short nonempty label"),
        (flows.Field("kind", "choice", choices=(("a", ""),)), "one short nonempty label"),
        (flows.Field("note", "str", choice_labels=("A",)), "only choice fields declare choices"),
        (flows.Field("note", "str", width=13), "width is between 1 and 12"),
        (flows.Field("note", "str", section="x" * 101), "section is a short text"),
    ],
)
def test_bad_presentation_attributes_are_structural_problems(field, problem):
    steps = review_steps()
    steps["prepare"] = dataclasses.replace(steps["prepare"], form=flows.Form(field))
    found = structural_problems(review_spec(steps=steps))
    assert any(problem in item for item in found), found


def test_the_dto_carries_the_labels_width_and_section():
    form = flows.Form(flows.Field("kind", "choice", choices=(("a", "A"),), width=4, section="S"))
    [item] = _fields(form, {}, reveal=False)
    assert (item.choice_labels, item.width, item.section) == (("A",), 4, "S")
    # Constructed without them (older callers), the DTO keeps the defaults.
    old = FormFieldInfo(
        name="x",
        type="str",
        label="X",
        required=False,
        sensitive=False,
        choices=(),
        help_text="",
        max_length=0,
        value=None,
    )
    assert (old.choice_labels, old.width, old.section) == ((), 0, "")


def test_up_to_five_choices_are_cards_with_labels_and_no_empty_card_when_required():
    form = views.TaskForm(
        infos=[info("audience", "choice", required=True, choices=("internal", "public"), labels=("Interno", "Público"))]
    )
    field = form.fields["audience"]
    assert field.widget.__class__.__name__ == "ChoiceCards"
    assert field.choices == [("internal", "Interno"), ("public", "Público")]
    optional = views.TaskForm(infos=[info("audience", "choice", choices=("a", "b"))])
    assert optional.fields["audience"].choices[0][0] == ""
    many = views.TaskForm(infos=[info("state", "choice", required=True, choices=[str(n) for n in range(6)])])
    assert many.fields["state"].widget.__class__.__name__ == "Select"
    assert many.fields["state"].choices[0] == ("", "Escolha uma opção")
    longest = views.TaskForm(infos=[info("state", "choice", choices=[str(n) for n in range(11)])])
    assert longest.fields["state"].widget.attrs.get("data-combobox") == ""


@pytest.mark.parametrize(
    "typed,sent",
    [("12,50", "12.50"), ("1.234,56", "1234.56"), ("1.234", "1234"), ("1234.56", "1234.56"), ("0.125", "0.125")],
)
def test_decimal_takes_the_comma(typed, sent):
    form = views.TaskForm({"amount": typed}, infos=[info("amount", "decimal")])
    assert form.is_valid(), form.errors
    assert form.service_data() == (("amount", sent),)


def test_decimal_refuses_what_it_cannot_read_and_shows_the_stored_value_with_comma():
    with translation.override("pt-br"):
        form = views.TaskForm({"amount": "12,5,0"}, infos=[info("amount", "decimal")])
        assert not form.is_valid() and "vírgula" in form.errors["amount"][0]
        shown = views.TaskForm(infos=[info("amount", "decimal", value="12.5")])
        assert 'value="12,5"' in str(shown["amount"]) and 'inputmode="decimal"' in str(shown["amount"])


def test_sections_and_widths_follow_the_declaration_and_the_type():
    form = views.TaskForm(
        infos=[
            info("summary", "str", section="Pedido", width=9),
            info("due", "date", section="Pedido"),
            info("amount", "decimal", section="Valores"),
        ]
    )
    assert form.sections == (
        ("Pedido", (("summary", 9), ("due", 3))),
        ("Valores", ("amount",)),
        (None, ("comment",)),
    )
    with translation.override("pt-br"):
        html = render_to_string("skeleton/web/components/form-fields.html", {"form": form})
    assert "<legend>Pedido</legend>" in html and "<legend>Valores</legend>" in html
    assert "field-span-9" in html and "field-span-3" in html


def test_fields_of_one_action_go_under_its_legend_and_shared_ones_are_common():
    step = (info("summary", "str"),)
    reason = info("reason", "text")
    shared = info("note", "str")
    detail = SimpleNamespace(
        fields=step,
        actions=(
            TaskAction(key="submit", label="Enviar", fields=(shared,)),
            TaskAction(key="withdraw", label="Desistir", fields=(reason, shared)),
        ),
    )
    infos, groups = views._task_layout(detail)
    assert [item.name for item in infos] == ["summary", "note", "reason"]
    assert [(title, [item.name for item in items]) for title, items in groups] == [
        (None, ["summary", "note"]),
        ("Para “Desistir”", ["reason"]),
    ]


def test_reassignment_picks_a_member_and_never_the_current_assignee(monkeypatch):
    people = [(str(uuid4()), "Ana"), (str(uuid4()), "Bruno")]
    form = views.ReassignForm(people=people, assignee_id=people[0][0])
    field = form.fields["to_user"]
    assert field.widget.attrs.get("data-combobox") == ""
    assert [label for _, label in field.choices] == ["Escolha uma pessoa", "Bruno"]
    assert form.fields["comment"].widget.__class__.__name__ == "Textarea"
    assert form["to_user"].html_name == "reassign-to_user"
