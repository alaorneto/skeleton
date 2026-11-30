"""What the record guards will refuse in a migration, found before a release (#1011).

The guard of a record table refuses an ``UPDATE`` that keeps the revision and a ``DELETE`` of a
live row; a migration that does either works on an empty database (the test suite) and fails over
real rows, in production, under maintenance: the case of ``sk_flows.0009`` in 0.11.0 (#987). The
rules read the migration files with ``ast``, without importing them, so the same scan serves the
system check (``skeleton.E054``/``W054``), ``package doctor`` and ``package build``:

- ``E054``: ``RunSQL`` that updates a record table without ``revision = revision + 1``;
- ``E054``: ``RunSQL`` that deletes from a record table;
- ``E054``: ``RunSQL`` that sets a ``skeleton.*`` setting for the session (``SET`` without ``LOCAL``,
  or ``set_config(..., false)``): it outlives the migration and widens what comes after it;
- ``W054``: ``RunPython`` whose function calls ``.update(`` or ``.delete(``: the rows are not known
  statically; a historical model's ``save()`` keeps the revision rule;
- ``W054``: ``RunSQL`` whose text is not a literal (a variable, a call): not verified.

The text of an f-string is read with ``?`` in place of each placeholder, so a table named literally
is still checked. Record tables come from the caller: the models in the system check, and, for an
app scanned from its files, the tables of its own ``InstallRecordInfrastructure`` operations that
are not operational.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

UPDATE = re.compile(
    r"\bUPDATE\s+(?:ONLY\s+)?(?:\"?skeleton\"?\.)?\"?(?P<table>\w+)\"?(?:\s+(?:AS\s+)?\w+)?\s+SET\s+(?P<set>.*?)"
    r"(?=\bFROM\b|\bWHERE\b|\bRETURNING\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
DELETE = re.compile(r"\bDELETE\s+FROM\s+(?:ONLY\s+)?(?:\"?skeleton\"?\.)?\"?(?P<table>\w+)\"?", re.IGNORECASE)
REVISION = re.compile(r"\brevision\s*=\s*(?:\w+\.)?revision\s*\+\s*1\b", re.IGNORECASE)
SESSION_SET = re.compile(r"\bSET\s+(?!LOCAL\b)(?:SESSION\s+)?\"?skeleton\.", re.IGNORECASE)
SESSION_SET_CONFIG = re.compile(r"\bset_config\s*\(\s*'skeleton\.[^']*'\s*,[^,]*,\s*false\s*\)", re.IGNORECASE)
PYTHON_WRITE = re.compile(r"\.(update|delete)\s*\(")


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    operation: str
    message: str
    is_error: bool

    @property
    def code(self) -> str:
        return "skeleton.E054" if self.is_error else "skeleton.W054"


def _text(node: ast.AST | None) -> str | None:
    """The literal text of a SQL argument; an f-string with ``?`` for each placeholder; None otherwise."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "?" for part in node.values)
    if isinstance(node, (ast.List, ast.Tuple)):
        parts = [_text(element.elts[0] if isinstance(element, ast.Tuple) else element) for element in node.elts]
        return None if any(part is None for part in parts) else ";\n".join(parts)  # type: ignore[arg-type]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        return None if left is None or right is None else left + right
    return None


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _argument(call: ast.Call, position: int, keyword: str) -> ast.AST | None:
    for item in call.keywords:
        if item.arg == keyword:
            return item.value
    return call.args[position] if len(call.args) > position else None


def sql_problems(sql: str, record_tables: Iterable[str]) -> list[str]:
    """What the guards or the next migrations would refuse in this SQL (the E054 rules)."""
    tables = set(record_tables)
    problems = []
    for match in UPDATE.finditer(sql):
        if match.group("table") in tables and not REVISION.search(match.group("set")):
            problems.append(
                f"UPDATE of the record table {match.group('table')} without revision = revision + 1: "
                "the guard refuses an update that keeps the revision."
            )
    for match in DELETE.finditer(sql):
        if match.group("table") in tables:
            problems.append(
                f"DELETE from the record table {match.group('table')}: the guard refuses it; "  # noqa: S608 - a message, not SQL
                "use the soft delete of the services, or a data migration that sets deleted_at."
            )
    if SESSION_SET.search(sql) or SESSION_SET_CONFIG.search(sql):
        problems.append(
            "A skeleton.* setting for the whole session: use SET LOCAL (or set_config(..., true)), "
            "which ends with the migration's transaction."
        )
    return problems


def _module_values(tree: ast.Module) -> dict[str, ast.AST]:
    values: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = node.value
    return values


def _functions(tree: ast.Module) -> dict[str, ast.AST]:
    return {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def record_tables_in(directory: Path, app_label: str) -> set[str]:
    """The tables of an app's ``InstallRecordInfrastructure`` operations that are not operational."""
    tables: set[str] = set()
    for path in sorted(Path(directory).glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        values = _module_values(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _name(node.func) == "InstallRecordInfrastructure"):
                continue
            label, model = _argument(node, 0, "app_label"), _argument(node, 1, "model_name")
            if not (isinstance(label, ast.Constant) and isinstance(model, ast.Constant)):
                continue
            specification = _argument(node, 2, "specification")
            if isinstance(specification, ast.Name):
                specification = values.get(specification.id)
            if isinstance(specification, ast.Dict) and any(
                isinstance(key, ast.Constant)
                and key.value == "lifecycle"
                and isinstance(value, ast.Constant)
                and value.value == "operational"
                for key, value in zip(specification.keys, specification.values, strict=False)
            ):
                continue
            if label.value == app_label:
                tables.add(f"{label.value}_{str(model.value).lower()}")
    return tables


def scan_file(path: Path, record_tables: Iterable[str], *, relative_to: Path | None = None) -> list[Violation]:
    """The E054/W054 violations of one migration file."""
    shown = path.relative_to(relative_to).as_posix() if relative_to and path.is_relative_to(relative_to) else str(path)
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    tables = set(record_tables)
    values, functions = _module_values(tree), _functions(tree)
    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kind = _name(node.func)
        if kind == "RunSQL":
            argument = _argument(node, 0, "sql")
            if isinstance(argument, ast.Name) and argument.id in values:
                argument = values[argument.id]
            sql = _text(argument)
            if sql is None:
                violations.append(
                    Violation(
                        shown,
                        node.lineno,
                        "RunSQL",
                        "The SQL is not a literal: the record rules were not verified.",
                        False,
                    )
                )
                continue
            for problem in sql_problems(sql, tables):
                violations.append(Violation(shown, node.lineno, "RunSQL", problem, True))
        elif kind == "RunPython":
            code = _argument(node, 0, "code")
            function = functions.get(code.id) if isinstance(code, ast.Name) else None
            segment = ast.get_source_segment(source, function) if function is not None else None
            if segment and PYTHON_WRITE.search(segment):
                violations.append(
                    Violation(
                        shown,
                        node.lineno,
                        "RunPython",
                        f"{code.id} calls .update() or .delete(): on a record table the guard refuses an update "  # type: ignore[union-attr]
                        "that keeps the revision and any delete; increment revision or use save().",
                        False,
                    )
                )
    return violations


def scan_migrations(
    directory: Path, record_tables: Iterable[str], *, relative_to: Path | None = None
) -> list[Violation]:
    tables = set(record_tables)
    violations = []
    for path in sorted(Path(directory).glob("[0-9]*.py")):
        violations.extend(scan_file(path, tables, relative_to=relative_to))
    return violations
