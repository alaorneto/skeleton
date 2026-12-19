"""Catálogo e edições mantêm a forma canônica anterior sem as opções novas."""

from skeleton.flows.catalog import describe
from skeleton.flows.editor_views import EdgeForm
from skeleton.flows.spec import Assignment, Field, FlowSpec, Form, Transition, all_of, eq, negate, task, truthy


def test_description_and_digest():
    spec = FlowSpec(
        "sample.flow",
        1,
        "Exemplo",
        "sample",
        "sample.note",
        (task("fill", assignees=(Assignment.starter(),), form=Form(Field("field", sensitive=True))),),
        (Transition("fill", "end", condition=all_of(eq("day", 2), negate(truthy("paid")))),),
    )
    raw = spec.to_json()
    assert "allow_copy" not in raw
    assert "assignees_configurable" not in raw["steps"][0]
    assert "summary" not in raw["steps"][0]["form"]["fields"][0]
    assert FlowSpec.from_json(raw).digest() == spec.digest()
    item = describe(spec)
    assert item["transitions"][0]["when"] == "(day = 2 e não (paid é verdadeiro))"
    assert item["steps"][0]["form"]["fields"][0]["sensitive"]
    assert "responsible" not in spec.to_json()["steps"][0]


def test_tree_uses_only_declared_operators():
    raw = {"owner_app": "sample", "steps": [{"key": "a"}, {"key": "b"}]}
    data = dict(source="a", target="b", combine="any", operator="eq", field="region", value="sul")
    form = EdgeForm(data, raw=raw)
    assert form.is_valid()
    result = form.apply({"condition": {"op": "truthy", "field": "active"}})
    assert result["condition"]["items"][1]["value"] == "sul"
    assert not EdgeForm({**data, "operator": "unknown"}, raw=raw).is_valid()
