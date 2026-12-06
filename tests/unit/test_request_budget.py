"""The time budget of a page (#1170): the setting, its check, the slow-request log and the metric.

A fake clock stands in for the delay: every reading of ``perf_counter`` moves it forward, so a
request takes as long as the test says without sleeping.
"""

import json
import time
from itertools import count
from types import SimpleNamespace

import pytest
from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory

from skeleton.common import request_timing
from skeleton.common.http_logging import RequestCompletionMiddleware
from skeleton.common.logging import SecurityJSONFormatter
from skeleton.common.request_budget import (
    DEFAULT_MS,
    FRAGMENT_HEADER,
    budget_ms,
    is_page,
    over_budget,
    parse_budget,
)
from skeleton.common.request_timing import ViewTimingMiddleware
from skeleton.instance.schema import CATALOG
from skeleton.observability import checks, metrics

TOKEN = "metrics-token-for-tests-0123456789abcdef"


def slow_clock(step_seconds):
    """A ``perf_counter`` that moves ``step_seconds`` forward at every reading.

    It starts from the real clock: a timing opened before the patch still measures forward.
    """
    ticks = count(1)
    start = time.perf_counter()
    return lambda: start + next(ticks) * step_seconds


def page(request):
    return HttpResponse("<p>page</p>", content_type="text/html; charset=utf-8")


def slow_lines(caplog):
    records = [record for record in caplog.records if getattr(record, "event", None) == "http.slow_request"]
    return [json.loads(SecurityJSONFormatter().format(record)) for record in records]


def serve(view, request):
    return RequestCompletionMiddleware(ViewTimingMiddleware(view))(request)


def test_the_budget_is_a_whole_number_of_milliseconds_in_range(subtests):
    for value, expected in (
        (300, 300),
        ("300", 300),
        (" 1200 ", 1200),
        (50, 50),
        (60000, 60000),
        (49, None),
        (60001, None),
        ("0", None),
        ("-5", None),
        ("2.5", None),
        ("fast", None),
        ("", None),
        (None, None),
        (True, None),
    ):
        with subtests.test(value=value):
            assert parse_budget(value) == expected


def test_an_invalid_budget_is_refused_by_e062_and_the_default_applies(settings, subtests):
    with subtests.test("default"):
        assert checks.request_budget_problems() == [] and budget_ms() == DEFAULT_MS == 300
    settings.SKELETON_REQUEST_BUDGET_MS = "1500"
    with subtests.test("configured"):
        assert checks.request_budget_problems() == [] and budget_ms() == 1500
    settings.SKELETON_REQUEST_BUDGET_MS = "fast"
    with subtests.test("invalid"):
        (problem,) = checks.request_budget_problems()
        assert problem.id == "skeleton.E062"
        assert "SKELETON_REQUEST_BUDGET_MS" in problem.msg and "'fast'" in problem.msg
        assert budget_ms() == DEFAULT_MS


def test_the_budget_is_in_the_instance_catalog():
    spec = CATALOG["request_budget_ms"]
    assert spec.env == "SKELETON_REQUEST_BUDGET_MS" and spec.group == "observability"
    assert spec.validate("300") == "300"
    with pytest.raises(ValueError):
        spec.validate("10")


def test_only_pages_have_a_budget(subtests):
    factory = RequestFactory()
    html = HttpResponse("<p></p>", content_type="text/html")
    fragment = HttpResponse("<p></p>", content_type="text/html")
    fragment[FRAGMENT_HEADER] = "1"
    cases = {
        "GET page": (factory.get("/"), html, True),
        "HEAD page": (factory.head("/"), html, True),
        "region asked by site.js": (factory.get("/"), fragment, False),
        "operation status": (factory.get("/"), JsonResponse({"state": "running"}), False),
        "POST action": (factory.post("/"), html, False),
    }
    for name, (request, response, expected) in cases.items():
        with subtests.test(name):
            assert is_page(request, response) is expected
            assert over_budget(request, response, 10_000) is expected
            assert over_budget(request, response, 1) is False


def test_a_page_over_the_budget_leaves_exactly_one_slow_request_line(monkeypatch, caplog, settings):
    settings.SKELETON_REQUEST_BUDGET_MS = 100
    monkeypatch.setattr(request_timing, "perf_counter", slow_clock(0.2))
    serve(page, RequestFactory().get("/budget-unit-path/?q=secret"))
    (line,) = slow_lines(caplog)
    assert line["route"] == "unresolved" and line["status"] == 200
    assert line["budget_ms"] == 100 and line["duration_ms"] > 100
    assert line["db_queries"] == 0 and line["db_ms"] == 0
    text = json.dumps(line)
    assert "budget-unit-path" not in text and "secret" not in text


def test_under_the_budget_or_not_a_page_leaves_none(monkeypatch, caplog, settings, subtests):
    settings.SKELETON_REQUEST_BUDGET_MS = 60000
    monkeypatch.setattr(request_timing, "perf_counter", slow_clock(0.2))
    with subtests.test("under the budget"):
        serve(page, RequestFactory().get("/"))
        assert slow_lines(caplog) == []
    settings.SKELETON_REQUEST_BUDGET_MS = 100
    with subtests.test("a status over the budget"):
        serve(lambda request: JsonResponse({"state": "running"}), RequestFactory().get("/"))
        assert slow_lines(caplog) == []
    with subtests.test("a POST over the budget"):
        serve(page, RequestFactory().post("/"))
        assert slow_lines(caplog) == []


def test_the_metric_counts_slow_pages_by_route_only(monkeypatch, settings):
    settings.SKELETON_METRICS_TOKEN = TOKEN
    settings.SKELETON_REQUEST_BUDGET_MS = 100
    monkeypatch.setattr(metrics, "installed", lambda distributions: True)
    monkeypatch.setattr(metrics, "time", SimpleNamespace(perf_counter=slow_clock(0.2)))
    counter = metrics.slow_request_counter()
    assert counter is metrics.slow_request_counter() and counter._labelnames == ("route",)
    before = counter.labels("unresolved")._value.get()
    middleware = metrics.MetricsMiddleware(page)
    middleware(RequestFactory().get("/budget-metric-path/"))
    middleware(RequestFactory().post("/budget-metric-path/"))
    assert counter.labels("unresolved")._value.get() == before + 1
    names = {family.name for family in metrics._Scrape().collect() if family.name.startswith("skeleton_http")}
    assert "skeleton_http_slow_requests" in names
