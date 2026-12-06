"""A deferred region end to end (#1162), on the example app's home page and its summary route.

Runs on PostgreSQL with the runtime role: the region's route checks everything again, as a page.
"""

import pytest
from django.test import Client
from django.urls import reverse

from examples.notes.models import Note
from skeleton.testing.service_api import build_service_scenario
from skeleton.web.fragments import FRAGMENT_HEADER
from tests import support

pytestmark = pytest.mark.needs_example_app

FRAGMENT = {FRAGMENT_HEADER: "1"}


@pytest.fixture
def scenario(skeleton_db):
    return build_service_scenario(Note, slug="deferred")


def urls(organization):
    kwargs = {"organization_id": organization.pk}
    return reverse("example_notes:home", kwargs=kwargs), reverse("example_notes:summary", kwargs=kwargs)


def login(scenario, user):
    return support.login(user, password=scenario.password)


def test_page_draws_the_placeholder_and_the_route_answers_the_region(scenario, subtests):
    home, summary = urls(scenario.a)
    client = login(scenario, scenario.member)

    with subtests.test("the page does not count, it points at the region's route"):
        page = client.get(home)
        html = page.content.decode()
        assert page.status_code == 200
        assert f'data-deferred-url="{summary}"' in html and "Contando as anotações" in html
        assert "Registros legíveis" not in html

    with subtests.test("asked by site.js: only the region, marked and private"):
        response = client.get(summary, headers=FRAGMENT)
        html = response.content.decode()
        assert response.status_code == 200 and response[FRAGMENT_HEADER] == "1"
        assert "Registros legíveis" in html and "<html" not in html and "<main" not in html
        assert "no-store" in response["Cache-Control"] and "private" in response["Cache-Control"]

    with subtests.test("opened without JavaScript: the region inside the shell"):
        response = client.get(summary)
        html = response.content.decode()
        assert response.status_code == 200 and FRAGMENT_HEADER not in response
        assert "<main" in html and "Resumo das anotações" in html and "Registros legíveis" in html
        assert f'href="{home}"' in html


def test_region_route_denies_what_the_page_denies(scenario, subtests):
    home, summary = urls(scenario.a)

    with subtests.test("anonymous goes to the entry, never gets the region"):
        response = Client().get(summary, headers=FRAGMENT)
        assert response.status_code == 302 and response["Location"].startswith(reverse("account_login"))

    for name in ("outsider", "admin_b"):
        with subtests.test(f"{name}: same answer as the page"):
            client = login(scenario, getattr(scenario, name))
            page, region = client.get(home), client.get(summary, headers=FRAGMENT)
            assert region.status_code == page.status_code != 200
            assert "Registros legíveis" not in region.content.decode()

    with subtests.test("disabled app: same answer as the page"):
        client = login(scenario, scenario.member)
        with scenario.application_disabled():
            page, region = client.get(home), client.get(summary, headers=FRAGMENT)
            assert region.status_code == page.status_code == 403
