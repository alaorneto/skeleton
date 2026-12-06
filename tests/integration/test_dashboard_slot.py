"""The organization dashboard on the slot ``skeleton.dashboard`` (#1055), on PostgreSQL with the runtime role.

Widgets of two apps (the example Notes app and a fixture app) on the published home: each one
disappears with its own app, a failing one still becomes the neutral box, and the slot's
drawing shows the same widgets the dashboard does.
"""

import pytest
from django.test import RequestFactory
from django.urls import reverse

from skeleton.system import dashboard_widgets, slots
from skeleton.system.dashboard_widgets import DASHBOARD_SLOT, DashboardWidget, register_dashboard_widget
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests.support import login, with_regions

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
OTHER = "dash_other"
RECENT = "example_notes.recent"
SUMMARY = f"{OTHER}.summary"
BROKEN = f"{OTHER}.broken"
UNAVAILABLE = "Este quadro não está disponível agora."


def summary(*, request, actor):
    return {"notes": ()}


def broken(*, request, actor):
    raise RuntimeError("secret detail of the app")


@pytest.fixture
def scenario(monkeypatch):
    from examples.notes.models import Note
    from skeleton.system.app_registry import AppManifest, register_app, unregister_app

    monkeypatch.setattr(dashboard_widgets, "_registry", dict(dashboard_widgets._registry))
    monkeypatch.setattr(slots, "_contributions", dict(slots._contributions))
    scenario = build_service_scenario(Note, slug="dashboard-slot")
    register_app(AppManifest(app_label=OTHER, label=OTHER, description="Fixture of the dashboard slot tests"))
    try:
        open_app(OTHER)
        activate_app(OTHER, scenario.a.pk)
        template = "example_notes/widgets/recent.html"
        register_dashboard_widget(DashboardWidget(SUMMARY, OTHER, "Resumo da outra app", template, summary))
        register_dashboard_widget(DashboardWidget(BROKEN, OTHER, "Quadro quebrado", template, broken))
        from skeleton.tenancy.pages import save_organization_page

        blocks = [{"type": "widget", "name": name} for name in (RECENT, SUMMARY, BROKEN)]
        with acting_as(scenario.admin_a, scenario.a) as actor:
            save_organization_page(
                actor=actor,
                slot="home",
                document={"version": 1, "blocks": [*blocks, {"type": "text", "heading": "Depois", "body": "Fim"}]},
                published=True,
                expected_revision=0,
            )
        yield scenario
    finally:
        unregister_app(OTHER)


def page(scenario):
    """The dashboard once its deferred widgets loaded (#1166), as the person sees it."""
    client = login(scenario.member, password=FIXTURE_PASSWORD, csrf=False)
    url = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
    assert client.get(url).status_code == 200
    return with_regions(client, url)


def test_widgets_of_two_apps_follow_their_own_app(scenario, subtests):
    from skeleton.system.models import AppInstallation
    from skeleton.tenancy.context import system_context

    with subtests.test("both apps effective"):
        html = page(scenario)
        assert "Anotações recentes" in html and "Resumo da outra app" in html and "Depois" in html
        assert "Quadro quebrado" in html and UNAVAILABLE in html and "secret detail" not in html
    with subtests.test("the Notes app disabled: only the other app's widgets"), scenario.application_disabled():
        html = page(scenario)
        assert "Anotações recentes" not in html and "Resumo da outra app" in html
    with subtests.test("the other app disabled: only the Notes widget"):
        with system_context(reason="test:dashboard-slot", organization_id=scenario.a.pk):
            record = AppInstallation.all_objects.get(organization_id=scenario.a.pk, app_label=OTHER)
            record.enabled = False
            record.save(update_fields={"enabled"})
        html = page(scenario)
        assert "Anotações recentes" in html and "Resumo da outra app" not in html and "Quadro quebrado" not in html
        assert "Depois" in html


def test_the_slot_shows_the_same_widgets_as_the_dashboard(scenario):
    from skeleton.system.dashboard_widgets import visible_widgets
    from skeleton.system.slots import visible_contributions
    from skeleton.web.slots import render_slot_html

    request = RequestFactory().get("/")
    with acting_as(scenario.member, scenario.a) as actor:
        request.user = actor
        subject = {"organization_id": scenario.a.pk}
        widgets = [widget.name for widget in visible_widgets(actor)]
        assert [
            item.name for item in visible_contributions(DASHBOARD_SLOT.name, user=actor, subject=subject)
        ] == widgets
        assert {RECENT, SUMMARY, BROKEN} <= set(widgets)
        html = str(render_slot_html(request, DASHBOARD_SLOT.name, **subject))
    assert "Resumo da outra app" in html and 'id="slot-dash-other-summary"' in html and "secret detail" not in html
