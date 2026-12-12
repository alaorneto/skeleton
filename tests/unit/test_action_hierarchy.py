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
