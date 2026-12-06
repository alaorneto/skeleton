"""Time, SQL statements and profile of key pages (#1168), to compare a change before and after.

Runs the pages in this process with Django's test client, logged in as an existing person, against
the database of the settings in use (``DJANGO_SETTINGS_MODULE``, ``DATABASE_URL``)::

    python tools/page_cost.py --email admin@example.test --path /o/acme/ --path /profile/
    python tools/page_cost.py --email admin@example.test --path /o/acme/ --repeat 30 --profile 15
    python tools/page_cost.py --email admin@example.test --path /o/acme/ --sql

Each page is requested once to warm the process (caches by process, templates, imports) and then
``--repeat`` times. The report gives the median and the slowest time, the number of SQL statements
of the last request and, with ``--sql``, the statements grouped by their text without values.
``--profile N`` prints the N functions with the most cumulative time.

Only reads: a page that writes on GET is a bug of its own. The tests reuse :func:`measure`.
"""

from __future__ import annotations

import argparse
import cProfile
import io
import os
import pstats
import re
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_VALUES = re.compile(r"'(?:[^']|'')*'|\b\d+\b|\$\d+|%s")


@dataclass(frozen=True)
class PageCost:
    path: str
    status: int
    median_ms: float
    max_ms: float
    statements: int
    shapes: Counter[str] = field(default_factory=Counter)
    profile: str = ""


def shape(sql: str) -> str:
    """The statement without its values, so repeated queries group together."""
    return " ".join(_VALUES.sub("?", sql).split())[:160]


def measure(client: Any, path: str, *, repeat: int = 10, profile: int = 0, using: str = "default") -> PageCost:
    """Request ``path`` once to warm up, then ``repeat`` times; count the SQL of the last request."""
    from django.db import connections
    from django.test.utils import CaptureQueriesContext

    client.get(path)
    timings = []
    for _ in range(max(repeat, 1)):
        started = time.perf_counter()
        client.get(path)
        timings.append((time.perf_counter() - started) * 1000)
    with CaptureQueriesContext(connections[using]) as queries:
        response = client.get(path)
    # Copied now: the capture reads the connection's log lazily, and the next request empties it.
    captured = [query["sql"] for query in queries.captured_queries]
    if not captured:
        raise RuntimeError(f"No SQL captured for {path}: the measurement is not reliable.")
    report = ""
    if profile:
        profiler = cProfile.Profile()
        profiler.enable()
        client.get(path)
        profiler.disable()
        out = io.StringIO()
        pstats.Stats(profiler, stream=out).sort_stats("cumulative").print_stats(profile)
        report = out.getvalue()
    return PageCost(
        path=path,
        status=response.status_code,
        median_ms=statistics.median(timings),
        max_ms=max(timings),
        statements=len(captured),
        shapes=Counter(shape(sql) for sql in captured),
        profile=report,
    )


def render(cost: PageCost, *, sql: bool = False) -> str:
    lines = [
        f"{cost.path}  status {cost.status}  median {cost.median_ms:.1f} ms  "
        f"max {cost.max_ms:.1f} ms  SQL {cost.statements}"
    ]
    if sql:
        lines += [f"  {count:>3}x {text}" for text, count in cost.shapes.most_common()]
    if cost.profile:
        lines.append(cost.profile)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--email", required=True, help="the person to log in as (an existing, active account)")
    parser.add_argument("--path", action="append", required=True, help="a page to measure; repeat for several")
    parser.add_argument("--repeat", type=int, default=10, help="requests timed per page after the warm-up")
    parser.add_argument("--profile", type=int, default=0, help="print the N functions with most cumulative time")
    parser.add_argument("--sql", action="store_true", help="list the statements of the last request by shape")
    parser.add_argument("--host", default="", help="Host header; the first ALLOWED_HOSTS entry by default")
    options = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    import django

    django.setup()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.test import Client

    from skeleton.tenancy.context import system_context

    with system_context(reason="tools:page-cost"):
        user = get_user_model().objects.get(email=options.email)
    host = options.host or next((h.lstrip(".") for h in settings.ALLOWED_HOSTS if h != "*"), "localhost")
    client = Client(HTTP_HOST=host)
    client.force_login(user)
    for path in options.path:
        print(render(measure(client, path, repeat=options.repeat, profile=options.profile), sql=options.sql))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
