"""The Notes example, copied by derived projects, follows the form design guide (#959)."""

import json
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / "examples/notes/manifest.json"


def test_the_note_form_is_one_page_with_one_section():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    [ui] = manifest["runtime"]["model_ui"]
    form = ui["form"]
    assert "tabs" not in form  # A three-field record needs no tabs.
    [section] = form["sections"]
    assert section["label"] == "Anotação" and "tab_id" not in section
    assert [(field["name"], field["col_span"]) for field in section["fields"]] == [
        ("code", 3),
        ("title", 9),
        ("body", 12),
    ]


def test_the_publication_flow_labels_its_options_in_a_new_version():
    from examples.notes import flows

    audience = flows.REQUEST.fields[0]
    assert audience.choices == ("internal", "public")
    assert audience.choice_labels == ("Interno", "Público externo")
    assert flows.PUBLICATION_FLOW.version == 3
    assert any(step.assignees_configurable for step in flows.PUBLICATION_FLOW.steps)
