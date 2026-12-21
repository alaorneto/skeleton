"""The closed marker language of a landing page (#1471): values, sections and nothing else.

``{{ name }}`` prints a value, always HTML-escaped. ``{{#name}}…{{/name}}`` prints its content when
the value is filled: once for a text, a flag or an object, once per item for a list.
``{{^name}}…{{/name}}`` prints it when the value is empty. There is no filter, call, attribute,
include or raw output, so a page sent by a person never reaches the Django engine nor an object.

``compile_template(source, schema)`` checks every name against ``schema`` before anything is
stored and returns immutable nodes; ``render(nodes, context)`` takes plain dictionaries. Two
internal markers exist only after ``skeleton.appearance.landing_format`` rewrote the page
(``internal=True``): ``{{&name}}`` is a value at the start of an address, which must be of kind
``url``, and ``{{@name}}`` is a fragment the core itself builds (the preview bar).

Pure on purpose (rule R1): no other ``skeleton.*`` package, no Django.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

__all__ = ["MAX_DEPTH", "MAX_NODES", "Marker", "Node", "TemplateProblem", "compile_template", "render"]

MAX_NODES = 4000
MAX_DEPTH = 8
KINDS = ("text", "url", "flag", "section")
# Never next to another brace: "{{{ name }}}" (raw output elsewhere) is a syntax error here.
TOKEN = re.compile(r"(?<!\{)\{\{\s*([#^/&@]?)\s*([a-z][a-z0-9_]{0,63})\s*\}\}(?!\})")


@dataclass(frozen=True, slots=True)
class Marker:
    """What a name is: ``text``, ``url``, ``flag`` (only a condition) or ``section`` (its own names)."""

    kind: str
    children: Mapping[str, Marker] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Node:
    kind: str  # "literal" | "value" | "raw" | "section" | "inverted"
    text: str  # The literal, or the name.
    nodes: tuple[Node, ...] = ()


class TemplateProblem(ValueError):
    """A page whose markers are wrong: ``code`` is ``marker_syntax``, ``marker_unknown``, ``marker_kind``,
    ``marker_unclosed`` or ``marker_limit``; ``line`` is 1-based and ``item`` the name."""

    def __init__(self, code: str, line: int, item: str = ""):
        super().__init__(f"{code}:{line} {item}".strip())
        self.code = code
        self.line = line
        self.item = item


def _find(scopes: Sequence[Mapping[str, Marker]], name: str) -> Marker | None:
    return next((scope[name] for scope in reversed(scopes) if name in scope), None)


def compile_template(source: str, schema: Mapping[str, Marker], *, internal: bool = False) -> tuple[Node, ...]:
    """The nodes of ``source``, or ``TemplateProblem`` with the line of the first problem."""
    scopes: list[Mapping[str, Marker]] = [schema]
    stack: list[tuple[str, str, int, bool]] = []  # kind, name, line, pushed a scope
    levels: list[list[Node]] = [[]]
    position = line = 0
    count = 0

    def literal(text: str, at: int) -> None:
        if "{{" in text:  # A lone "}}" is fine: the CSS of a <style> ends blocks that way.
            raise TemplateProblem("marker_syntax", at + text[: text.index("{{")].count("\n") + 1, "{{")
        if text:
            levels[-1].append(Node("literal", text))

    for match in TOKEN.finditer(source):
        text = source[position : match.start()]
        literal(text, line)
        line += text.count("\n")
        sign, name = match.group(1), match.group(2)
        at = line + 1
        count += 1
        if count > MAX_NODES:
            raise TemplateProblem("marker_limit", at)
        if sign == "/":
            if not stack or stack[-1][1] != name:
                raise TemplateProblem("marker_unclosed", at, name)
            kind, _, _, pushed = stack.pop()
            if pushed:
                scopes.pop()
            nodes = tuple(levels.pop())
            levels[-1].append(Node(kind, name, nodes))
        elif sign == "@":
            if not internal:
                raise TemplateProblem("marker_syntax", at, name)
            levels[-1].append(Node("raw", name))
        else:
            marker = _find(scopes, name)
            if sign == "&" and not internal:
                raise TemplateProblem("marker_syntax", at, name)
            if marker is None:
                raise TemplateProblem("marker_unknown", at, name)
            if sign in ("#", "^"):
                if len(stack) >= MAX_DEPTH:
                    raise TemplateProblem("marker_limit", at, name)
                pushed = sign == "#" and marker.kind == "section"
                stack.append(("section" if sign == "#" else "inverted", name, at, pushed))
                if pushed:
                    scopes.append(marker.children)
                levels.append([])
            else:
                if marker.kind not in ("text", "url") or (sign == "&" and marker.kind != "url"):
                    raise TemplateProblem("marker_kind", at, name)
                levels[-1].append(Node("value", name))
        line += match.group(0).count("\n")
        position = match.end()
    literal(source[position:], line)
    if stack:
        raise TemplateProblem("marker_unclosed", stack[-1][2], stack[-1][1])
    return tuple(levels[0])


def _value(scopes: Sequence[Mapping[str, Any]], name: str) -> Any:
    return next((scope[name] for scope in reversed(scopes) if name in scope), None)


def render(nodes: Sequence[Node], context: Mapping[str, Any], *, raw: Mapping[str, str] | None = None) -> str:
    """The page with ``context`` (texts, booleans, dictionaries and lists of dictionaries).

    ``raw`` holds the fragments of the core for ``{{@name}}``; a missing one prints nothing.
    """
    out: list[str] = []
    _render(nodes, [context], raw or {}, out)
    return "".join(out)


def _render(nodes: Sequence[Node], scopes: list[Mapping[str, Any]], raw: Mapping[str, str], out: list[str]) -> None:
    for node in nodes:
        if node.kind == "literal":
            out.append(node.text)
        elif node.kind == "raw":
            out.append(raw.get(node.text, ""))
        else:
            value = _value(scopes, node.text)
            if node.kind == "value":
                out.append("" if value is None or value is True or value is False else escape(str(value)))
            elif node.kind == "inverted":
                if not value:
                    _render(node.nodes, scopes, raw, out)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    _render(node.nodes, [*scopes, item], raw, out)
            elif isinstance(value, Mapping):
                if value:
                    _render(node.nodes, [*scopes, value], raw, out)
            elif value:
                _render(node.nodes, scopes, raw, out)
