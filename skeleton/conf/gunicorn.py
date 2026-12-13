"""Gunicorn settings of the web service (#1169), read from the environment before Django starts.

Every image runs ``gunicorn -c python:skeleton.conf.gunicorn ...``. The Compose launcher runs the
active release, which may be older than this module, so its command passes the same two values as
``--workers`` and ``--threads`` flags instead. The workers and threads come from the environment,
the same in every mode (single node, cluster, sandbox), because Gunicorn starts before the instance
configuration is read:

- ``SKELETON_WEB_WORKERS`` (default ``3``): processes;
- ``SKELETON_WEB_THREADS`` (default ``4``): threads per process. Above ``1`` the worker is
  ``gthread``: a request that waits (database, cache, a slow page) no longer holds the whole
  process, and static files do not queue behind it.

The core is thread safe: the request, tenant and timing state lives in ``ContextVar`` (one per
thread), Django opens one database connection per thread, and the per-process caches only ever
swap a whole value. Each thread is one database connection: size ``max_connections`` for
``nodes x (workers x threads + 3) + 1``: two for the job worker, one for the scheduler and one
for the agent (``skeleton.W061`` warns on deploy).

A command-line flag still wins over this file. An invalid value stops Gunicorn with a message
naming the variable, before any worker starts.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

__all__ = ["DEFAULT_THREADS", "DEFAULT_WORKERS", "MAX_THREADS", "MAX_WORKERS", "web_concurrency"]

DEFAULT_WORKERS = 3
DEFAULT_THREADS = 4
MAX_WORKERS = 64
MAX_THREADS = 64


def _count(environ: Mapping[str, str], name: str, default: int, maximum: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not 1 <= int(raw) <= maximum:
        raise ValueError(f"{name} must be a whole number from 1 to {maximum}, got {raw!r}.")
    return int(raw)


def web_concurrency(environ: Mapping[str, str] | None = None) -> tuple[int, int]:
    """``(workers, threads)`` of the web service from ``environ`` (``os.environ`` by default)."""
    environ = os.environ if environ is None else environ
    return (
        _count(environ, "SKELETON_WEB_WORKERS", DEFAULT_WORKERS, MAX_WORKERS),
        _count(environ, "SKELETON_WEB_THREADS", DEFAULT_THREADS, MAX_THREADS),
    )


# Read by Gunicorn when this module is its configuration (``-c python:skeleton.conf.gunicorn``).
workers, threads = web_concurrency()
worker_class = "gthread" if threads > 1 else "sync"
timeout = 120
