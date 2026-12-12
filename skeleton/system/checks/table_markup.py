"""skeleton.W069 (#1212): a table in an app's templates that leaves the shape of the core's tables.

The templates of every installed app outside the ``skeleton`` package are read as text
(``skeleton.system.table_markup``), never rendered nor imported. A table is its own card
(``<div class="table-scroll table-stack">``), never sits inside a ``.card``, keeps its headings
and ends its loop of rows with ``components/empty-row.html`` (message and the concept's icon). The
core's own templates are held to the same shape by ``tests/unit/test_table_markup.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from django.core.checks import Tags, Warning, register

from skeleton.system.table_markup import TableProblem, table_problems

CORE = "skeleton"


def template_problems(root: Path) -> Iterator[tuple[str, TableProblem]]:
    """``(template name, problem)`` for every ``.html`` under an app's ``templates`` directory."""
    templates = root / "templates"
    if not templates.is_dir():
        return
    for path in sorted(templates.rglob("*.html")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for problem in table_problems(text):
            yield path.relative_to(templates).as_posix(), problem


@register(Tags.templates)
def app_table_markup_checks(app_configs=None, **kwargs):
    from django.apps import apps

    from ..app_registry import all_apps

    warnings = []
    for manifest in all_apps():
        try:
            config = apps.get_app_config(manifest.app_label)
        except LookupError:
            continue
        if config.name == CORE or config.name.startswith(CORE + "."):
            continue
        for name, problem in template_problems(Path(config.path)):
            warnings.append(
                Warning(
                    f"The template {name} of the app {manifest.app_label} (line {problem.line}): {problem.message}.",
                    hint='Wrap the table in <div class="table-scroll table-stack">, keep the heading outside any '
                    '.card and end the loop with {% empty %}{% include "skeleton/web/components/empty-row.html" '
                    "with colspan=... message=... icon=...|concept_icon %} (docs/ui-design.md#tabelas).",
                    obj=f"{manifest.app_label}:{name}",
                    id="skeleton.W069",
                )
            )
    return warnings
