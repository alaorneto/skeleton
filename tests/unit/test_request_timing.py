"""Stage timing of a request (#1014), without a database: stages, header value, gating and checks."""

import json
from types import SimpleNamespace

import pytest
from django.core.exceptions import MiddlewareNotUsed
from django.http import HttpResponse
from django.test import RequestFactory
from django.utils.functional import SimpleLazyObject

from skeleton.common import request_timing
from skeleton.common.http_logging import RequestCompletionMiddleware
from skeleton.common.logging import SecurityJSONFormatter, safe_fields
from skeleton.common.request_timing import (
    RequestTiming,
    ViewTimingMiddleware,
    current_timing,
    server_timing_value,
    timed_request,
)
from skeleton.instance.schema import CATALOG
from skeleton.observability import checks
from skeleton.observability.server_timing import ServerTimingMiddleware, resolved_user, server_timing_mode

ADMIN = SimpleNamespace(is_authenticated=True, is_active=True, deleted_at=None, is_staff=True, is_superuser=True)
MEMBER = SimpleNamespace(is_authenticated=True, is_active=True, deleted_at=None, is_staff=False, is_superuser=False)


def test_stages_are_in_order_and_post_follows_the_view():
    timing = RequestTiming(started=10.0, view_started=10.002, view_finished=10.010, db_queries=3, db_seconds=0.004)
    stages = timing.stages(finished=10.011)
    assert list(stages) == ["pre", "view", "db", "post", "total"]
    assert stages == pytest.approx({"pre": 2.0, "view": 8.0, "db": 4.0, "post": 1.0, "total": 11.0})


def test_a_middleware_that_answered_leaves_only_db_and_total():
    stages = RequestTiming(started=1.0).stages(finished=1.5)
    assert list(stages) == ["db", "total"] and stages["total"] == pytest.approx(500.0)


def test_header_value_holds_only_durations_and_the_count():
    value = server_timing_value({"pre": 1.25, "view": 3.0, "db": 0.44, "post": 0.06, "total": 4.75}, 7)
    assert value == 'pre;dur=1.2, view;dur=3.0, db;dur=0.4;desc="7 queries", post;dur=0.1, total;dur=4.8'
    assert server_timing_value({"db": 0.0, "total": 2.0}, 0) == 'db;dur=0.0;desc="0 queries", total;dur=2.0'


def test_sql_counter_counts_and_keeps_no_statement():
    timing = RequestTiming()
    token = request_timing._timing.set(timing)
    try:
        for _ in range(2):
            request_timing._count_sql(lambda *args: "rows", "SELECT secret FROM t WHERE x = %s", ["v"], False, {})
        with pytest.raises(RuntimeError):
            request_timing._count_sql(lambda *args: (_ for _ in ()).throw(RuntimeError()), "SELECT 1", None, False, {})
    finally:
        request_timing._timing.reset(token)
    assert timing.db_queries == 3 and timing.db_seconds >= 0
    assert "secret" not in repr(timing) and "SELECT" not in repr(timing)


def test_counter_outside_a_request_only_executes():
    assert request_timing._count_sql(lambda *args: "rows", "SELECT 1", None, False, {}) == "rows"


def test_timing_is_restored_and_wrappers_removed_even_on_error():
    from django.db import connections

    before = [list(connection.execute_wrappers) for connection in connections.all()]
    with pytest.raises(ValueError), timed_request():
        assert current_timing() is not None
        assert all(request_timing._count_sql in c.execute_wrappers for c in connections.all())
        raise ValueError
    assert current_timing() is None
    assert [list(connection.execute_wrappers) for connection in connections.all()] == before


def test_view_marker_records_the_handler_even_when_it_raises():
    with timed_request() as timing:

        def boom(request):
            raise KeyError

        with pytest.raises(KeyError):
            ViewTimingMiddleware(boom)(object())
    assert timing.view_started is not None and timing.view_finished >= timing.view_started


def test_view_marker_is_inert_without_a_request_timing():
    assert ViewTimingMiddleware(lambda request: "response")(object()) == "response"


def test_http_request_carries_route_and_durations(caplog):
    request = RequestFactory().get("/timing-unit-path/?q=secret")
    RequestCompletionMiddleware(ViewTimingMiddleware(lambda request: HttpResponse()))(request)
    (record,) = [record for record in caplog.records if getattr(record, "event", None) == "http.request"]
    payload = json.loads(SecurityJSONFormatter().format(record))
    assert payload["route"] == "unresolved"
    assert payload["db_queries"] == 0 and payload["db_ms"] == 0 and isinstance(payload["duration_ms"], int)
    assert "timing-unit-path" not in json.dumps(payload) and "secret" not in json.dumps(payload)


def test_log_allowlist_keeps_long_route_patterns_and_drops_other_types():
    route = "a/<str:b>/" * 20
    assert safe_fields({"route": route})["route"] == route[:200]
    assert safe_fields({"duration_ms": 1.5, "db_queries": [1]}) == {}


@pytest.mark.parametrize(
    "configured,debug,effective",
    [
        ("off", False, "off"),
        ("", False, "off"),
        ("bogus", True, "off"),
        ("platform_admins", False, "platform_admins"),
        ("everyone", True, "everyone"),
        ("everyone", False, "platform_admins"),
    ],
)
def test_mode_fails_closed(settings, configured, debug, effective):
    settings.SKELETON_SERVER_TIMING = configured
    settings.DEBUG = debug
    assert server_timing_mode() == effective


def test_middleware_removes_itself_while_off(settings):
    settings.SKELETON_SERVER_TIMING = "off"
    with pytest.raises(MiddlewareNotUsed):
        ServerTimingMiddleware(lambda request: HttpResponse())


def _respond(user):
    request = RequestFactory().get("/")
    request.user = user
    return RequestCompletionMiddleware(ServerTimingMiddleware(ViewTimingMiddleware(lambda r: HttpResponse())))(request)


def test_header_only_for_a_platform_administrator(settings):
    settings.SKELETON_SERVER_TIMING = "platform_admins"
    assert _respond(ADMIN)["Server-Timing"].startswith("pre;dur=")
    for user in (MEMBER, None, SimpleNamespace(**{**vars(ADMIN), "is_superuser": False})):
        assert "Server-Timing" not in _respond(user)


def test_an_unevaluated_lazy_user_is_never_loaded(settings):
    settings.SKELETON_SERVER_TIMING = "platform_admins"
    loaded = []
    lazy = SimpleLazyObject(lambda: loaded.append(1) or ADMIN)
    assert "Server-Timing" not in _respond(lazy)
    assert loaded == [] and resolved_user(SimpleNamespace(user=lazy)) is None
    assert lazy.is_staff is True  # Now evaluated, as the authentication of the request would do.
    assert "Server-Timing" in _respond(lazy)


def test_everyone_with_debug_reaches_anonymous(settings):
    settings.SKELETON_SERVER_TIMING = "everyone"
    settings.DEBUG = True
    assert "Server-Timing" in _respond(None)


@pytest.mark.parametrize(
    "configured,debug,ids",
    [
        ("off", False, []),
        ("platform_admins", False, []),
        ("everyone", True, []),
        ("everyone", False, ["skeleton.E053"]),
        ("sometimes", True, ["skeleton.E053"]),
    ],
)
def test_check_refuses_unknown_values_and_everyone_outside_debug(settings, configured, debug, ids):
    settings.SKELETON_SERVER_TIMING = configured
    settings.DEBUG = debug
    assert [problem.id for problem in checks.server_timing_problems()] == ids


def test_setting_is_a_closed_choice_of_the_instance_catalog():
    spec = CATALOG["server_timing"]
    assert spec.env == "SKELETON_SERVER_TIMING" and not spec.secret and spec.group == "observability"
    assert [value for value, _ in spec.choices] == ["off", "platform_admins", "everyone"]
    with pytest.raises(ValueError):
        spec.clean("on")


def test_middleware_order_brackets_the_stack(settings):
    middleware = list(settings.MIDDLEWARE)
    completion = middleware.index("skeleton.common.http_logging.RequestCompletionMiddleware")
    assert middleware[completion + 1] == "skeleton.observability.server_timing.ServerTimingMiddleware"
    assert middleware[-1] == "skeleton.common.request_timing.ViewTimingMiddleware"
