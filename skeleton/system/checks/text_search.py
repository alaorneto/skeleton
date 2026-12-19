"""Verifica os pontos de busca das apps sem carregar módulos (#1366)."""

import ast
from pathlib import Path

from django.core.checks import Tags, Warning, register


def _name(node):
    return getattr(node, "id", getattr(node, "attr", ""))


def lookup_lines(node):
    for item in ast.walk(node):
        if isinstance(item, ast.keyword):
            keys = [item.arg]
        elif isinstance(item, ast.Dict):
            keys = [key.value for key in item.keys if isinstance(key, ast.Constant)]
            keys.extend(
                part.value
                for key in item.keys
                if isinstance(key, ast.JoinedStr)
                for part in key.values
                if isinstance(part, ast.Constant)
            )
        else:
            continue
        if any(isinstance(key, str) and key.endswith(("__icontains", "__istartswith")) for key in keys):
            yield item.lineno


def search_violations(source):
    tree = ast.parse(source)
    functions = {
        node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    lines = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = _name(call.func)
        if name not in {"SearchProvider", "register_search_provider", "live_search_response"}:
            continue
        targets = [arg.value for arg in call.keywords if arg.arg == "search"]
        if name == "live_search_response":
            targets.extend(call.args[1:2])
        for target in targets:
            lines.update(lookup_lines(functions.get(_name(target), target)))
    return sorted(lines)


@register(Tags.models)
def app_search_checks(app_configs=None, **kwargs):
    from django.apps import apps

    from ..app_registry import all_apps

    warnings = []
    for manifest in all_apps():
        try:
            root = Path(apps.get_app_config(manifest.app_label).path)
        except LookupError:
            continue
        for path in sorted(root.rglob("*.py")):
            relative = path.relative_to(root)
            if {"tests", "migrations", ".venv"}.intersection(relative.parts):
                continue
            try:
                source = path.read_text(encoding="utf-8")
                if "__icontains" not in source and "__istartswith" not in source:
                    continue
                lines = search_violations(source)
            except (OSError, UnicodeError, SyntaxError):
                continue
            for line in lines:
                warnings.append(
                    Warning(
                        "Use search_queryset sobre os registros autorizados da app.",
                        obj=f"{manifest.app_label}:{relative}:{line}",
                        id="skeleton.W077",
                    )
                )
    return warnings
