"""The per-process cache shared by the appearance, the home page and the custom hosts (#978)."""

import logging

import pytest
from django.db import DatabaseError, OperationalError

from skeleton.common.process_cache import ProcessCache

LOGGER = logging.getLogger("tests.process_cache")


@pytest.fixture
def clock():
    return [1000.0]


def cache(clock, **kwargs):
    options = {"ttl": 5.0, "stale": 300.0, "fallback": "closed", "logger": LOGGER, "event": "test.unavailable"}
    return ProcessCache(clock=lambda: clock[0], **{**options, **kwargs})


def loader(*values):
    calls = []
    queue = list(values)

    def load():
        calls.append(1)
        value = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(value, Exception):
            raise value
        return value

    return load, calls


def test_the_loader_runs_once_per_ttl(clock):
    subject = cache(clock)
    load, calls = loader("one", "two")
    assert subject.get(load) == "one"
    clock[0] += 4.9
    assert subject.get(load) == "one" and len(calls) == 1
    clock[0] += 0.2
    assert subject.get(load) == "two" and len(calls) == 2


def test_force_and_reset_read_again_at_once(clock):
    subject = cache(clock)
    load, calls = loader("one", "two", "three")
    subject.get(load)
    assert subject.get(load, force=True) == "two"
    subject.reset()
    assert subject.cached() == "closed"
    assert subject.get(load) == "three" and len(calls) == 3


def test_a_database_error_keeps_the_last_good_value_then_fails_closed(clock, caplog):
    subject = cache(clock)
    load, _ = loader("good", OperationalError("down"))
    assert subject.get(load) == "good"
    clock[0] += 6
    with caplog.at_level(logging.WARNING, logger=LOGGER.name):
        assert subject.get(load) == "good"
    assert [record.getMessage() for record in caplog.records] == ["test.unavailable"]  # Never the value.
    clock[0] += 300
    assert subject.get(load) == "closed"


def test_without_a_good_value_a_database_error_is_the_fallback(clock):
    load, _ = loader(DatabaseError("down"))
    assert cache(clock).get(load) == "closed"


def test_other_errors_are_not_swallowed(clock):
    load, _ = loader(ValueError("bug"))
    with pytest.raises(ValueError):
        cache(clock).get(load)


def test_the_pin_wins_and_never_loads(clock):
    subject = cache(clock)
    load, calls = loader("database")
    subject.pin("pinned")
    assert subject.get(load) == "pinned" and subject.cached() == "pinned"
    subject.reset()
    assert subject.get(load) == "pinned" and not calls  # A reset keeps the pin.
    subject.pin(None)
    assert subject.get(load) == "database"


def test_cached_never_loads(clock):
    subject = cache(clock)
    assert subject.cached() == "closed"
    load, _ = loader("good", OperationalError("down"))
    subject.get(load)
    subject.value = None  # Only the last good value is left.
    assert subject.cached() == "good"
