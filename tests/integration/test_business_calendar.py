"""The administrator edits the organization's business calendar on the settings page (#416)."""

import pytest
from django.urls import reverse

from skeleton.tenancy.business_hours import organization_calendar
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app


@pytest.fixture
def scenario(skeleton_db):
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="calendar-hours")


def save(client, organization, **fields):
    page = reverse("web:organization-settings", args=[organization.pk])
    form = client.get(page).context["form"]
    data = {**{name: "" if form.initial.get(name) is None else form.initial[name] for name in form.fields}, **fields}
    return client.post(page, {name: value for name, value in data.items() if value is not None})


def test_the_administrator_saves_the_calendar_and_it_stays_in_its_organization(scenario):
    admin = support.login(scenario.admin_a, password=FIXTURE_PASSWORD, csrf=False)
    saved = save(
        admin, scenario.a, business_hours="seg 09:00-12:00 13:00-18:00\nsex 08:00-12:00", holidays="2026-12-25"
    )
    assert saved.status_code == 302, saved.context["form"].errors
    shown = admin.get(reverse("web:organization-settings", args=[scenario.a.pk])).content.decode()
    # The week is a table of time inputs and the holidays are date inputs (#957).
    for name, value in (("business_hours_0", "09:00"), ("business_hours_3", "18:00"), ("business_hours_16", "08:00")):
        assert f'name="{name}" value="{value}"' in shown, name
    assert 'type="date" name="holidays_0" id="id_holidays_0" value="2026-12-25"' in shown
    with scenario.acting(scenario.admin_a, scenario.a):
        assert organization_calendar().holidays and 0 in organization_calendar().hours
    with scenario.acting(scenario.admin_b, scenario.b):
        assert organization_calendar() is None  # B has no calendar.
    wrong = save(admin, scenario.a, business_hours="seg 18:00-09:00")
    assert wrong.status_code == 400


def test_a_member_cannot_change_the_calendar(scenario):
    member = support.login(scenario.member, password=FIXTURE_PASSWORD, csrf=False)
    assert member.get(reverse("web:organization-settings", args=[scenario.a.pk])).status_code in (403, 404)


def test_the_week_and_the_holidays_are_typed_in_inputs(scenario):
    """The inputs compose the same stored text (#957); a half-filled shift comes back with the day named."""
    admin = support.login(scenario.admin_a, password=FIXTURE_PASSWORD, csrf=False)
    page = reverse("web:organization-settings", args=[scenario.a.pk])
    form = admin.get(page).context["form"]
    data = {name: form.initial.get(name) or "" for name in ("display_name", "default_language", "default_timezone")}
    data["revision"] = form.initial["revision"]
    week = {f"business_hours_{index}": "" for index in range(28)}
    week.update(business_hours_0="09:00", business_hours_1="12:00", business_hours_2="13:00", business_hours_3="18:00")
    saved = admin.post(page, {**data, **week, "holidays_0": "2026-12-25", "holidays_1": "", "holidays_2": "2027-01-01"})
    assert saved.status_code == 302, saved.context["form"].errors
    with scenario.acting(scenario.admin_a, scenario.a):
        calendar = organization_calendar()
        assert len(calendar.hours[0]) == 2 and len(calendar.holidays) == 2
    half = admin.post(page, {**data, **week, "revision": data["revision"] + 1, "business_hours_5": "10:00"})
    assert half.status_code == 400
    assert "Terça: informe o início e o fim" in half.context["form"].errors["business_hours"][0]
    assert 'name="business_hours_5" value="10:00"' in half.content.decode()  # What was typed comes back.


def test_a_calendar_with_three_shifts_keeps_them_on_the_screen(scenario):
    admin = support.login(scenario.admin_a, password=FIXTURE_PASSWORD, csrf=False)
    assert save(admin, scenario.a, business_hours="seg 07:00-09:00 10:00-12:00 13:00-15:00").status_code == 302
    page = reverse("web:organization-settings", args=[scenario.a.pk])
    shown = admin.get(page)
    assert 'name="business_hours_4" value="13:00"' in shown.content.decode()
    form = shown.context["form"]
    data = {name: form.initial.get(name) or "" for name in ("display_name", "default_language", "default_timezone")}
    shown_values = form.fields["business_hours"].widget.decompress(form.initial["business_hours"])
    assert len(shown_values) == 42  # Seven days of three shifts.
    week = {f"business_hours_{index}": value for index, value in enumerate(shown_values)}
    saved = admin.post(page, {**data, **week, "revision": form.initial["revision"]})
    assert saved.status_code == 302, saved.context["form"].errors
    with scenario.acting(scenario.admin_a, scenario.a):
        assert len(organization_calendar().hours[0]) == 3
