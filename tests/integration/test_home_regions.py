"""Regions and heading of the organization's home filled by apps (#1483), on PostgreSQL with the runtime role."""

import re

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.urls import reverse

from skeleton.system import dashboard_widgets
from skeleton.system.dashboard_widgets import DashboardWidget, HomeHeading, dashboard_widget_problems
from skeleton.testing.people import FIXTURE_PASSWORD
from skeleton.testing.service_api import build_service_scenario
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TEMPLATE = "example_notes/widgets/recent.html"
# The core greets by the hour, or welcomes who has just arrived (#1484); an app's heading comes first.
GREETING = re.compile(r"<h1>(?:Bom dia|Boa tarde|Boa noite|Boas-vindas)")


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="home-regions")


@pytest.fixture
def add(monkeypatch):
    monkeypatch.setattr(dashboard_widgets, "_registry", dict(dashboard_widgets._registry))
    monkeypatch.setattr(dashboard_widgets, "_headings", {})

    def register(slug, region, **changes):
        name = f"example_notes.{slug}"
        values = {"context": lambda **kwargs: {}, "deferred": False, "region": region, **changes}
        dashboard_widgets._registry[name] = DashboardWidget(name, "example_notes", f"Quadro {slug}", TEMPLATE, **values)

    return register


def home(user, organization):
    response = login(user, password=FIXTURE_PASSWORD).get(
        reverse("web:dashboard", kwargs={"organization_id": organization.pk})
    )
    assert response.status_code == 200
    return response


def shown(response):
    return {
        region: [box["name"].split(".")[1] for box in boxes] for region, boxes in response.context["regions"].items()
    }


def test_regions_are_for_the_people_they_name(scenario, add, subtests):
    member = scenario.member.pk
    add("late", "main", order=200)
    add("early", "main", order=5)
    add("next", "now", visible=lambda *, actor: actor.pk == member)
    add("month", "side", capability="apps.manage")
    with subtests.test("the member"):
        response = home(scenario.member, scenario.a)
        assert shown(response) == {"now": ["next"], "main": ["early", "late"], "side": []}
        assert response.context["blocks"] == []  # The app's main content replaces the default blocks.
        html = response.content.decode()
        assert html.index('data-home-now="example_notes.next"') < html.index("Quadro early") < html.index("Quadro late")
        assert "home-grid" not in html
    with subtests.test("the administrator"):
        response = home(scenario.admin_a, scenario.a)
        assert shown(response) == {"now": [], "main": ["early", "late"], "side": ["month"]}
        assert 'class="home-grid"' in response.content.decode()
    with subtests.test("another organization, with the app off"), scenario.application_disabled(scenario.b):
        response = home(scenario.admin_b, scenario.b)
        assert shown(response) == {"now": [], "main": [], "side": []}
        # No app is on: the way to the apps comes to the main column (#1484).
        assert [block["type"] for block in response.context["blocks"]] == ["tasks", "apps"]
        assert response.context["side_blocks"] == []
        assert response.context["welcome"]  # Nothing waits for who has just arrived (#1484).


def test_the_core_home_stays_without_main_content(scenario, add):
    add("next", "now")
    add("nothing", "main", context=lambda **kwargs: None)

    def refused(**kwargs):
        raise PermissionDenied

    add("refused", "main", context=refused)
    response = home(scenario.member, scenario.a)
    assert shown(response) == {"now": ["next"], "main": [], "side": []}
    assert [block["type"] for block in response.context["blocks"]] == ["tasks", "notifications"]
    assert [block["type"] for block in response.context["side_blocks"]] == ["apps"]


def test_a_failure_costs_only_its_box(scenario, add):
    def broken(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT nothing FROM nowhere")

    add("broken", "main", context=broken)
    add("good", "side")
    response = home(scenario.member, scenario.a)
    assert shown(response) == {"now": [], "main": ["broken"], "side": ["good"]}
    assert "Este quadro não está disponível agora." in response.content.decode()


def test_a_deferred_box_loads_by_its_route_and_says_when_there_is_nothing(scenario, add):
    add("slow", "main", deferred=True, context=lambda **kwargs: None)
    add("mine", "side", deferred=True, visible=lambda *, actor: False)
    client = login(scenario.member, password=FIXTURE_PASSWORD)

    def route(name):
        return reverse("web:dashboard-widget", kwargs={"organization_id": scenario.a.pk, "name": name})

    page = client.get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})).content.decode()
    assert route("example_notes.slow") in page and route("example_notes.mine") not in page
    answer = client.get(route("example_notes.slow"), headers={"X-Skeleton-Fragment": "1"})
    assert answer.status_code == 200 and "Nada precisa de você agora." in answer.content.decode()
    assert client.get(route("example_notes.mine")).status_code == 404


def test_published_blocks_stay_and_a_region_is_never_a_choice_of_the_editor(scenario, add):
    from skeleton.tenancy.pages import save_organization_page
    from skeleton.testing.service_api import acting_as
    from skeleton.web.settings_views import home_page_editor

    add("work", "main")
    document = {
        "version": 1,
        "blocks": [{"type": "notifications"}, {"type": "widget", "name": "example_notes.work"}],
    }
    with acting_as(scenario.admin_a, scenario.a) as actor:
        save_organization_page(actor=actor, slot="home", document=document, published=True, expected_revision=0)
        from django.test import RequestFactory

        request = RequestFactory().get("/")
        request.user = actor
        assert "example_notes.work" not in dict(home_page_editor(request, scenario.a.pk).widget_choices)
    response = home(scenario.member, scenario.a)
    assert shown(response)["main"] == ["work"]
    assert [block["type"] for block in response.context["blocks"]] == ["notifications"]


def test_the_heading_of_the_home_for_a_person(scenario, add, subtests):
    member = scenario.member.pk

    def heading(*, actor):
        return HomeHeading("Boa tarde, Ana", "3 pendências hoje") if actor.pk == member else None

    dashboard_widgets.register_home_heading("example_notes", heading)
    with subtests.test("the person"):
        html = home(scenario.member, scenario.a).content.decode()
        assert "<h1>Boa tarde, Ana</h1>" in html and "3 pendências hoje" in html
    with subtests.test("someone else"):
        assert GREETING.search(home(scenario.admin_a, scenario.a).content.decode())
    with subtests.test("app off"), scenario.application_disabled():
        assert GREETING.search(home(scenario.member, scenario.a).content.decode())
    with subtests.test("text is escaped and an error costs only the heading"):
        dashboard_widgets._headings["example_notes"] = (100, lambda *, actor: HomeHeading("<b>x</b>"))
        assert "&lt;b&gt;x&lt;/b&gt;" in home(scenario.member, scenario.a).content.decode()
        dashboard_widgets._headings["example_notes"] = (100, lambda *, actor: "text")
        assert GREETING.search(home(scenario.member, scenario.a).content.decode())


def test_the_check_reports_a_bad_region(add):
    add("bad", "top", order="1", visible="yes")
    problems = "\n".join(item for item in dashboard_widget_problems() if item.startswith("example_notes.bad"))
    assert "region 'top'" in problems and "order must be" in problems and "visible is not callable" in problems


def test_a_box_may_have_a_small_form(scenario, add, monkeypatch):
    """The template of a box gets the CSRF token of the page and nothing else of the shell."""
    from skeleton.web import slots

    seen = []

    def render(name, context):
        seen.append((name, bool(str(context.get("csrf_token", ""))), "organization_memberships" in context))
        return "x"

    add("work", "now")
    monkeypatch.setattr(slots, "render_to_string", render)
    home(scenario.member, scenario.a)
    assert seen == [(TEMPLATE, True, False)]
