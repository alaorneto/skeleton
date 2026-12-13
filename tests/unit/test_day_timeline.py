"""The day timeline of the library (#1279): integer positions in quarter hours, cut to the day."""

from datetime import time

import pytest

from skeleton.web.day_timeline import Block, Resource, day_timeline


def test_blocks_become_quarter_hour_columns_cut_to_the_day(subtests):
    timeline = day_timeline(
        start_hour=8,
        end_hour=18,
        now=time(9, 20),
        resources=[
            Resource(
                "Sala Azul",
                free_label="6 livres",
                blocks=[
                    Block(time(8, 0), time(8, 30), "done"),
                    Block(time(7, 0), time(8, 15), "running"),  # Starts before the day: cut.
                    Block(time(17, 30), time(19, 0), "unavailable", label="Fechado"),  # Ends after: cut.
                    Block(time(6, 0), time(7, 0), "reserved"),  # Outside the day: left out.
                ],
            )
        ],
    )
    blocks = timeline["rows"][0]["blocks"]
    with subtests.test("columns"):
        assert timeline["columns"] == 40
        assert [(b["column"], b["until"]) for b in blocks] == [(1, 3), (1, 2), (39, 41)]
    with subtests.test("now and hours"):
        assert timeline["now_column"] == 6
        assert timeline["hours"][0] == {"label": "08h", "column": 1} and timeline["hours"][-1]["column"] == 41
    with subtests.test("the legend lists only the states in use"):
        assert [item["state"] for item in timeline["legend"]] == ["done", "running", "unavailable"]


def test_bad_input_is_refused():
    with pytest.raises(ValueError):
        day_timeline(start_hour=18, end_hour=8, resources=[])
    with pytest.raises(ValueError):
        day_timeline(start_hour=8, end_hour=9, resources=[Resource("x", blocks=[Block(time(8), time(9), "other")])])


def test_the_component_places_blocks_with_the_nonce_never_a_style_attribute():
    from django.template.loader import render_to_string

    timeline = day_timeline(
        start_hour=8,
        end_hour=10,
        now=time(9, 0),
        resources=[Resource("Sala <b>", blocks=[Block(time(8, 15), time(9, 0), "waiting", label="<i>")])],
    )
    html = render_to_string(
        "skeleton/web/components/day-timeline.html", {"timeline": timeline, "id": "hoje", "csp_nonce": "n0nce"}
    )
    assert '<style nonce="n0nce">' in html and "#hoje .r0b0{grid-column:2/5}" in html
    assert " style=" not in html.replace('<style nonce="n0nce">', "")
    assert "Sala &lt;b&gt;" in html and "&lt;i&gt;" in html  # Labels are text.
    assert "Agora · 09:00" in html


def test_category_and_slot_markup():
    from django.template.loader import render_to_string

    html = render_to_string("skeleton/web/components/category.html", {"color": "teal", "label": "Retorno"})
    assert 'class="category-dot category-teal"' in html and "Retorno" in html
