"""The time budget of a page (#1170): ``SKELETON_REQUEST_BUDGET_MS``, 300 ms by default.

A page answers within the budget; what may take longer loads in a deferred region, an operation
with a status route, a ``POST`` action or a job (``docs/ui-design.md``). A page that goes over it
leaves one ``http.slow_request`` log line (``skeleton.common.http_logging``) and one count in
``skeleton_http_slow_requests_total`` by route (``skeleton.observability.metrics``), so it shows up
in production instead of being felt.

A *page* is what a person waits for: a ``GET`` or ``HEAD`` answered with HTML that is not a
region asked by ``site.js`` (``X-Skeleton-Fragment: 1``). Fragments, operation statuses, the API,
files, redirects and ``POST`` actions are not pages: they have no budget of their own here.

An invalid value is refused by ``skeleton.E062`` and the default budget applies meanwhile.
"""

from __future__ import annotations

from typing import Any

SETTING = "SKELETON_REQUEST_BUDGET_MS"
DEFAULT_MS = 300
MINIMUM_MS = 50
MAXIMUM_MS = 60_000
# The same header as skeleton.web.fragments.FRAGMENT_HEADER; common does not import the web.
FRAGMENT_HEADER = "X-Skeleton-Fragment"
PAGE_METHODS = frozenset({"GET", "HEAD"})


def parse_budget(value: Any) -> int | None:
    """The budget in milliseconds, or ``None`` when ``value`` is not a whole number in range."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    return number if MINIMUM_MS <= number <= MAXIMUM_MS else None


def configured_budget() -> int | None:
    """The configured budget, or ``None`` when the setting is invalid (``skeleton.E062``)."""
    from django.conf import settings

    return parse_budget(getattr(settings, SETTING, DEFAULT_MS))


def budget_ms() -> int:
    """The budget in force: the configured one, or the default while the setting is invalid."""
    return configured_budget() or DEFAULT_MS


def is_page(request: Any, response: Any) -> bool:
    """Whether the response is a page a person waits for (see the module docstring)."""
    if getattr(request, "method", None) not in PAGE_METHODS or getattr(response, "streaming", False):
        return False
    if response.get(FRAGMENT_HEADER) == "1":
        return False
    return str(response.get("Content-Type", "")).startswith("text/html")


def over_budget(request: Any, response: Any, duration_ms: float) -> bool:
    """Whether a page took longer than the budget."""
    return duration_ms > budget_ms() and is_page(request, response)
