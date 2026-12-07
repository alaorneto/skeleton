"""Placeholders of document texts: a closed grammar whose values never become Markdown (#1184)."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from skeleton.common.markdown import render_html
from skeleton.documents.fields import PAGE_MARK, PAGES_MARK, escape_markdown, fill, validate_text
from skeleton.documents.rendering import DEFAULT_PAGE_NUMBER_FORMAT, PageSpec


def test_known_placeholders_and_literal_braces_are_accepted():
    text = validate_text("Olá, {cliente}. Use {{chaves}}.\r\nFim", allowed={"cliente"})
    assert text == "Olá, {cliente}. Use {{chaves}}.\nFim"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("{desconhecido}", "unknown_placeholder"),
        ("{cliente.__class__}", "invalid_placeholder"),
        ("{Cliente}", "invalid_placeholder"),
        ("chave { solta", "unbalanced_brace"),
        ("controle \x07", "control_char"),
    ],
)
def test_wrong_texts_are_refused_with_a_code(text, code):
    with pytest.raises(ValidationError) as caught:
        validate_text(text, allowed={"cliente"})
    assert caught.value.code == code


def test_a_value_never_becomes_markdown_or_html():
    value = "**negrito** [link](https://exemplo.test) <script>alert(1)</script> # título\n- item"
    html = render_html(fill("Nome: {nome}", {"nome": value}))
    assert "<strong>" not in html
    assert "<a " not in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<h1>" not in html and "<li>" not in html
    assert "**negrito**" in html


def test_escape_markdown_keeps_one_line_and_drops_the_page_marks():
    assert escape_markdown(f"a\nb{PAGE_MARK}{PAGES_MARK}") == "a b"
    assert escape_markdown(None) == ""
    assert escape_markdown(12) == "12"


def test_page_counters_become_marks_only_where_asked():
    assert fill("{pagina}/{paginas}", {}, page_counters=True) == f"{PAGE_MARK}/{PAGES_MARK}"
    assert fill("{pagina}", {"pagina": "3"}) == "3"
    # A mark typed by a person is removed before anything else.
    assert fill(f"x{PAGE_MARK}y", {}, page_counters=True) == "xy"


def test_page_spec_reports_each_wrong_field():
    assert PageSpec().problems() == []
    wrong = PageSpec(
        page_size="A3",
        orientation="sideways",
        margin_top_mm=2,
        font_family="comic",
        font_size_pt=40,
        line_height=True,
        page_numbers="top",
        logo_position="up",
        logo_height_mm=0,
        letterhead_pages="odd",
        page_number_format="{pagina} {total}",
    )
    assert set(wrong.problems()) == {
        "page_size",
        "orientation",
        "margin_top_mm",
        "font_family",
        "font_size_pt",
        "line_height",
        "page_numbers",
        "logo_position",
        "logo_height_mm",
        "letterhead_pages",
        "page_number_format",
    }


def test_page_spec_round_trips_through_a_snapshot():
    spec = PageSpec(page_size="A5", orientation="landscape", page_number_format=DEFAULT_PAGE_NUMBER_FORMAT)
    assert PageSpec.from_dict({**spec.as_dict(), "unknown": 1}) == spec


def test_rendering_without_the_engine_has_its_own_code(monkeypatch):
    from skeleton.documents import engine
    from skeleton.documents.rendering import RenderError, render_pdf

    def unavailable():
        raise engine.EngineUnavailable("no engine")

    monkeypatch.setattr(engine, "load", unavailable)
    with pytest.raises(RenderError) as caught:
        render_pdf(PageSpec(), title="t", body_markdown="corpo", values={})
    assert caught.value.code == "renderer_unavailable"
