"""A per-process cache with a short TTL, the last good value on a database error and a closed fallback (#978).

``ProcessCache.get(loader)`` calls ``loader`` at most every ``ttl`` seconds in this process. When
the loader raises ``DatabaseError``, the last good value is kept for ``stale`` seconds after it
was read; after that (or without any good value) the answer is ``fallback``, the caller's closed
default (no custom host, the core appearance, no page). Nothing is shared between processes:
each write calls ``reset()`` after its commit, so the process that wrote sees the change at once
and the others within the TTL. ``pin()`` fixes the answer in tests.

The clock is ``time.monotonic`` looked up at each call (tests replace it), or the ``clock``
given to the constructor. Only the event name is logged, never the cached value.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

__all__ = ["ProcessCache"]


class ProcessCache[T]:
    def __init__(
        self,
        *,
        ttl: float,
        stale: float,
        fallback: T,
        logger: logging.Logger,
        event: str,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ttl = ttl
        self.stale = stale
        self.fallback = fallback
        self._logger = logger
        self._event = event
        self._clock = clock
        self.pinned: T | None = None
        self.reset()

    def reset(self) -> None:
        """Forget the cached and the last good value (after a write commits, and in tests); a pin stays."""
        self.value: T | None = None
        self.at = 0.0
        self.good: T | None = None
        self.good_at = 0.0

    def pin(self, value: T | None) -> None:
        """Tests only: always answer ``value`` (``None`` removes the pin)."""
        self.pinned = value

    def cached(self) -> T:
        """The pinned, cached or last good value, or ``fallback``; never calls the loader."""
        for value in (self.pinned, self.value, self.good):
            if value is not None:
                return value
        return self.fallback

    def get(self, loader: Callable[[], T], *, force: bool = False) -> T:
        """The value, from ``loader`` once the TTL expired (or at once with ``force=True``)."""
        if self.pinned is not None:
            return self.pinned
        now = (self._clock or time.monotonic)()
        if not force and self.value is not None and now - self.at < self.ttl:
            return self.value
        from django.db import DatabaseError

        try:
            value = loader()
        except DatabaseError:
            self._logger.warning(self._event)
            if self.good is not None and now - self.good_at < self.stale:
                return self.good
            return self.fallback
        self.value = self.good = value
        self.at = self.good_at = now
        return value
