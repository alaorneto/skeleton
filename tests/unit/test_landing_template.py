"""The marker language of landing pages (#1471): closed, checked before use and always escaped."""

import pytest

from skeleton.common.landing_template import Marker, TemplateProblem, compile_template, render

SCHEMA = {
    "title": Marker("text"),
    "link": Marker("url"),
    "open": Marker("flag"),
    "items": Marker("section", {"label": Marker("text"), "url": Marker("url")}),
}


def show(source, context, **kwargs):
    return render(compile_template(source, SCHEMA, **kwargs), context)


def test_values_sections_and_inverted_sections(subtests):
    cases = (
        ("{{ title }}", {"title": '<b a="1">&\''}, "&lt;b a=&quot;1&quot;&gt;&amp;&#x27;"),
        ("{{title}}", {}, ""),
        ("{{#title}}[{{title}}]{{/title}}", {"title": "x"}, "[x]"),
        ("{{#title}}x{{/title}}{{^title}}vazio{{/title}}", {"title": ""}, "vazio"),
        ("{{#open}}sim{{/open}}{{^open}}não{{/open}}", {"open": True}, "sim"),
        (
            "{{#items}}{{label}}-{{title}};{{/items}}{{^items}}nada{{/items}}",
            {"title": "t", "items": [{"label": "a"}, {"label": "b"}]},
            "a-t;b-t;",
        ),
        ("{{#items}}x{{/items}}{{^items}}nada{{/items}}", {"items": []}, "nada"),
        ("{{#items}}{{label}}{{/items}}", {"items": {"label": "um"}}, "um"),
    )
    for source, context, expected in cases:
        with subtests.test(source=source):
            assert show(source, context) == expected


def test_a_value_is_never_read_as_a_marker():
    assert show("{{ title }}", {"title": "{{ link }}", "link": "/segredo"}) == "{{ link }}"


def test_problems_name_the_code_the_line_and_the_name(subtests):
    cases = (
        ("a\n{{ other }}", "marker_unknown", 2, "other"),
        ("{{ title.upper }}", "marker_syntax", 1, "{{"),
        ("{% load x %}\n{{ title|safe }}", "marker_syntax", 2, "{{"),
        ("{{{ title }}}", "marker_syntax", 1, "{{"),
        ("{{#open}}\n\n", "marker_unclosed", 1, "open"),
        ("{{#open}}{{#title}}{{/open}}{{/title}}", "marker_unclosed", 1, "open"),
        ("{{ open }}", "marker_kind", 1, "open"),
        ("{{ items }}", "marker_kind", 1, "items"),
        ("{{ label }}", "marker_unknown", 1, "label"),
        ("{{&link}}", "marker_syntax", 1, "link"),
        ("{{@preview}}", "marker_syntax", 1, "preview"),
        ("{{#open}}" * 9, "marker_limit", 1, "open"),
    )
    for source, code, line, item in cases:
        with subtests.test(source=source), pytest.raises(TemplateProblem) as raised:
            compile_template(source, SCHEMA)
        assert (raised.value.code, raised.value.line, raised.value.item) == (code, line, item), source


def test_internal_markers_demand_an_address_and_print_only_core_fragments():
    with pytest.raises(TemplateProblem, match="marker_kind"):
        compile_template("{{&title}}", SCHEMA, internal=True)
    nodes = compile_template("{{&link}}{{@preview}}", SCHEMA, internal=True)
    assert render(nodes, {"link": "/a?b&c"}) == "/a?b&amp;c"
    assert render(nodes, {"link": "/a", "preview": "<x>"}, raw={"preview": "<p>"}) == "/a<p>"
