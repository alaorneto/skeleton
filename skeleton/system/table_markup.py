"""The shape every table of a page follows (#1212), read from the template's text.

A table of the core or of an app is its own card (``<div class="table-scroll table-stack">``), never
sits inside another ``.card`` and, when its rows come from one ``{% for %}``, ends the loop with the
empty row of the core (``{% empty %}{% include "skeleton/web/components/empty-row.html" with
colspan=... message=... %}``) so an empty list still shows the headings and says why it is empty.

The analysis only reads text: no Django, no template rendering and no import of app code. It is
used by ``tests/unit/test_table_stack.py`` for the core and by ``skeleton.W069`` for the apps.
Tables inside a cell (the audit's diff), presentation tables (e-mail) and the template conditionals
around a whole table (``{% if rows %}<table>``: an optional section) are left alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EMPTY_ROW = "skeleton/web/components/empty-row.html"

_TOKEN = re.compile(
    r"\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}"
    r"|\{#.*?#\}"
    r"|<!--.*?-->"
    r"|(?P<tag>\{%.*?%\})"
    r"|<(?P<close>/?)(?P<name>[a-zA-Z][\w-]*)(?P<attrs>(?:\{%.*?%\}|\{\{.*?\}\}|[^>])*)>",
    re.S,
)
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})
_CLASS = re.compile(r"""\bclass\s*=\s*(["'])(?P<value>.*?)\1""", re.S)
_FOR = re.compile(r"\{%\s*for\s+.+?\s+in\s+(?P<iterable>[\w.]+)")
_INCLUDE_EMPTY_ROW = re.compile(r"""\{%\s*include\s+["']""" + re.escape(EMPTY_ROW) + r"""["'](?P<args>.*?)%\}""", re.S)


@dataclass(frozen=True)
class TableProblem:
    line: int
    code: str
    message: str


@dataclass
class _Element:
    name: str
    classes: frozenset[str]


def _classes(attrs: str) -> frozenset[str]:
    match = _CLASS.search(attrs)
    if match is None:
        return frozenset()
    value = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", " ", match.group("value"), flags=re.S)
    return frozenset(value.split())


def _tag_word(tag: str) -> str:
    inner = tag[2:-2].strip()
    return inner.split(None, 1)[0] if inner else ""


def _innermost(elements: list[_Element], name: str) -> int:
    for index in range(len(elements) - 1, -1, -1):
        if elements[index].name == name:
            return index
    return -1


def _guarded(iterable: str, conditions: list[str]) -> bool:
    """The whole table sits inside ``{% if <iterable> %}``: it is shown only when there are rows."""
    pattern = re.compile(r"(?<![\w.])" + re.escape(iterable) + r"(?![\w.])")
    for condition in conditions:
        expression = condition[2:-2].strip().split(None, 1)[-1]
        if not expression.startswith("not ") and pattern.search(expression):
            return True
    return False


def _loop_problem(body: str, conditions: list[str]) -> str | None:
    """The tbody's rows come from one loop: it must end with the empty row of the core."""
    stripped = body.strip()
    loop = _FOR.match(stripped)
    if loop is None:
        return None
    depth, empty_at, end_at = 0, None, None
    for match in re.finditer(r"\{%.*?%\}", stripped, re.S):
        word = _tag_word(match.group(0))
        if word == "for":
            depth += 1
        elif word == "endfor":
            depth -= 1
            if depth == 0:
                end_at = match.start()
                break
        elif word == "empty" and depth == 1:
            empty_at = match.end()
    if end_at is None:
        return None
    inner = stripped[loop.end() : end_at]
    inner = re.sub(r"^.*?%\}", "", inner, count=1, flags=re.S)
    first = re.sub(r"^(\s|\{%\s*(with|if)\b.*?%\})*", "", inner, flags=re.S)
    if not first.startswith("<tr"):
        return None
    if empty_at is None:
        if _guarded(loop.group("iterable"), conditions):
            return None
        return "a loop of rows without {% empty %}: an empty list leaves the table without a row"
    include = _INCLUDE_EMPTY_ROW.search(stripped[empty_at:end_at])
    if include is None:
        return f"the {{% empty %}} of the loop does not include {EMPTY_ROW}"
    for argument in ("message", "icon"):
        if not re.search(r"(?<![\w.])" + argument + r"=", include.group("args")):
            return f"the empty row ({EMPTY_ROW}) has no {argument}="
    return None


def table_problems(text: str) -> list[TableProblem]:
    """Every place where a template's tables leave the shape of the core, in order."""
    problems: list[TableProblem] = []
    elements: list[_Element] = []
    conditions: list[str] = []
    tables: list[tuple[int, int, list[str]]] = []  # (line, depth of the table, open conditions)
    tbody_start: tuple[int, int, int, list[str]] | None = None
    heads: set[int] = set()

    def line_of(offset: int) -> int:
        return text.count("\n", 0, offset) + 1

    for match in _TOKEN.finditer(text):
        if match.group("tag"):
            word = _tag_word(match.group("tag"))
            if word == "if":
                conditions.append(match.group("tag"))
            elif word == "endif" and conditions:
                conditions.pop()
            continue
        name = (match.group("name") or "").lower()
        if not name:
            continue
        if match.group("close"):
            if name == "tbody" and tbody_start is not None and _innermost(elements, "tbody") == tbody_start[1]:
                line, _, offset, open_conditions = tbody_start
                message = _loop_problem(text[offset : match.start()], open_conditions)
                if message is not None:
                    problems.append(TableProblem(line, "empty_row", message))
                tbody_start = None
            for index in range(len(elements) - 1, -1, -1):
                if elements[index].name == name:
                    del elements[index:]
                    break
            continue
        attrs = match.group("attrs") or ""
        if name == "table":
            line = line_of(match.start())
            in_cell = any(element.name in {"td", "th"} for element in elements)
            if not in_cell and "presentation" not in attrs:
                parent = elements[-1] if elements else None
                if parent is None or parent.name != "div" or "table-scroll" not in parent.classes:
                    problems.append(
                        TableProblem(line, "wrapper", 'a <table> outside <div class="table-scroll table-stack">')
                    )
                elif any("card" in element.classes for element in elements[:-1]):
                    problems.append(
                        TableProblem(
                            line, "card", "a table inside a .card: the table is the card, the heading goes outside"
                        )
                    )
                tables.append((line, len(elements), list(conditions)))
            else:
                tables.append((line, -1, []))
        elif name == "thead" and tables:
            heads.add(tables[-1][0])
        elif name == "tbody" and tables and tables[-1][1] >= 0 and tbody_start is None:
            if tables[-1][0] not in heads:
                problems.append(
                    TableProblem(
                        tables[-1][0], "head", "a table without <thead>: the headings stay visible even when empty"
                    )
                )
            tbody_start = (tables[-1][0], len(elements), match.end(), tables[-1][2])
        if name not in _VOID and not attrs.rstrip().endswith("/"):
            elements.append(_Element(name, _classes(attrs)))
    return problems
