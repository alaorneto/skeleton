"""An idle worker wakes when a job is enqueued (#1223): a notice without data, and the periodic look as the net.

Runs on PostgreSQL with the runtime role. Nothing here sleeps a fixed time to wait for a job:
the handler sets an event and the test waits for it with a time limit.
"""

import threading
import time
from contextlib import contextmanager
from datetime import timedelta

import pytest
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from skeleton.accounts.services import bootstrap_identity
from skeleton.jobs import wakeup
from skeleton.jobs.models import Job
from skeleton.jobs.registry import JobType, register_job_type
from skeleton.jobs.services import enqueue
from skeleton.jobs.wakeup import CHANNEL, Listener, notify
from skeleton.jobs.worker import Worker
from skeleton.tenancy.context import system_context
from skeleton.testing.registries import isolated_job_types

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Jobs-wakeup-Password!58"
LIMIT_S = 10.0
started = threading.Event()
moments = []


def handler():
    moments.append(time.monotonic())
    started.set()


@pytest.fixture(autouse=True)
def job_types():
    started.clear()
    moments.clear()
    with isolated_job_types():
        register_job_type(JobType("test.wake", handler, {}))
        yield


@pytest.fixture
def organization():
    return bootstrap_identity(email="wake@example.test", organization="wake", name="Wake", password=PASSWORD)[1]


def queue(organization, **kwargs):
    with system_context(reason="test:wakeup-enqueue", organization_id=organization.pk):
        return enqueue("test.wake", organization_id=organization.pk, **kwargs)


@contextmanager
def running(worker, **options):
    """``worker.run()`` in a thread until the block ends; the thread closes its own connections."""
    failures = []

    def loop():
        try:
            worker.run(**options)
        except BaseException as error:  # noqa: BLE001 - reported by the test below
            failures.append(error)
        finally:
            connections.close_all()

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        worker.stop()
        thread.join(LIMIT_S)
        assert not thread.is_alive() and failures == []


def until(condition, limit=LIMIT_S):
    deadline = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < deadline, "The condition did not come true in time."
        time.sleep(0.005)


def test_a_job_enqueued_for_an_idle_worker_starts_at_once(organization):
    """With the periodic look alone the job would wait for the rest of ``idle_sleep`` (60 s here)."""
    worker = Worker(worker_id="wake")
    with running(worker, idle_sleep=60.0):
        until(lambda: worker._listener is not None and worker._listener.listening)
        sent = time.monotonic()
        queue(organization)
        assert started.wait(LIMIT_S)
    assert moments[0] - sent < 0.2


def test_a_worker_back_to_waiting_stops_when_the_block_ends(organization):
    """``stop()`` alone interrupts an idle worker already back in ``Listener.wait(60)`` (#1290, #1293)."""
    worker = Worker(worker_id="stop")
    with running(worker, idle_sleep=60.0):
        until(lambda: worker._listener is not None and worker._listener.listening)
        waits, wait = [], worker._listener.wait

        def watched(seconds):
            waits.append(started.is_set())  # True once the job ran: the worker is idle again.
            return wait(seconds)

        worker._listener.wait = watched
        queue(organization)
        assert started.wait(LIMIT_S)
        until(lambda: True in waits)


def test_the_notice_carries_no_data_and_arrives_only_at_commit(organization):
    listener = Listener()
    assert listener.open()
    try:
        raw = listener._connection
        with pytest.raises(RuntimeError):
            with transaction.atomic():
                queue(organization)
                raise RuntimeError("the business write failed")
        assert list(raw.notifies(timeout=0.2)) == []  # A rolled back enqueue wakes nobody.
        with CaptureQueriesContext(connection) as queries:
            queue(organization)
        [notice] = list(raw.notifies(timeout=LIMIT_S, stop_after=1))
        assert (notice.channel, notice.payload) == (CHANNEL, "")
        sent = [query["sql"] for query in queries.captured_queries if "pg_notify" in query["sql"]]
        assert sent == [f"SELECT pg_notify('{CHANNEL}', '')"]
    finally:
        listener.close()


def test_a_job_due_later_sends_no_notice_and_starts_when_it_is_due(organization):
    listener = Listener()
    assert listener.open()
    try:
        due = timezone.now() + timedelta(seconds=0.4)
        queue(organization, run_after=due)
        assert not listener.wait(0.05)
    finally:
        listener.close()
    with running(Worker(worker_id="later"), idle_sleep=0.05):
        assert started.wait(LIMIT_S)
    assert timezone.now() >= due


def test_a_repeated_idempotency_key_sends_one_notice(organization):
    listener = Listener()
    assert listener.open()
    try:
        first = queue(organization, idempotency_key="same")
        again = queue(organization, idempotency_key="same")
        assert first.created and not again.created and first.id == again.id
        assert len(list(listener._connection.notifies(timeout=0.3))) == 1
    finally:
        listener.close()


def test_behind_a_transaction_pooler_the_worker_only_looks_periodically(organization, monkeypatch):
    monkeypatch.setitem(connection.settings_dict, "DISABLE_SERVER_SIDE_CURSORS", True)
    assert not wakeup.listening_supported()
    listener = Listener()
    assert not listener.enabled and not listener.open() and not listener.listening
    worker = Worker(worker_id="pooler")
    opened = []
    original = connection.get_new_connection
    monkeypatch.setattr(connection, "get_new_connection", lambda params: opened.append(1) or original(params))
    with running(worker, idle_sleep=0.05):
        queue(organization)
        assert started.wait(LIMIT_S)
        assert worker._listener is not None and not worker._listener.listening
    assert opened == []  # No connection of its own was opened to listen.
    assert Job.all_objects.get().state == Job.State.SUCCEEDED


def test_losing_the_listening_connection_never_stops_the_worker(organization, monkeypatch, caplog):
    monkeypatch.setattr(wakeup, "RECONNECT_EVERY_S", 0.0)
    worker = Worker(worker_id="lost")
    with running(worker, idle_sleep=0.05):
        until(lambda: worker._listener is not None and worker._listener.listening)
        broken = worker._listener._connection
        broken.close()  # The server went away, or the network did.
        until(lambda: worker._listener.listening and worker._listener._connection is not broken)
        queue(organization)
        assert started.wait(LIMIT_S)
    assert Job.all_objects.get().state == Job.State.SUCCEEDED
    warnings = [record for record in caplog.records if record.getMessage() == "job.wakeup_unavailable"]
    assert warnings and all(record.error_class for record in warnings)
    assert all(
        "127.0.0.1" not in str(record.__dict__) and "password" not in str(record.__dict__) for record in warnings
    )


def test_a_connection_that_cannot_listen_falls_back_to_sleeping(monkeypatch):
    def refuse(params):
        raise OSError("connection refused at an address that must not be logged")

    monkeypatch.setattr(connection, "get_new_connection", refuse)
    slept = []
    monkeypatch.setattr(wakeup.time, "sleep", slept.append)
    listener = Listener()
    assert listener.enabled and not listener.open()
    assert not listener.wait(0.5) and not listener.wait(0.5)
    assert slept == [0.5, 0.5] and not listener.listening


def test_a_notice_without_a_job_only_makes_the_worker_look(organization):
    worker = Worker(worker_id="nothing")
    with running(worker, idle_sleep=60.0):
        until(lambda: worker._listener is not None and worker._listener.listening)
        for _ in range(3):
            notify()
        queue(organization)  # Still alive and listening after waking for nothing.
        assert started.wait(LIMIT_S)
    assert Job.all_objects.count() == 1


def test_several_notices_are_one_reason_to_look():
    listener = Listener()
    assert listener.open()
    try:
        # Five notices in one commit, distinct because PostgreSQL folds identical notices of one
        # transaction: they reach the listener together, so what is tested is the drain and not
        # when five separate commits happen to arrive (a late one would be one more harmless look).
        with transaction.atomic(), connection.cursor() as cursor:
            for number in range(5):
                cursor.execute("SELECT pg_notify(%s, %s)", [CHANNEL, str(number)])
        assert listener.wait(LIMIT_S)
        assert not listener.wait(0.05)  # The other four were drained with the first.
    finally:
        listener.close()
        assert not listener.listening


def test_a_worker_that_runs_once_opens_no_listening_connection(organization, monkeypatch):
    opened = []
    original = connection.get_new_connection
    monkeypatch.setattr(connection, "get_new_connection", lambda params: opened.append(1) or original(params))
    queue(organization)
    worker = Worker(worker_id="once")
    assert len(worker.run(once=True)) == 1 and worker._listener is None and opened == []


def test_stop_wakes_an_idle_worker_before_idle_sleep_ends(organization, monkeypatch):
    """Stopping a worker already blocked in ``Listener.wait(60)`` ends it at once (#1293)."""
    in_wait = threading.Event()
    real_wait = Listener.wait

    def wait_and_mark(self, seconds):
        in_wait.set()
        return real_wait(self, seconds)

    monkeypatch.setattr(Listener, "wait", wait_and_mark)
    worker = Worker(worker_id="stop-idle")
    stopped_at = 0.0
    with running(worker, idle_sleep=60.0):
        assert in_wait.wait(LIMIT_S)
        stopped_at = time.monotonic()
    assert time.monotonic() - stopped_at < 2.0


def test_stop_wakes_a_polling_worker_before_idle_sleep_ends(organization, monkeypatch):
    """Behind a transaction pooler (no ``LISTEN``), ``stop()`` still interrupts ``idle_sleep`` (#1293)."""
    monkeypatch.setitem(connection.settings_dict, "DISABLE_SERVER_SIDE_CURSORS", True)
    in_wait = threading.Event()
    real_wait = Listener.wait

    def wait_and_mark(self, seconds):
        in_wait.set()
        return real_wait(self, seconds)

    monkeypatch.setattr(Listener, "wait", wait_and_mark)
    worker = Worker(worker_id="stop-pooler")
    stopped_at = 0.0
    with running(worker, idle_sleep=60.0):
        assert in_wait.wait(LIMIT_S)
        stopped_at = time.monotonic()
    assert time.monotonic() - stopped_at < 2.0
