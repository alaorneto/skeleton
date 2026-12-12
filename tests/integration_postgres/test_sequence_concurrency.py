"""Concurrent allocations of one sequence get distinct, consecutive numbers without deadlock (#155)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
from django.db import connection, connections

from skeleton.sequences import registry
from skeleton.sequences.registry import SequenceSpec, register_sequence
from tools.integration_database import disposable_database_pair
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = pytest.mark.needs_example_app

KEY = "example_notes.ticket"
AT = datetime(2026, 5, 1, tzinfo=UTC)


def test_a_counter_committed_between_the_read_and_the_save_is_used(skeleton_db, monkeypatch):
    """#1263: the other transaction committed first, so the save's validation sees its counter."""
    from django.db.models import QuerySet

    from skeleton.sequences.models import SequenceCounter
    from skeleton.sequences.services import next_number

    monkeypatch.setattr(registry, "_sequences", dict(registry._sequences))
    register_sequence(SequenceSpec("example_notes.late", template="L-{number:04d}"))
    fixture = build_security_fixture()
    with actor_tenant(fixture.admin, fixture.a):
        assert next_number("example_notes.late", at=AT).number == 1
    original = QuerySet.first
    missed = []

    def first(queryset):
        # The first read of the counter runs "before the other commit": it sees nothing.
        if queryset.model is SequenceCounter and not missed:
            missed.append(True)
            return None
        return original(queryset)

    monkeypatch.setattr(QuerySet, "first", first)
    with actor_tenant(fixture.alice, fixture.a):
        assert next_number("example_notes.late", at=AT).number == 2
    assert missed == [True]


def test_only_the_counters_uniqueness_is_taken_as_a_late_counter():
    from django.core.exceptions import NON_FIELD_ERRORS, ValidationError

    from skeleton.sequences.services import _is_counter_unique_violation

    def unique(fields, code="unique_together"):
        return ValidationError(
            {NON_FIELD_ERRORS: [ValidationError("taken", code=code, params={"unique_check": fields})]}
        )

    assert _is_counter_unique_violation(unique(("organization", "key", "period")))
    assert _is_counter_unique_violation(unique((), code="unique"))
    assert not _is_counter_unique_violation(unique(("organization", "key")))
    assert not _is_counter_unique_violation(ValidationError({"key": ["invalid"]}))
    assert not _is_counter_unique_violation(ValidationError("plain"))
    assert not _is_counter_unique_violation(unique(("organization", "key", "period"), code="invalid"))


@pytest.mark.parametrize("existing", [False, True], ids=["first-creation", "existing-counter"])
def test_concurrent_allocations_are_consecutive(skeleton_db, monkeypatch, existing):
    from skeleton.sequences.models import SequenceCounter
    from skeleton.sequences.services import next_number

    disposable_database_pair()
    assert connection.vendor == "postgresql"
    monkeypatch.setattr(registry, "_sequences", dict(registry._sequences))
    register_sequence(SequenceSpec(KEY, template="AT-{year}-{number:04d}"))
    fixture = build_security_fixture()
    if existing:
        with actor_tenant(fixture.admin, fixture.a):
            next_number(KEY, at=AT)
    workers = 6
    barrier = Barrier(workers)

    def allocate(user):
        connections.close_all()
        try:
            with actor_tenant(user, fixture.a):
                barrier.wait(10)
                return next_number(KEY, at=AT).number
        finally:
            connections.close_all()

    users = [fixture.admin, fixture.alice, fixture.bob] * 2
    with ThreadPoolExecutor(max_workers=workers) as pool:
        numbers = sorted(pool.map(allocate, users, timeout=60))
    start = 2 if existing else 1
    assert numbers == list(range(start, start + workers))
    with actor_tenant(fixture.admin, fixture.a):
        assert SequenceCounter.objects.get(key=KEY, period="2026").last_value == start + workers - 1
    # RLS: the counter of A is invisible from B.
    with actor_tenant(fixture.bob, fixture.b):
        assert not SequenceCounter.objects.exists()


def test_ten_concurrent_first_allocations_and_no_deadlock_with_organization_lock(skeleton_db, monkeypatch):
    from skeleton.access import services as access_services
    from skeleton.sequences.services import next_number

    disposable_database_pair()
    monkeypatch.setattr(registry, "_sequences", dict(registry._sequences))
    register_sequence(SequenceSpec("example_notes.ten", template="T-{number:04d}"))
    register_sequence(SequenceSpec("example_notes.seq_x", template="X-{number:04d}"))
    register_sequence(SequenceSpec("example_notes.seq_y", template="Y-{number:04d}"))
    fixture = build_security_fixture()

    # Ten threads creating the first counter of a new period receive 1..10 without gaps.
    barrier_ten = Barrier(10)

    def alloc_ten(_idx: int) -> int:
        connections.close_all()
        try:
            with actor_tenant(fixture.admin, fixture.a):
                barrier_ten.wait(10)
                return next_number("example_notes.ten", at=AT).number
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=10) as pool:
        numbers = sorted(pool.map(alloc_ten, range(10), timeout=60))
    assert numbers == list(range(1, 11))

    # T1 holds organization_lock then creates seq_x; T2 creates seq_y then creates seq_x: no deadlock.
    barrier_pair = Barrier(2)

    def tx_org_lock_first() -> int:
        connections.close_all()
        try:
            with actor_tenant(fixture.admin, fixture.a):
                with access_services.organization_lock(fixture.admin):
                    barrier_pair.wait(10)
                    return next_number("example_notes.seq_x", at=AT).number
        finally:
            connections.close_all()

    def tx_counter_first() -> tuple[int, int]:
        connections.close_all()
        try:
            with actor_tenant(fixture.alice, fixture.a):
                first_y = next_number("example_notes.seq_y", at=AT).number
                barrier_pair.wait(10)
                first_x = next_number("example_notes.seq_x", at=AT).number
                return first_y, first_x
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(tx_org_lock_first)
        f2 = pool.submit(tx_counter_first)
        n1 = f1.result(timeout=30)
        y_num, n2 = f2.result(timeout=30)
    assert y_num == 1
    assert sorted([n1, n2]) == [1, 2]

    # next_number never calls organization_lock.
    monkeypatch.setattr(access_services, "organization_lock", lambda *a, **kw: (_ for _ in ()).throw(AssertionError()))
    register_sequence(SequenceSpec("example_notes.nolock", template="N-{number:04d}"))
    with actor_tenant(fixture.admin, fixture.a):
        assert next_number("example_notes.nolock", at=AT).number == 1
