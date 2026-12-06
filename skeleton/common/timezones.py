"""The IANA time zones of this Python, read once per process (#1167).

``zoneinfo.available_timezones()`` walks the tz database on disk at every call (about 24 ms on the
server); the forms of the profile, the organization and the instance and the validation of a
saved zone read it from here instead. The list only changes with a new deployment of the
interpreter's data, which restarts the processes.
"""

from __future__ import annotations

from functools import cache

__all__ = ["is_time_zone", "time_zone_choices", "time_zones"]


@cache
def time_zones() -> tuple[str, ...]:
    """Every available zone name, sorted; computed on the first call of the process."""
    from zoneinfo import available_timezones

    return tuple(sorted(available_timezones()))


@cache
def _zone_set() -> frozenset[str]:
    return frozenset(time_zones())


def is_time_zone(value: object) -> bool:
    """Whether ``value`` is one of :func:`time_zones`."""
    return isinstance(value, str) and value in _zone_set()


def time_zone_choices() -> list[tuple[str, str]]:
    """``(zone, zone)`` pairs for a ``ChoiceField``, a new list each call (the caller may prepend to it)."""
    return [(zone, zone) for zone in time_zones()]
