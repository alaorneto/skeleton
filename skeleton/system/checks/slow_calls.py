"""skeleton.W062 (#1170): a view of an app that asks the agent or an outside service while drawing a page.

Every route of the URL configuration is resolved; the views of apps outside the ``skeleton``
package are read with ``ast`` (``skeleton.system.slow_calls``), following their own modules and
the core's. A view may reach ``agent_client()`` or ``outbound_http.request`` only when it answers
``POST`` only, a fragment (``render_fragment``) or an operation's status
(``operation_status_response``). The core's own views are held to the same rule by a test
(``tests/unit/test_page_slow_calls.py``), with an exception list that may only shrink.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Iterator
from pathlib import Path

from django.core.checks import Tags, Warning, register

from skeleton.system.slow_calls import SlowCall, SlowCalls

CORE = "skeleton"


def _patterns(patterns, prefix="") -> Iterator[tuple[str, object]]:
    from django.urls import URLResolver

    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _patterns(pattern.url_patterns, prefix + str(pattern.pattern))
        else:
            yield prefix + str(pattern.pattern), pattern.callback


def view_target(callback) -> tuple[str, str] | None:
    """``(module, qualified name)`` of the view's own function, or of a class-based view's ``get``."""
    view_class = getattr(callback, "view_class", None)
    if view_class is not None:
        get = getattr(view_class, "get", None)
        return (view_class.__module__, f"{view_class.__qualname__}.get") if get is not None else None
    while hasattr(callback, "__wrapped__"):
        callback = callback.__wrapped__
    module, name = getattr(callback, "__module__", None), getattr(callback, "__qualname__", None)
    if not module or not name or "<" in name:
        return None
    return module, name


def source_reader(prefixes: tuple[str, ...]) -> Callable[[str], tuple[str, bool] | None]:
    """Reads the source of modules under ``prefixes`` (dotted packages), found as Python finds them."""

    def read(module: str) -> tuple[str, bool] | None:
        if not any(module == prefix or module.startswith(prefix + ".") for prefix in prefixes):
            return None
        try:
            spec = importlib.util.find_spec(module)
        except (ImportError, ValueError):
            return None
        if spec is None or not spec.origin or not spec.origin.endswith(".py"):
            return None
        return Path(spec.origin).read_text(encoding="utf-8"), spec.submodule_search_locations is not None

    return read


def page_problems(include: Callable[[str], bool], analysis: SlowCalls) -> dict[str, tuple[str, SlowCall]]:
    """``{"module:function": (route, slow call)}`` for the views whose module ``include`` accepts."""
    from django.urls import get_resolver

    found: dict[str, tuple[str, SlowCall]] = {}
    for route, callback in _patterns(get_resolver().url_patterns):
        target = view_target(callback)
        if target is None or not include(target[0]):
            continue
        key = f"{target[0]}:{target[1]}"
        if key in found:
            continue
        problem = analysis.page_problem(*target)
        if problem is not None:
            found[key] = (f"/{route}", problem)
    return found


@register(Tags.urls)
def app_page_slow_call_checks(app_configs=None, **kwargs):
    from django.apps import apps

    from ..app_registry import all_apps

    packages = set()
    for manifest in all_apps():
        try:
            name = apps.get_app_config(manifest.app_label).name
        except LookupError:
            continue
        if name != CORE and not name.startswith(CORE + "."):
            packages.add(name)
    if not packages:
        return []
    outside = tuple(sorted(packages))
    analysis = SlowCalls(source_reader((CORE, *outside)))
    problems = page_problems(
        lambda module: any(module == package or module.startswith(package + ".") for package in outside), analysis
    )
    return [
        Warning(
            f"The view {name} (route {route}) asks {problem.what} while drawing a page (line {problem.line}).",
            hint="Load it in a deferred region (render_fragment), a POST action or a job: a page answers within "
            "SKELETON_REQUEST_BUDGET_MS (docs/ui-design.md).",
            obj=name,
            id="skeleton.W062",
        )
        for name, (route, problem) in sorted(problems.items())
    ]
