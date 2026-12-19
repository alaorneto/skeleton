"""Busca do núcleo e detecção de desvios nas apps (#1368)."""

import ast
from pathlib import Path

from skeleton.system.checks.text_search import lookup_lines, search_violations

ROOT = Path(__file__).resolve().parents[2]
TERMS = {"q", "query", "term", "prefix"}


def violations(source):
    tree = ast.parse(source)
    lines = set(lookup_lines(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and (node.arg or "").endswith("__contains"):
            if any(isinstance(n, ast.Name) and n.id in TERMS for n in ast.walk(node.value)):
                lines.add(node.lineno)
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
            if any(isinstance(n, ast.Name) and n.id in TERMS for n in ast.walk(node.left)):
                lines.add(node.lineno)
    return sorted(lines)


def test_core_uses_text_search():
    paths = (ROOT / "skeleton").rglob("*.py")
    found = [
        f"{path.relative_to(ROOT)}:{line}"
        for path in paths
        if not {"migrations", "contrib"}.intersection(path.relative_to(ROOT).parts)
        for line in violations(path.read_text(encoding="utf-8"))
    ]
    assert not found, found


def test_search_engine_fixtures():
    assert violations("rows.filter(name__icontains=q)") == [1]
    assert violations("rows.filter(name__contains=term)") == [1]
    assert violations("if query.casefold() in text: pass") == [1]
    assert violations("rows.filter(name=term, kind__exact=q)") == []
    handlers = "def find(term):\n    return rows.filter(name__istartswith=term)\n"
    assert search_violations(handlers) == []
    assert search_violations(handlers + "SearchProvider(search=find)") == [2]
    assert search_violations(handlers + "live_search_response(request,find)") == [2]
