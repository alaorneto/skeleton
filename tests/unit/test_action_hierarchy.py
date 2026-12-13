"""Hierarchy of actions in the core templates (#1261): a table row never carries a primary button.

The primary is the one action of a header or a form; the action that moves a row forward is
``btn-soft`` and the others are links or the "…" menu (docs/ui-design.md, "Ações pela intenção").
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "skeleton"
CELL = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)


def test_no_primary_button_inside_a_table_cell(subtests):
    for template in sorted(ROOT.rglob("templates/**/*.html")):
        text = template.read_text(encoding="utf-8")
        for cell in CELL.findall(text):
            with subtests.test(template=str(template.relative_to(ROOT))):
                assert "btn-primary" not in cell


TOOLBAR = re.compile(r'<nav class="toolbar"[^>]*>(.*?)</nav>', re.S)
MORE = re.compile(r'<details class="more-menu">.*?</details>', re.S)
# Toolbars whose buttons belong to exclusive states, so at most three ever show together.
EXCLUSIVE_STATES = {
    "flows/templates/skeleton/flows/instance.html": "suspend, resume and retry each need a different state",
}


def test_a_page_header_shows_at_most_three_actions(subtests):
    """Primary plus up to two secondaries; the rest in the "…" menu, which counts as one (#1261)."""
    for template in sorted(ROOT.rglob("templates/**/*.html")):
        name = template.relative_to(ROOT).as_posix()
        if name in EXCLUSIVE_STATES:
            continue
        for toolbar in TOOLBAR.findall(template.read_text(encoding="utf-8")):
            visible = MORE.sub('<span class="btn more">', toolbar)
            with subtests.test(template=name):
                assert len(re.findall(r'class="btn ', visible)) <= 3


EMPTY = re.compile(r'\{% include "skeleton/web/components/empty-(?:row|state)\.html"([^%]*)%\}')


def test_every_empty_list_says_the_next_step(subtests):
    """An empty list says why it is empty and what to do next: a hint or an action (#1261)."""
    for template in sorted(ROOT.rglob("templates/**/*.html")):
        name = template.relative_to(ROOT).as_posix()
        for args in EMPTY.findall(template.read_text(encoding="utf-8")):
            with subtests.test(template=name, args=args.strip()[:60]):
                assert "hint=" in args or "action_url=" in args
