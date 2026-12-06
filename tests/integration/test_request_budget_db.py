"""A real page over the budget (#1170): one ``http.slow_request`` line; its deferred region, none.

A fake clock stands in for the delay (every ``perf_counter`` reading moves it forward), through
the whole middleware stack with the example app's home page and the route of its region.
Runs on PostgreSQL with the runtime role.
"""

import json
import time
from itertools import count

import pytest
from django.urls import reverse

from examples.notes.models import Note
from skeleton.common import request_timing
from skeleton.common.logging import SecurityJSONFormatter
from skeleton.testing.service_api import build_service_scenario
from skeleton.web.fragments import FRAGMENT_HEADER
from tests import support

pytestmark = pytest.mark.needs_example_app


@pytest.fixture
def scenario(skeleton_db):
    return build_service_scenario(Note, slug="budget")


def slow_lines(caplog):
    records = [record for record in caplog.records if getattr(record, "event", None) == "http.slow_request"]
    return [json.loads(SecurityJSONFormatter().format(record)) for record in records]


def test_a_slow_page_is_logged_once_and_its_region_is_not(scenario, monkeypatch, caplog, settings, subtests):
    kwargs = {"organization_id": scenario.a.pk}
    home = reverse("example_notes:home", kwargs=kwargs)
    summary = reverse("example_notes:summary", kwargs=kwargs)
    client = support.login(scenario.member, password=scenario.password)
    ticks, start = count(1), time.perf_counter()
    monkeypatch.setattr(request_timing, "perf_counter", lambda: start + next(ticks) * 0.05)
    settings.SKELETON_REQUEST_BUDGET_MS = 100

    with subtests.test("the page"):
        caplog.clear()
        assert client.get(home).status_code == 200
        (line,) = slow_lines(caplog)
        assert "<org:organization_id>" in line["route"]  # The pattern, never the organization.
        assert line["duration_ms"] > line["budget_ms"] == 100 and line["db_queries"] > 0
        text = json.dumps(line)
        assert str(scenario.a.pk) not in line["route"] and scenario.member.email not in text

    with subtests.test("its region, asked by site.js"):
        caplog.clear()
        assert client.get(summary, headers={FRAGMENT_HEADER: "1"}).status_code == 200
        assert slow_lines(caplog) == []

    with subtests.test("the page within a larger budget"):
        settings.SKELETON_REQUEST_BUDGET_MS = 60000
        caplog.clear()
        assert client.get(home).status_code == 200
        assert slow_lines(caplog) == []
