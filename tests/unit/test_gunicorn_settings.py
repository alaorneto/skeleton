"""Workers and threads of the web service from the environment (#1169)."""

import importlib
import re
from pathlib import Path

import pytest

from skeleton.conf import gunicorn
from skeleton.conf.gunicorn import DEFAULT_THREADS, DEFAULT_WORKERS, web_concurrency

ROOT = Path(__file__).resolve().parents[2]


def test_defaults_wait_for_io_with_threads():
    assert web_concurrency({}) == (DEFAULT_WORKERS, DEFAULT_THREADS) == (3, 4)
    assert web_concurrency({"SKELETON_WEB_WORKERS": " ", "SKELETON_WEB_THREADS": ""}) == (3, 4)


def test_the_environment_sets_workers_and_threads():
    assert web_concurrency({"SKELETON_WEB_WORKERS": "5", "SKELETON_WEB_THREADS": "1"}) == (5, 1)
    assert web_concurrency({"SKELETON_WEB_WORKERS": "64", "SKELETON_WEB_THREADS": "64"}) == (64, 64)


@pytest.mark.parametrize("value", ["0", "-1", "65", "2.5", "four", "0x4"])
@pytest.mark.parametrize("name", ["SKELETON_WEB_WORKERS", "SKELETON_WEB_THREADS"])
def test_an_invalid_value_names_the_variable(name, value):
    with pytest.raises(ValueError, match=name):
        web_concurrency({name: value})


def test_the_module_is_gunicorn_configuration(monkeypatch, subtests):
    try:
        for threads, worker_class in (("4", "gthread"), ("1", "sync")):
            with subtests.test(threads=threads):
                monkeypatch.setenv("SKELETON_WEB_WORKERS", "2")
                monkeypatch.setenv("SKELETON_WEB_THREADS", threads)
                module = importlib.reload(gunicorn)
                assert (module.workers, module.threads, module.worker_class) == (2, int(threads), worker_class)
                assert module.timeout == 120
    finally:
        monkeypatch.undo()
        importlib.reload(gunicorn)


def test_every_web_command_reads_this_configuration(subtests):
    """No image or compose file pins the workers on the command line again (#1169)."""
    for path in ("Dockerfile", "deploy/agent/Dockerfile", "compose.yaml", "compose.sandbox.yaml"):
        with subtests.test(path):
            text = (ROOT / path).read_text(encoding="utf-8")
            commands = [line for line in text.splitlines() if "config.wsgi:application" in line]
            assert commands, path
            for line in commands:
                assert "python:skeleton.conf.gunicorn" in line
                assert not re.search(r'"--(workers|threads|worker-class)"', line), line


class _Cursor:
    def __init__(self, available):
        self.available = available

    def execute(self, sql):
        assert "max_connections" in sql and "superuser_reserved_connections" in sql

    def fetchone(self):
        return (self.available,)


def test_w061_warns_when_postgresql_cannot_take_every_thread(subtests):
    from skeleton.system.checks.environment import connection_budget_problems

    environ = {"SKELETON_WEB_WORKERS": "3", "SKELETON_WEB_THREADS": "4"}  # 12 threads + worker, scheduler, agent
    with subtests.test("fits"):
        assert connection_budget_problems("default", _Cursor(15), environ) == []
    with subtests.test("does not fit"):
        (problem,) = connection_budget_problems("default", _Cursor(14), environ)
        assert problem.id == "skeleton.W061"
        assert "need 15 connections" in problem.msg and "14" in problem.msg
    with subtests.test("invalid variable"):
        (problem,) = connection_budget_problems("default", _Cursor(100), {"SKELETON_WEB_THREADS": "0"})
        assert problem.id == "skeleton.W061" and "SKELETON_WEB_THREADS" in problem.msg
