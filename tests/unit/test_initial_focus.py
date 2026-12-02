"""Every page opens with the focus where the person starts (#1098).

The rule itself runs in the browser (``site.js``); these tests keep its contract with the templates:
one explicit ``autofocus`` at most per template, the pages without ``site.js`` carrying their own,
and the supplementary regions of a page staying out of the rule.
"""

import re
from pathlib import Path

import pytest
from django.template.loader import render_to_string
from django.utils import translation

ROOT = Path(__file__).resolve().parents[2]
SITE_JS = ROOT / "skeleton" / "web" / "static" / "skeleton" / "web" / "site.js"
AUTOFOCUS = re.compile(r"<[a-z][^<>]*\sautofocus[\s>=]", re.IGNORECASE)
# Regions that complement a page (and come after its own content) never take the initial focus.
SUPPLEMENTARY = (
    "skeleton/comments/templates/skeleton/comments/panel.html",
    "skeleton/files/templates/skeleton/files/attachments_panel.html",
    "skeleton/web/templates/skeleton/web/slots/panel.html",
)


def templates():
    for base in (ROOT / "skeleton", ROOT / "examples"):
        yield from sorted(path for path in base.rglob("*.html") if "templates" in path.parts)


def test_a_template_marks_one_autofocus_at_most():
    many = [
        str(path.relative_to(ROOT))
        for path in templates()
        if len(AUTOFOCUS.findall(path.read_text(encoding="utf-8"))) > 1
    ]
    assert not many, f"Mais de um autofocus no mesmo template: {many}"


@pytest.mark.parametrize(
    ("name", "action"),
    [("404.html", 'href="/"'), ("500.html", 'href="/"'), ("403_csrf.html", 'href="/accounts/login/"')],
)
def test_standalone_error_pages_focus_their_action(name, action):
    # Error pages do not load site.js: the action carries autofocus itself, and only one does.
    with translation.override("pt-br"):
        html = render_to_string(name)
    assert "site.js" not in html
    focused = re.findall(r"<a\b[^>]*\sautofocus[^>]*>", html)
    assert len(focused) == 1 and action in focused[0], focused


def test_site_js_places_the_initial_focus_in_order():
    source = SITE_JS.read_text(encoding="utf-8")
    block = source[source.index("// Initial focus (#1098)") :]
    steps = [
        "location.hash.length > 1",
        'querySelector("[autofocus]")',
        'main.querySelectorAll("form")',
        'matches(".btn, .button")',
    ]
    positions = [block.index(step) for step in steps]
    assert positions == sorted(positions)
    # The error summary keeps the focus it took earlier in the script.
    assert source.index("if (summary) summary.focus();") < source.index("// Initial focus (#1098)")
    for rule in ("[data-no-initial-focus]", 'form.closest("table")', "preventScroll: true", "comboboxes.get(element)"):
        assert rule in block, rule
    # A confirmation of an irreversible action opens on Cancel, never on the red button.
    assert (
        'action.matches(".btn-danger")) action = (action.closest(".form-actions, form") || main).querySelector(".btn-secondary")'
        in block
    )


@pytest.mark.parametrize(
    "relative",
    [
        "skeleton/web/templates/skeleton/web/components/confirm-card.html",
        "skeleton/web/templates/skeleton/web/leave.html",
        "skeleton/web/templates/skeleton/web/pages/editor-delete.html",
        "skeleton/web/templates/skeleton/web/form.html",
        "skeleton/notifications/templates/skeleton/notifications/settings/confirm.html",
        "skeleton/web/templates/skeleton/web/platform/notifications/confirm.html",
    ],
)
def test_destructive_confirmations_offer_cancel_next_to_the_red_button(relative):
    # site.js gives the focus to the Cancel beside the final btn-danger, in the same form-actions.
    text = (ROOT / relative).read_text(encoding="utf-8")
    actions = re.search(r'<div class="form-actions">.*?</div>', text, re.S).group(0)
    assert "btn-danger" in actions and "btn btn-secondary" in actions


@pytest.mark.parametrize("relative", SUPPLEMENTARY)
def test_supplementary_regions_stay_out_of_the_initial_focus(relative):
    first_tag = re.search(r"<(section|div)\b[^>]*>", (ROOT / relative).read_text(encoding="utf-8")).group(0)
    assert "data-no-initial-focus" in first_tag


def test_design_guide_documents_the_rule():
    guide = (ROOT / "docs" / "ui-design.md").read_text(encoding="utf-8")
    assert "### Foco inicial" in guide and "data-no-initial-focus" in guide and "(#foco-inicial)" in guide
