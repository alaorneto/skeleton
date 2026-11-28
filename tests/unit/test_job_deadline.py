"""The job deadline interrupts a handler past its timeout_s (#297)."""

import threading
import time

import pytest

from skeleton.jobs.worker import JobTimeout, _deadline


def test_deadline_is_a_no_op_off_the_main_thread():
    errors = []

    def run():
        try:
            with _deadline(1):
                time.sleep(0.1)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert errors == []


@pytest.mark.posix
def test_deadline_interrupts_and_restores_the_previous_handler():
    import signal

    previous = signal.getsignal(signal.SIGALRM)
    started = time.monotonic()
    with pytest.raises(JobTimeout), _deadline(1):
        time.sleep(5)
    assert time.monotonic() - started < 3
    assert signal.getsignal(signal.SIGALRM) == previous


def test_smtp_has_a_default_timeout():
    from skeleton.conf.mailers import mailer_from_url

    assert mailer_from_url("smtp://mail.example")["OPTIONS"]["timeout"] == 30


def test_job_timeout_is_base_exception_and_not_swallowed_by_handlers(monkeypatch):
    import contextlib

    from django.db import transaction

    from skeleton.jobs.worker import default_worker_id
    from skeleton.notifications import platform_alerts

    assert issubclass(JobTimeout, BaseException)
    assert not issubclass(JobTimeout, Exception)
    # Two workers with the same host and PID get distinct random suffixes (#898).
    first, second = default_worker_id(), default_worker_id()
    assert first != second and len(first.rsplit(":", 2)) == 3

    def timed_out(_now):
        raise JobTimeout()

    monkeypatch.setattr(transaction, "atomic", contextlib.nullcontext)
    monkeypatch.setattr(platform_alerts, "CHECKS", (("slow", timed_out),))
    with pytest.raises(JobTimeout):
        platform_alerts.platform_watch()


def test_run_scheduler_wakes_immediately_on_stop_signal(monkeypatch):
    import signal
    from io import StringIO

    from skeleton.jobs.management.commands import run_scheduler

    handlers = {}
    monkeypatch.setattr(run_scheduler.signal, "signal", lambda sig, fn: handlers.setdefault(sig, fn))
    monkeypatch.setattr(run_scheduler, "maintenance_paused", lambda: True)
    command = run_scheduler.Command(stdout=StringIO())

    def trigger():
        while signal.SIGINT not in handlers:
            time.sleep(0.005)
        time.sleep(0.02)
        handlers[signal.SIGINT](signal.SIGINT, None)

    thread = threading.Thread(target=trigger)
    thread.start()
    started = time.monotonic()
    command.handle(once=False, interval=30.0, database="default")
    elapsed = time.monotonic() - started
    thread.join(timeout=2)
    assert elapsed < 1.0
