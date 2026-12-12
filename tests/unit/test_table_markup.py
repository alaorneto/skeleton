"""Every table of the core keeps the shape of the platform inbox, also when empty (#1212).

The table is its own card (``div.table-scroll``), never sits inside a ``.card``, keeps its headings
and ends its loop of rows with the empty row of the core, with a message and the concept's icon.
The same analysis (``skeleton.system.table_markup``) warns the apps through ``skeleton.W069``.
"""

from pathlib import Path

import pytest

from skeleton.system.table_markup import table_problems

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [ROOT / "skeleton", ROOT / "examples"]
# Not pages: e-mail layout tables.
SKIPPED_DIRECTORIES = ("skeleton/web/templates/skeleton/email/",)
# A table that may keep its loop without an empty row, with the reason. The list may only shrink.
ALLOWED = {
    (
        "skeleton/web/templates/skeleton/web/settings/business_hours.html",
        "empty_row",
    ): "os sete dias da semana: linhas fixas",
}

EMPTY = (
    '{% include "skeleton/web/components/empty-row.html" with colspan=2 message=_("Nada.") icon="apps"|concept_icon %}'
)
HEAD = '<thead><tr><th scope="col">A</th><th scope="col">B</th></tr></thead>'


def _codes(text):
    return [problem.code for problem in table_problems(text)]


def _core_problems():
    for source in SOURCES:
        for path in sorted(source.rglob("*.html")):
            relative = path.relative_to(ROOT).as_posix()
            if relative.startswith(SKIPPED_DIRECTORIES):
                continue
            for problem in table_problems(path.read_text(encoding="utf-8")):
                yield relative, problem


def test_every_table_of_the_core_keeps_the_shape():
    problems = [
        f"{relative}:{problem.line} {problem.message}"
        for relative, problem in _core_problems()
        if (relative, problem.code) not in ALLOWED
    ]
    assert problems == []


def test_the_allowlist_has_no_stale_entries():
    found = {(relative, problem.code) for relative, problem in _core_problems()}
    assert set(ALLOWED) <= found


def test_a_table_in_the_shape_passes():
    text = (
        '<h2 class="section-heading">X</h2><div class="table-scroll table-stack"><table>' + HEAD + "<tbody>\n"
        '{% for row in rows %}<tr><td data-label="A">{{ row.a }}</td><td data-label="B">{% if row.b > 1 %}b{% endif %}</td></tr>'
        + "{% empty %}"
        + EMPTY
        + "{% endfor %}\n</tbody></table></div>"
    )
    assert _codes(text) == []


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (
            "<table>"
            + HEAD
            + "<tbody>{% for r in rows %}<tr><td></td></tr>{% empty %}"
            + EMPTY
            + "{% endfor %}</tbody></table>",
            "wrapper",
        ),
        ('<div class="mt-4"><table>' + HEAD + "<tbody></tbody></table></div>", "wrapper"),
        (
            '<section class="card"><h2>X</h2><div class="table-scroll"><table>'
            + HEAD
            + "<tbody></tbody></table></div></section>",
            "card",
        ),
        ('<div class="table-scroll"><table><tbody><tr><td>x</td></tr></tbody></table></div>', "head"),
        (
            '<div class="table-scroll"><table>'
            + HEAD
            + "<tbody>{% for r in rows %}<tr><td></td></tr>{% endfor %}</tbody></table></div>",
            "empty_row",
        ),
        (
            '<div class="table-scroll"><table>'
            + HEAD
            + "<tbody>{% for r in rows %}{% with x=r.x %}<tr><td></td></tr>{% endwith %}"
            '{% empty %}<tr><td colspan="2">Nada.</td></tr>{% endfor %}</tbody></table></div>',
            "empty_row",
        ),
        (
            '<div class="table-scroll"><table>' + HEAD + "<tbody>{% for r in rows %}<tr><td></td></tr>{% empty %}"
            '{% include "skeleton/web/components/empty-row.html" with colspan=2 icon="apps"|concept_icon %}{% endfor %}</tbody></table></div>',
            "empty_row",
        ),
        (
            '<div class="table-scroll"><table>' + HEAD + "<tbody>{% for r in rows %}<tr><td></td></tr>{% empty %}"
            '{% include "skeleton/web/components/empty-row.html" with colspan=2 message=_("Nada.") %}{% endfor %}</tbody></table></div>',
            "empty_row",
        ),
    ],
    ids=["bare", "wrong-wrapper", "inside-card", "no-head", "no-empty", "own-empty-row", "no-message", "no-icon"],
)
def test_a_table_out_of_shape_is_named(text, code):
    assert code in _codes(text)


def test_what_the_analysis_leaves_alone():
    guarded = (
        '{% if rows %}<div class="table-scroll"><table>'
        + HEAD
        + "<tbody>{% for r in rows %}<tr><td></td></tr>{% endfor %}"
        "</tbody></table></div>{% endif %}"
    )
    in_cell = (
        '<div class="table-scroll"><table>'
        + HEAD
        + '<tbody>{% for r in rows %}<tr><td><div class="audit-changes"><table>'
        "<tbody>{% for c in r.changes %}<tr><td></td></tr>{% endfor %}</tbody></table></div></td></tr>{% empty %}"
        + EMPTY
        + "{% endfor %}</tbody></table></div>"
    )
    fixed_rows = (
        '<div class="table-scroll"><table>'
        + HEAD
        + "<tbody><tr><td>a</td></tr>{% for r in rows %}<tr><td></td></tr>{% endfor %}</tbody></table></div>"
    )
    presentation = '<table role="presentation"><tr><td>e-mail</td></tr></table>'
    commented = "{% comment %}<table>{% endcomment %}{# <table> #}<!-- <table> -->"
    for text in (guarded, in_cell, fixed_rows, presentation, commented):
        assert _codes(text) == [], text


def test_a_negated_condition_does_not_guard_the_table():
    text = (
        '{% if not rows %}<div class="table-scroll"><table>'
        + HEAD
        + "<tbody>{% for r in rows %}<tr><td></td></tr>{% endfor %}"
        "</tbody></table></div>{% endif %}"
    )
    assert _codes(text) == ["empty_row"]


def test_the_line_points_at_the_table():
    text = "<p>a</p>\n<p>b</p>\n<table></table>"
    assert [problem.line for problem in table_problems(text)] == [3]


def test_template_problems_reads_an_apps_templates(tmp_path):
    from skeleton.system.checks.table_markup import template_problems

    folder = tmp_path / "templates" / "sample"
    folder.mkdir(parents=True)
    (folder / "list.html").write_text('<section class="card"><table></table></section>', encoding="utf-8")
    (folder / "ok.html").write_text("<p>sem tabela</p>", encoding="utf-8")
    assert [(name, problem.code) for name, problem in template_problems(tmp_path)] == [("sample/list.html", "wrapper")]
    assert list(template_problems(tmp_path / "missing")) == []


@pytest.mark.needs_example_app
def test_w069_points_at_an_app_table_out_of_shape(monkeypatch, subtests):
    from skeleton.system.checks import table_markup

    with subtests.test("the example app as it ships"):
        assert table_markup.app_table_markup_checks() == []

    real = table_markup.template_problems

    def with_a_bare_table(root):
        yield from real(root)
        if root.name == "notes":
            yield "example_notes/extra.html", table_problems("<p></p>\n<table></table>")[0]

    monkeypatch.setattr(table_markup, "template_problems", with_a_bare_table)
    with subtests.test("a bare table"):
        (warning,) = table_markup.app_table_markup_checks()
        assert warning.id == "skeleton.W069"
        assert warning.obj == "example_notes:example_notes/extra.html"
        assert "line 2" in warning.msg and "empty-row.html" in warning.hint
