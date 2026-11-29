"""Stage timing of a request (#1014): http.request fields and the Server-Timing header, in PostgreSQL."""

import json
import re

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.common.logging import SecurityJSONFormatter
from skeleton.common.routes import route_label
from skeleton.testing.people import add_member, make_organization, make_person
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Timing-Password!1014"
SLUG = "timing-org"
UUID_PATTERN = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE)
TRANSACTION_CONTROL = {"BEGIN", "COMMIT", "ROLLBACK"}
STAGE = re.compile(r"^(pre|view|db|post|total);dur=\d+\.\d(;desc=\"\d+ queries\")?$")


@pytest.fixture
def people():
    admin, organization = bootstrap_identity(
        email="timing-admin@example.test", organization=SLUG, name="Timing Admin", password=PASSWORD
    )
    member = make_person(email="timing-member@example.test", password=PASSWORD)
    add_member(organization=organization, user=member)
    other_admin = make_person(email="timing-other@example.test", password=PASSWORD)
    other = make_organization(owner=other_admin, slug="timing-other", name="Timing Other")
    return {"admin": admin, "organization": organization, "member": member, "other_admin": other_admin, "other": other}


def completed(caplog):
    records = [record for record in caplog.records if getattr(record, "event", None) == "http.request"]
    return [json.loads(SecurityJSONFormatter().format(record)) for record in records]


def stages(header):
    parts = [part.strip() for part in header.split(",")]
    assert all(STAGE.match(part) for part in parts), header
    return {part.split(";", 1)[0]: part for part in parts}


def test_http_request_logs_route_duration_and_every_statement(people, caplog):
    organization = people["organization"]
    client = support.login(people["admin"], password=PASSWORD, csrf=False)
    caplog.clear()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("web:organization-settings", args=[organization.pk]))
    assert response.status_code == 200
    (payload,) = completed(caplog)
    # Django lists BEGIN and COMMIT among the captured queries; they never go through execute().
    statements = [query for query in queries.captured_queries if query["sql"] not in TRANSACTION_CONTROL]
    assert payload["db_queries"] == len(statements) > 0
    assert isinstance(payload["duration_ms"], int) and payload["duration_ms"] >= payload["db_ms"] >= 0
    assert payload["route"] == route_label(response.wsgi_request)
    assert payload["route"].endswith("settings/")
    text = json.dumps(payload)
    assert not UUID_PATTERN.search(payload["route"]) and SLUG not in payload["route"]
    assert "SELECT" not in text and "/settings" not in text and "timing-admin" not in text


def test_anonymous_login_page_and_unresolved_path_are_labelled_by_pattern(people, caplog):
    client = Client()
    client.get(reverse("account_login"))
    client.get("/timing-missing-path/")
    login, missing = completed(caplog)
    assert login["route"] == "accounts/login/"
    assert missing["route"] == "unresolved" and missing["status"] == 404
    assert "timing-missing-path" not in json.dumps(missing)


def test_header_is_off_by_default(people):
    client = support.login(people["admin"], password=PASSWORD, csrf=False)
    assert "Server-Timing" not in client.get(reverse("account_login"))
    assert "Server-Timing" not in client.get("/timing-missing-path/")


def test_platform_admin_receives_each_stage(people, settings):
    settings.SKELETON_SERVER_TIMING = "platform_admins"
    organization = people["organization"]
    client = support.login(people["admin"], password=PASSWORD, csrf=False)
    page = client.get(reverse("web:organization-settings", args=[organization.pk]))
    assert page.status_code == 200
    found = stages(page["Server-Timing"])
    assert list(found) == ["pre", "view", "db", "post", "total"]
    assert re.search(r'desc="[1-9]\d* queries"', found["db"])
    assert not UUID_PATTERN.search(page["Server-Timing"])
    missing = client.get("/timing-missing-path/")
    assert missing.status_code == 404 and "total" in stages(missing["Server-Timing"])
    api = client.get("/api/v1/me/")
    assert "Server-Timing" in api


@pytest.mark.parametrize("who", ["anonymous", "member", "other_admin"])
def test_nobody_else_receives_the_header(people, settings, who, subtests):
    settings.SKELETON_SERVER_TIMING = "platform_admins"
    organization = people["organization"]
    client = Client() if who == "anonymous" else support.login(people[who], password=PASSWORD, csrf=False)
    paths = {
        "own page": reverse("account_login") if who == "anonymous" else reverse("account_email"),
        "foreign organization": reverse("web:organization-settings", args=[organization.pk]),
        "platform": "/platform/",
        "missing": "/timing-missing-path/",
        "api": "/api/v1/me/",
    }
    for name, path in paths.items():
        with subtests.test(path=name):
            response = client.get(path)
            assert "Server-Timing" not in response, (name, response.status_code)


def test_everyone_outside_debug_still_only_reaches_platform_admins(people, settings):
    settings.SKELETON_SERVER_TIMING = "everyone"
    settings.DEBUG = False
    assert "Server-Timing" not in Client().get(reverse("account_login"))
    admin = support.login(people["admin"], password=PASSWORD, csrf=False)
    assert "Server-Timing" in admin.get(reverse("account_email"))


def test_everyone_with_debug_reaches_anonymous(people, settings):
    settings.SKELETON_SERVER_TIMING = "everyone"
    settings.DEBUG = True
    response = Client().get(reverse("account_login"))
    assert list(stages(response["Server-Timing"])) == ["pre", "view", "db", "post", "total"]
