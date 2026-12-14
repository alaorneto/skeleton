"""Irreversible actions go through the confirmation page (issue 955, docs/ui-design.md).

A btn-danger-outline button is the entry of a destructive action: it is a GET link to the
confirmation page (skeleton.web.confirm.confirmation_step), never the submit of a POST form. A
POST form may carry one only when the action can be undone from the interface (data-reversible:
deactivate what can be reactivated, archive) or is a decision that deletes nothing
(data-decision: reject an approval), or when the server answers it with the confirmation page
(data-confirms: a flow task action with danger=True). The final btn-danger submit of a
confirmation page is fine.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORM = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S | re.I)
POST = re.compile(r"method=[\"']post[\"']", re.I)
# A submit styled as the entry of a destructive action; a GET link to the confirmation page inside
# the form (Remover at the end of the edit form's bar, #1279) is the right entry and passes.
OUTLINE = re.compile(r"<(?:button|input)\b[^>]*class=[\"'][^\"']*\bbtn-danger-outline\b", re.I)


def templates():
    for root in (ROOT / "skeleton", ROOT / "examples"):
        yield from sorted(root.rglob("templates/**/*.html"))


def test_destructive_post_forms_are_confirmed_or_declared_reversible():
    problems = []
    for path in templates():
        text = path.read_text(encoding="utf-8")
        for match in FORM.finditer(text):
            attrs, body = match.group(1), match.group(2)
            if not POST.search(attrs) or not OUTLINE.search(body):
                continue
            if any(mark in attrs for mark in ("data-reversible", "data-decision", "data-confirms")):
                continue
            line = text[: match.start()].count("\n") + 1
            problems.append(f"{path.relative_to(ROOT).as_posix()}:{line}")
    assert problems == [], (
        "Destructive POST without confirmation: link to the confirmation page or declare "
        "data-reversible / data-decision / data-confirms (docs/ui-design.md):\n" + "\n".join(problems)
    )
