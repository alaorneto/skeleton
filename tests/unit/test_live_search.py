"""Fields searched on the server and the answer of their route (#1348)."""

from __future__ import annotations

import json
import logging

import pytest
from django import forms
from django.test import RequestFactory

from skeleton.system.import_boundary import PUBLIC_CORE_NAMES
from skeleton.web.form_widgets import LiveChoiceField, LiveMultipleChoiceField, LiveSearch, LiveSearchMultiple
from skeleton.web.live_search import TERM_MAX_LENGTH, LiveOption, live_search_response

CATALOG = {
    "a1": LiveOption("a1", "Ana Souza", "Cliente desde 2024"),
    "b2": LiveOption("b2", "Bruno Costa"),
    "c3": LiveOption("c3", "Carla <Lima>", 'detalhe "com" <tags>'),
}
HIDDEN = {"z9"}  # exists, but the actor may not choose it


class Calls:
    def __init__(self) -> None:
        self.resolved: list[list[str]] = []
        self.searched: list[str] = []

    def resolve(self, values):
        self.resolved.append(list(values))
        return [CATALOG[value] for value in values if value in CATALOG]

    def search(self, term):
        self.searched.append(term)
        return (option for option in CATALOG.values() if term.lower() in option.label.lower())


def make_form(calls: Calls, **extra):
    class PickForm(forms.Form):
        person = LiveChoiceField(source="/o/demo/people/search/", resolve=calls.resolve, **extra)
        people = LiveMultipleChoiceField(
            source="/o/demo/people/search/", resolve=calls.resolve, required=False, max_choices=2
        )

    return PickForm


@pytest.fixture
def rf():
    return RequestFactory()


def test_public_names():
    assert {"LiveChoiceField", "LiveMultipleChoiceField", "LiveSearch", "LiveSearchMultiple"} <= PUBLIC_CORE_NAMES[
        "skeleton.web.form_widgets"
    ]
    assert {"LiveOption", "live_search_response", "TERM_MAX_LENGTH"} <= PUBLIC_CORE_NAMES["skeleton.web.live_search"]


def test_widget_draws_the_source_and_only_the_current_choice():
    calls = Calls()
    form = make_form(calls)(initial={"person": "a1", "people": ["b2", "c3"]})
    html = str(form["person"])
    assert 'data-combobox-source="/o/demo/people/search/"' in html
    assert '<option value="a1" selected data-detail="Cliente desde 2024">Ana Souza</option>' in html
    assert 'value="b2"' not in html  # not chosen here, and nothing suggested
    assert '<option value="">Digite para buscar</option>' in html
    many = str(form["people"])
    assert "multiple" in many and 'value=""' not in many
    assert "Carla &lt;Lima&gt;" in many and 'data-detail="detalhe &quot;com&quot; &lt;tags&gt;"' in many
    assert calls.resolved == [["a1"], ["b2", "c3"]]


def test_suggestions_come_after_the_choice_without_repeats():
    calls = Calls()
    form = make_form(calls, suggest=lambda: [CATALOG["a1"], CATALOG["b2"]], placeholder="Busque uma pessoa")(
        initial={"person": "a1"}
    )
    html = str(form["person"])
    assert html.index('value="a1"') < html.index('value="b2"')
    assert html.count('value="a1"') == 1
    assert '<option value="">Busque uma pessoa</option>' in html


def test_a_value_the_actor_may_not_choose_is_refused_and_not_drawn():
    calls = Calls()
    form = make_form(calls)(data={"person": "z9", "people": ["a1", "z9"]})
    assert not form.is_valid()
    assert form.errors["person"] == ["Escolha uma opção da lista."]
    assert form.errors["people"] == ["Escolha uma opção da lista."]
    assert 'value="z9"' not in str(form["person"]) + str(form["people"])


def test_valid_values_are_cleaned_once_and_in_order():
    calls = Calls()
    form = make_form(calls)(data={"person": " b2 ", "people": ["c3", "a1", "c3"]})
    assert form.is_valid(), form.errors
    assert form.cleaned_data == {"person": "b2", "people": ["c3", "a1"]}
    str(form["person"]), str(form["people"])
    # resolve ran once per field for validation; drawing reuses what it found.
    assert calls.resolved == [["b2"], ["c3", "a1"]]


def test_required_and_max_choices():
    calls = Calls()
    form = make_form(calls)(data={"person": "", "people": ["a1", "b2", "c3"]})
    assert not form.is_valid()
    assert "person" in form.errors
    assert form.errors["people"] == ["Escolha no máximo 2 opções."]


def test_has_changed_ignores_order():
    field = LiveMultipleChoiceField(source="/x/", resolve=Calls().resolve)
    assert not field.has_changed(["a1", "b2"], ["b2", "a1"])
    assert field.has_changed(["a1"], ["a1", "b2"])


def test_fields_do_not_share_what_they_resolved():
    calls = Calls()
    form_class = make_form(calls)
    form_class(data={"person": "a1"}).is_valid()
    form_class(data={"person": "a1"}).is_valid()
    assert calls.resolved[:2] == [["a1"], ["a1"]]


def test_plain_widgets_keep_the_local_combobox():
    assert "data-combobox-source" not in LiveSearch().render("x", None)
    assert "data-combobox-source" not in LiveSearchMultiple().render("x", None)


def test_route_answers_only_post(rf):
    calls = Calls()
    response = live_search_response(rf.get("/search/", {"q": "ana"}), calls.search)
    assert response.status_code == 405
    assert calls.searched == []


def test_route_answers_the_results_as_data(rf):
    calls = Calls()
    response = live_search_response(rf.post("/search/", {"q": "  s  "}), calls.search, min_length=1)
    data = json.loads(response.content)
    assert response.status_code == 200
    assert data == {
        "results": [
            {"value": "a1", "label": "Ana Souza", "detail": "Cliente desde 2024"},
            {"value": "b2", "label": "Bruno Costa", "detail": ""},
        ],
        "more": False,
    }
    assert calls.searched == ["s"]
    assert "no-store" in response["Cache-Control"]


def test_route_limits_and_says_there_is_more(rf):
    response = live_search_response(rf.post("/search/", {"q": "a"}), Calls().search, limit=1, min_length=1)
    data = json.loads(response.content)
    assert [item["value"] for item in data["results"]] == ["a1"]
    assert data["more"] is True


def test_short_term_does_not_search(rf):
    calls = Calls()
    data = json.loads(live_search_response(rf.post("/search/", {"q": "a"}), calls.search).content)
    assert data == {"results": [], "more": False}
    assert calls.searched == []


def test_long_term_is_refused_without_echoing_it(rf, caplog):
    calls = Calls()
    term = "segredo" + "x" * TERM_MAX_LENGTH
    with caplog.at_level(logging.DEBUG):
        response = live_search_response(rf.post("/search/", {"q": term}), calls.search)
    assert response.status_code == 400
    assert term not in response.content.decode()
    assert calls.searched == []
    assert "segredo" not in caplog.text
