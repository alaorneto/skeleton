"""The worker looks for expired leases when it starts and then at most every ``REAP_EVERY_S`` (#1223)."""

from skeleton.jobs import worker as worker_module
from skeleton.jobs.worker import REAP_EVERY_S, Worker


def test_continuous_command_counts_without_retaining_results(monkeypatch):
    import io
    import weakref

    from skeleton.jobs.management.commands import run_worker

    class Result:
        pass

    live = weakref.WeakSet()
    calls = 0

    def step(worker):
        nonlocal calls
        calls += 1
        result = Result()
        live.add(result)
        assert len(live) <= 2
        if calls == 50_000:
            worker.stop()
        return result

    monkeypatch.setattr(Worker, "run_once", step)
    monkeypatch.setattr(Worker, "_beat", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker_module, "maintenance_paused", lambda: False)
    monkeypatch.setattr(worker_module.Listener, "open", lambda self: None)
    monkeypatch.setattr(run_worker.signal, "signal", lambda *args: None)
    output = io.StringIO()
    command = run_worker.Command(stdout=output)
    command.handle(once=False, queues="default", max_jobs=None, worker_id="continuous", database="default")
    assert not live and output.getvalue().strip() == "Jobs processados: 50000."


def test_expired_leases_are_looked_for_at_the_start_and_then_by_the_interval(monkeypatch):
    clock, reaps = {"now": 1000.0}, []
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(worker_module, "reap_expired_leases", lambda *, using: reaps.append(clock["now"]))
    monkeypatch.setattr(worker_module, "claim", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker_module, "maintenance_paused", lambda: False)
    worker = Worker(worker_id="reap")
    for elapsed in (0.0, 0.1, 5.0, REAP_EVERY_S - 0.01):
        clock["now"] = 1000.0 + elapsed
        assert worker.run_once() is None
    assert reaps == [1000.0]  # Once, at the first turn, however many turns followed.
    clock["now"] = 1000.0 + REAP_EVERY_S
    worker.run_once()
    clock["now"] += 1.0
    worker.run_once()
    assert reaps == [1000.0, 1000.0 + REAP_EVERY_S]
    assert Worker(worker_id="another").run_once() is None and len(reaps) == 3  # Each worker at its own start.


def test_a_paused_or_stopping_worker_looks_for_nothing(monkeypatch):
    reaps = []
    monkeypatch.setattr(worker_module, "reap_expired_leases", lambda *, using: reaps.append(1))
    monkeypatch.setattr(worker_module, "claim", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker_module, "maintenance_paused", lambda: True)
    assert Worker(worker_id="paused").run_once() is None
    monkeypatch.setattr(worker_module, "maintenance_paused", lambda: False)
    stopping = Worker(worker_id="stopping")
    stopping.stop()
    assert stopping.run_once() is None and reaps == []
