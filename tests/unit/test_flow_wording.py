"""The plain words of a flow (#1487): sentences by the names of the steps, never by their keys."""

from skeleton.flows import wording
from skeleton.flows.spec import FlowSpec, Sla
from skeleton.flows.starters import free_key, simple_approval, slug


def approval(**changes):
    return simple_approval(key="app.purchase", label="Compra", subject_table="app.request", **changes)


def test_paths_are_sentences_and_a_missing_result_is_said():
    spec = approval()
    said = [path.sentence for path in wording.paths(spec)["approval"]]
    assert said == [
        "Quando for aprovada, termina em “Aprovado”",
        "Quando for recusada, vai para “Corrigir o pedido”",
    ]
    assert wording.paths(spec)["fix"][0].back
    raw = spec.to_json()
    raw["transitions"] = [item for item in raw["transitions"] if item.get("on") != "rejected"]
    missing = [path for path in wording.paths(FlowSpec.from_json(raw))["approval"] if path.index is None]
    assert [path.on for path in missing] == ["rejected"]


def test_a_refused_request_may_end_the_flow():
    spec = approval(refusal="close")
    assert [path.ends for path in wording.paths(spec)["approval"]] == [True, True]
    assert wording.step_count_words(spec) == "1 etapa, com aprovação"


def test_what_a_draft_lacks_names_the_step_and_not_its_key():
    raw = approval().to_json()
    problems = ["step approval: an approval needs the approved and the rejected transitions", "something new"]
    found = wording.missing(problems, raw)
    assert found[0].step == "approval" and found[0].part == "transitions" and "“Aprovação”" in found[0].text
    assert found[1].part == "json" and "something" not in found[1].text


def test_deadlines_read_in_the_largest_exact_unit():
    assert wording.deadline_words(Sla(due_seconds=2 * 86400), None) == "2 dias corridos"
    assert wording.deadline_words(Sla(due_seconds=3 * 3600, business_hours=True), None) == "3 horas úteis"
    assert wording.deadline_words(None, None) == ""


def test_keys_come_from_the_name_without_repeating():
    assert slug("Compra de Férias!") == "compra_de_ferias"
    assert free_key("fix", {"fix", "fix_2"}) not in {"fix", "fix_2"}
