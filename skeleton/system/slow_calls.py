"""Slow calls in views (#1170): the agent and outbound HTTP never in the request that draws a page.

A page answers within the budget (``SKELETON_REQUEST_BUDGET_MS``, 300 ms) because what may take
longer runs elsewhere: in a deferred region (a fragment route, ``render_fragment``), a status
route (``operation_status_response``), a ``POST`` action, a job or a command. This module finds,
with ``ast`` only (no code is imported), whether a view reaches a slow call on the way to a page.

Slow calls: ``agent_client()`` (any spelling: ``agent_client()``, ``updates.agent_client()``)
and ``request`` of ``skeleton.common.outbound_http`` (``outbound_http.request(...)`` or the name
imported from the module, under any alias). They are followed through the module's own functions
and through names imported from modules :class:`SlowCalls` can read (``from x import f``).

A view may make them when it answers only ``POST`` (``require_POST``, ``require_http_methods``
without ``GET``/``HEAD``) or a fragment or a status (it reaches ``render_fragment`` or
``operation_status_response``). Inside a view, what runs only on ``POST`` does not count: the
body of ``if request.method == "POST":`` and what follows ``if request.method != "POST": return``.
Dynamic calls (``getattr``, ``self.method()``, a module attribute) are not followed.

The core's own pages are held to it by ``tests/unit/test_page_slow_calls.py``; apps by
``skeleton.W062`` (``skeleton/system/checks/slow_calls.py``).
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["SlowCall", "SlowCalls", "allowed_by_decorators", "module_file"]

OUTBOUND_MODULE = "skeleton.common.outbound_http"
AGENT = "agent_client"
# A view that reaches one of these answers a fragment or an operation's status, not a page.
FRAGMENT_CALLS = frozenset({"render_fragment", "operation_status_response"})
POST_ONLY = frozenset({"require_POST"})
SAFE_METHODS = frozenset({"GET", "HEAD"})


@dataclass(frozen=True)
class SlowCall:
    function: str
    line: int
    what: str  # "agent" or "outbound_http", then " via <helper>" when reached through one


@dataclass
class _Module:
    name: str
    tree: ast.Module
    defs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]
    imported: dict[str, tuple[str, str]]  # local name -> (module, name)
    outbound_functions: frozenset[str]
    outbound_modules: frozenset[str]
    memo: dict[tuple[str, bool], SlowCall | None] = field(default_factory=dict)


def module_file(root: Path, module: str) -> Path | None:
    """The source file of ``module`` under ``root`` (the directory that holds its top package)."""
    base = root.joinpath(*module.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


def _called_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _definitions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Top-level functions by name and methods by ``Class.method`` (a view's ``__qualname__``)."""
    defs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            defs[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for inner in node.body:
                if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                    defs[f"{node.name}.{inner.name}"] = inner
    return defs


def _absolute(module: str, node: ast.ImportFrom, is_package: bool) -> str | None:
    if not node.level:
        return node.module
    parts = module.split(".")
    keep = len(parts) - node.level + (1 if is_package else 0)
    if keep <= 0:
        return None
    base = ".".join(parts[:keep])
    return f"{base}.{node.module}" if node.module else base


def _parse(name: str, source: str, *, is_package: bool = False) -> _Module:
    tree = ast.parse(source)
    imported: dict[str, tuple[str, str]] = {}
    functions: set[str] = set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            origin = _absolute(name, node, is_package)
            for alias in node.names:
                local = alias.asname or alias.name
                if origin == OUTBOUND_MODULE and alias.name == "request":
                    functions.add(local)
                elif origin == "skeleton.common" and alias.name == "outbound_http":
                    modules.add(local)
                elif origin:
                    imported[local] = (origin, alias.name)
        elif isinstance(node, ast.Import):
            modules.update(alias.asname for alias in node.names if alias.name == OUTBOUND_MODULE and alias.asname)
    return _Module(name, tree, _definitions(tree), imported, frozenset(functions), frozenset(modules))


def _method_test(test: ast.expr) -> str | None:
    """``"post"`` for ``request.method == "POST"``, ``"not_post"`` for ``!=``; ``None`` otherwise."""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1):
        return None
    left, right = test.left, test.comparators[0]
    if not (isinstance(left, ast.Attribute) and left.attr == "method"):
        return None
    if not (isinstance(right, ast.Constant) and right.value == "POST"):
        return None
    if isinstance(test.ops[0], ast.Eq):
        return "post"
    if isinstance(test.ops[0], ast.NotEq):
        return "not_post"
    return None


def _post_only(function: ast.AST) -> set[int]:
    """Ids of the nodes of ``function`` that run only on ``POST``."""
    excluded: set[int] = set()

    def exclude(statements):
        excluded.update(id(node) for statement in statements for node in ast.walk(statement))

    for node in ast.walk(function):
        for name in ("body", "orelse", "finalbody"):
            statements = getattr(node, name, None)
            if not isinstance(statements, list):
                continue
            for index, statement in enumerate(statements):
                if not isinstance(statement, ast.If):
                    continue
                kind = _method_test(statement.test)
                if kind == "post":
                    exclude(statement.body)
                elif kind == "not_post" and statement.body and isinstance(statement.body[-1], ast.Return | ast.Raise):
                    exclude(statement.orelse)
                    exclude(statements[index + 1 :])
    return excluded


def _methods(decorator: ast.expr) -> frozenset[str] | None:
    """The methods a ``require_http_methods([...])`` decorator admits, or ``None`` for another decorator."""
    if not isinstance(decorator, ast.Call) or _called_name(decorator) != "require_http_methods" or not decorator.args:
        return None
    values = decorator.args[0]
    if not isinstance(values, ast.List | ast.Tuple | ast.Set):
        return None
    return frozenset(
        element.value.upper()
        for element in values.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    )


def allowed_by_decorators(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Whether the view answers only ``POST`` by its decorators."""
    for decorator in function.decorator_list:
        name = decorator.id if isinstance(decorator, ast.Name) else getattr(decorator, "attr", None)
        if name in POST_ONLY:
            return True
        methods = _methods(decorator)
        if methods is not None and not methods & SAFE_METHODS:
            return True
    return False


class SlowCalls:
    """Slow calls of the modules ``source_of`` can read (``None`` for any other module).

    ``source_of(module)`` returns ``(source text, is_package)``; each module is parsed once.
    """

    def __init__(self, source_of: Callable[[str], tuple[str, bool] | None]):
        self._source_of = source_of
        self._modules: dict[str, _Module | None] = {}

    def module(self, name: str) -> _Module | None:
        if name not in self._modules:
            found = self._source_of(name)
            self._modules[name] = None
            if found is not None:
                source, is_package = found
                self._modules[name] = _parse(name, source, is_package=is_package)
        return self._modules[name]

    def definition(self, module: str, function: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        parsed = self.module(module)
        return parsed.defs.get(function) if parsed else None

    def _calls(self, node: ast.AST, *, get_only: bool) -> Iterator[ast.Call]:
        excluded = _post_only(node) if get_only else set()
        calls = [inner for inner in ast.walk(node) if isinstance(inner, ast.Call) and id(inner) not in excluded]
        yield from sorted(calls, key=lambda call: (call.lineno, call.col_offset))

    def slow_call(self, module: str, function: str, *, get_only: bool = False) -> SlowCall | None:
        """The first slow call ``function`` reaches; with ``get_only``, leaving out what runs only on POST."""
        parsed = self.module(module)
        node = parsed.defs.get(function) if parsed else None
        if parsed is None or node is None:
            return None
        key = (function, get_only)
        if key in parsed.memo:
            return parsed.memo[key]
        parsed.memo[key] = None  # A cycle reaches nothing new.
        found = None
        for call in self._calls(node, get_only=get_only):
            found = self._slow(parsed, function, call, get_only=get_only)
            if found is not None:
                break
        parsed.memo[key] = found
        return found

    def _slow(self, parsed: _Module, function: str, call: ast.Call, *, get_only: bool) -> SlowCall | None:
        func = call.func
        if _called_name(call) == AGENT:
            return SlowCall(function, call.lineno, "agent")
        if isinstance(func, ast.Name) and func.id in parsed.outbound_functions:
            return SlowCall(function, call.lineno, "outbound_http")
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "request"
            and isinstance(func.value, ast.Name)
            and func.value.id in parsed.outbound_modules
        ):
            return SlowCall(function, call.lineno, "outbound_http")
        if not isinstance(func, ast.Name):
            return None
        if func.id in parsed.defs and func.id != function:
            inner = self.slow_call(parsed.name, func.id, get_only=get_only)
            via = func.id
        elif func.id in parsed.imported:
            origin, name = parsed.imported[func.id]
            inner = self.slow_call(origin, name)
            via = f"{origin}.{name}"
        else:
            return None
        if inner is None:
            return None
        return SlowCall(function, call.lineno, f"{inner.what.split(' via ')[0]} via {via}")

    def renders_fragment(self, module: str, function: str, _seen: frozenset[str] = frozenset()) -> bool:
        """Whether ``function`` reaches ``render_fragment`` or ``operation_status_response``.

        A helper of the same module or imported by name from another one (#1243) is followed.
        """
        node = self.definition(module, function)
        key = f"{module}.{function}"
        if node is None or key in _seen:
            return False
        parsed = self.module(module)
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            called = _called_name(call)
            if called in FRAGMENT_CALLS:
                return True
            if not isinstance(call.func, ast.Name):
                continue
            if called in parsed.defs and self.renders_fragment(module, called, _seen | {key}):
                return True
            if called in parsed.imported:
                origin, name = parsed.imported[called]
                if self.renders_fragment(origin, name, _seen | {key}):
                    return True
        return False

    def page_problem(self, module: str, function: str) -> SlowCall | None:
        """The slow call a view makes while drawing a page, or ``None`` when it makes none or may."""
        node = self.definition(module, function)
        if node is None or allowed_by_decorators(node) or self.renders_fragment(module, function):
            return None
        return self.slow_call(module, function, get_only=True)
