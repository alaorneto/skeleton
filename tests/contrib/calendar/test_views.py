"""Calendar pages (#71): validated parameters, never an unreadable event, landmarks, no JavaScript."""

from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse

from skeleton.contrib.calendar import services
from skeleton.contrib.calendar.models import Calendar, Event
from tools.security_fixtures import actor_tenant

DAY = "2026-12-14"  # A Monday.
START = datetime(2026, 12, 14, 13, 0, tzinfo=UTC)


def home(organization):
    return reverse("skeleton_calendar:home", kwargs={"organization_id": organization.pk})


@pytest.mark.parametrize("query", ["?view=year", "?view=week&date=14/12/2026", "?date=2026-13-40", "?date=0001-01-01"])
def test_invalid_parameters_answer_400(agenda, login, query):
    client = login(agenda.alice)
    response = client.get(home(agenda.a) + query)
    assert response.status_code == 400 and "Pedido inválido" in response.content.decode()


@pytest.mark.parametrize("view", ["month", "week", "day", "list"])
def test_each_view_renders_without_scripts_and_with_landmarks(agenda, login, view):
    with actor_tenant(agenda.alice, agenda.a):
        calendar = services.ensure_personal_calendar(agenda.alice)
        services.create_event(
            actor=agenda.alice,
            calendar_id=calendar.pk,
            data={"title": "Visível", "starts_at": START, "ends_at": START + timedelta(hours=1)},
        )
    html = login(agenda.alice).get(home(agenda.a) + f"?view={view}&date={DAY}").content.decode()
    assert "Visível" in html
    assert 'aria-label="Navegação da agenda"' in html and 'aria-current="page"' in html
    assert "<h2 " in html and "<time datetime=" in html


def test_unreadable_and_private_events_are_never_rendered(agenda, login):
    with actor_tenant(agenda.alice, agenda.a):
        personal = services.ensure_personal_calendar(agenda.alice)
        services.create_event(
            actor=agenda.alice,
            calendar_id=personal.pk,
            data={"title": "Consulta médica", "starts_at": START, "ends_at": START + timedelta(hours=1)},
        )
        shared = Calendar(
            organization_id=agenda.a.pk, owner=agenda.alice, name="Time", kind="shared", visibility="organization"
        )
        shared.save()
        services.create_event(
            actor=agenda.alice,
            calendar_id=shared.pk,
            data={
                "title": "Entrevista sigilosa",
                "starts_at": START,
                "ends_at": START + timedelta(hours=1),
                "is_private": True,
            },
        )
    html = login(agenda.bob).get(home(agenda.a) + f"?view=week&date={DAY}").content.decode()
    assert "Consulta médica" not in html  # Alice's personal calendar is not readable by Bob.
    assert "Entrevista sigilosa" not in html
    assert '<span class="text-body-subtle">Ocupado</span>' in html  # A private event is a busy block.


def test_event_form_creates_with_a_plain_post(agenda, login):
    client = login(agenda.alice)
    url = reverse("skeleton_calendar:event-new", kwargs={"organization_id": agenda.a.pk})
    with actor_tenant(agenda.alice, agenda.a):
        calendar = services.ensure_personal_calendar(agenda.alice)
    response = client.post(
        url,
        {
            "calendar": str(calendar.pk),
            "title": "Treino",
            "day": DAY,
            "start": "07:00",
            "end": "08:00",
            "repeat": "weekly",
            "count": "4",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assert response.status_code == 302
    with actor_tenant(agenda.alice, agenda.a):
        event = Event.objects.get(title="Treino")
    assert event.rrule == "FREQ=WEEKLY;COUNT=4"
    bad = client.post(
        url,
        {
            "calendar": str(calendar.pk),
            "title": "x",
            "day": DAY,
            "repeat": "none",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assert bad.status_code == 400  # Neither times nor all-day.


# --------------------------------------------------------------------------- tenant_page (#234)

ROUTES = (
    ("home", "get", {}),
    ("event-new", "post", {}),
    ("event-cancel", "post", {"sysid": "00000000-0000-4000-8000-000000000000"}),
    ("member-access", "post", {}),
    ("calendar-ics", "get", {"sysid": "00000000-0000-4000-8000-000000000000"}),
)


@pytest.mark.parametrize("name,method,extra", ROUTES)
def test_anonymous_is_sent_to_login_on_every_page(agenda, name, method, extra):
    from django.test import Client

    url = reverse(f"skeleton_calendar:{name}", kwargs={"organization_id": agenda.a.pk, **extra})
    response = getattr(Client(enforce_csrf_checks=False), method)(url)
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_login"))


def test_member_without_capability_is_not_asked_for_mfa(agenda, login, settings):
    settings.SKELETON_REQUIRE_ADMIN_MFA = True
    client = login(agenda.alice)
    assert client.get(home(agenda.a)).status_code == 200
    assert (
        client.get(reverse("skeleton_calendar:event-new", kwargs={"organization_id": agenda.a.pk})).status_code == 200
    )


def _profile_zone(user, zone):
    from skeleton.accounts.models import UserProfile
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:calendar-profile-zone"):
        profile = UserProfile.objects.get(user=user)
        profile.timezone = zone
        profile.save(update_fields={"timezone"})


def test_times_are_shown_in_the_profile_time_zone(agenda, login):
    noon = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    with actor_tenant(agenda.alice, agenda.a):
        calendar = services.ensure_personal_calendar(agenda.alice)
        services.create_event(
            actor=agenda.alice,
            calendar_id=calendar.pk,
            data={"title": "Meio-dia UTC", "starts_at": noon, "ends_at": noon + timedelta(hours=1)},
        )
    _profile_zone(agenda.alice, "America/Sao_Paulo")
    html = login(agenda.alice).get(home(agenda.a) + "?view=week&date=2026-12-14").content.decode()
    assert "Meio-dia UTC" in html
    assert ">09:00</time>" in html


# --------------------------------------------------------------------------- display zone order (#1079)


def _organization_zone(agenda, zone):
    from skeleton.tenancy.organization_settings import update_settings
    from tests.site_support import BLANK

    with actor_tenant(agenda.admin, agenda.a):
        update_settings(actor=agenda.admin, data={**BLANK, "default_timezone": zone}, expected_revision=0)


def _write_invalid_zone(model, column, **where):
    """A zone written before validation existed: the model and its queryset refuse it now, SQL does not."""
    from django.db import connection

    ((key, value),) = where.items()
    with connection.cursor() as cursor:
        cursor.execute(
            f'UPDATE "{model._meta.db_table}" SET "{column}" = %s, "revision" = "revision" + 1 WHERE "{key}" = %s',
            ["Not/AZone", value],
        )
        assert cursor.rowcount == 1


def _invalid_profile_zone(user):
    from skeleton.accounts.models import UserProfile
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:calendar-profile-zone"):
        _write_invalid_zone(UserProfile, "timezone", user_id=user.pk)


def _noon_event(agenda):
    noon = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    with actor_tenant(agenda.alice, agenda.a):
        calendar = services.ensure_personal_calendar(agenda.alice)
        services.create_event(
            actor=agenda.alice,
            calendar_id=calendar.pk,
            data={"title": "Meio-dia UTC", "starts_at": noon, "ends_at": noon + timedelta(hours=1)},
        )
    return calendar


def _week(agenda, login):
    return login(agenda.alice).get(home(agenda.a) + "?view=week&date=2026-12-14").content.decode()


def test_without_a_profile_zone_times_follow_the_organization(agenda, login, settings):
    settings.SKELETON_DEFAULT_TIMEZONE = "UTC"
    _noon_event(agenda)
    _profile_zone(agenda.alice, "")
    _organization_zone(agenda, "America/Sao_Paulo")
    html = _week(agenda, login)
    assert "Horários no fuso Horário de Brasília." in html
    assert '<time datetime="2026-12-14T09:00:00-03:00">09:00</time>–10:00' in html


def test_the_profile_zone_wins_over_the_organization(agenda, login):
    _noon_event(agenda)
    _profile_zone(agenda.alice, "Asia/Tokyo")
    _organization_zone(agenda, "America/Sao_Paulo")
    html = _week(agenda, login)
    assert "Horários no fuso Asia/Tokyo." in html
    assert ">21:00</time>" in html


def test_without_profile_or_organization_zone_times_follow_the_instance(agenda, login, settings):
    settings.SKELETON_DEFAULT_TIMEZONE = "America/Manaus"
    _noon_event(agenda)
    _profile_zone(agenda.alice, "")
    html = _week(agenda, login)
    assert "Horários no fuso Horário do Amazonas." in html
    assert ">08:00</time>" in html


def test_an_invalid_stored_zone_falls_to_the_next_one(agenda, login, settings):
    from skeleton.tenancy.models import OrganizationSettings

    settings.SKELETON_DEFAULT_TIMEZONE = "America/Manaus"
    _noon_event(agenda)
    _invalid_profile_zone(agenda.alice)
    _organization_zone(agenda, "America/Sao_Paulo")
    assert "Horários no fuso Horário de Brasília." in _week(agenda, login)
    with actor_tenant(agenda.admin, agenda.a):
        _write_invalid_zone(OrganizationSettings, "default_timezone", organization_id=agenda.a.pk)
    html = _week(agenda, login)
    assert "Horários no fuso Horário do Amazonas." in html and ">08:00</time>" in html


def test_the_organization_zone_changes_neither_stored_events_nor_the_ics(agenda, login, settings):
    settings.SKELETON_DEFAULT_TIMEZONE = "UTC"
    calendar = _noon_event(agenda)
    _profile_zone(agenda.alice, "")
    url = reverse("skeleton_calendar:calendar-ics", kwargs={"organization_id": agenda.a.pk, "sysid": calendar.pk})

    def snapshot():
        with actor_tenant(agenda.alice, agenda.a):
            stored = list(Event.objects.filter(calendar=calendar).values_list("starts_at", "tzid"))
        body = login(agenda.alice).get(url).content.decode()
        return stored, [line for line in body.splitlines() if not line.startswith("DTSTAMP")]

    before = snapshot()
    _organization_zone(agenda, "America/Sao_Paulo")
    assert "Horário de Brasília" in _week(agenda, login)
    assert snapshot() == before


def test_event_form_shows_field_errors(agenda, login):
    from skeleton.contrib.calendar.models import Calendar

    client = login(agenda.alice)
    url = reverse("skeleton_calendar:event-new", kwargs={"organization_id": agenda.a.pk})
    client.get(url)
    with actor_tenant(agenda.alice, agenda.a):
        calendar = Calendar.objects.get(owner=agenda.alice, kind="personal")
    response = client.post(
        url,
        {
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            "calendar": str(calendar.pk),
            "title": "Ao contrário",
            "day": "2026-12-14",
            "start": "10:00",
            "end": "09:00",
            "repeat": "none",
        },
    )
    assert response.status_code == 400
    html = response.content.decode()
    assert "O fim precisa ser depois do início." in html
    form = response.context["form"]
    assert form.errors.get("end") == ["O fim precisa ser depois do início."]


def test_too_many_events_answers_400(agenda, login, monkeypatch):
    from skeleton.contrib.calendar import service_support

    with actor_tenant(agenda.alice, agenda.a):
        calendar = services.ensure_personal_calendar(agenda.alice)
        for index in range(3):
            moment = START + timedelta(hours=index)
            services.create_event(
                actor=agenda.alice,
                calendar_id=calendar.pk,
                data={"title": f"E{index}", "starts_at": moment, "ends_at": moment + timedelta(minutes=30)},
            )
    monkeypatch.setattr(service_support, "MAX_OCCURRENCES_PER_CALL", 2)  # Read where occurrences expand (#929).
    response = login(agenda.alice).get(home(agenda.a) + f"?view=week&date={DAY}")
    assert response.status_code == 400
    assert "Há eventos demais neste período" in response.content.decode()


def test_event_form_lists_only_writable_calendars(agenda, login):
    with actor_tenant(agenda.admin, agenda.a):
        Calendar(
            organization_id=agenda.a.pk,
            owner=agenda.admin,
            name="Da diretoria",
            kind="shared",
            visibility="organization",
        ).save()
    response = login(agenda.alice).get(reverse("skeleton_calendar:event-new", kwargs={"organization_id": agenda.a.pk}))
    names = [label for _, label in response.context["form"].fields["calendar"].choices]
    assert "Da diretoria" not in names and names


def test_event_form_groups_fields_and_marks_missing_times_on_their_fields(agenda, login):
    from skeleton.contrib.calendar.models import Calendar

    client = login(agenda.alice)
    url = reverse("skeleton_calendar:event-new", kwargs={"organization_id": agenda.a.pk})
    page = client.get(url).content.decode()
    for legend in ("Evento", "Quando", "Visibilidade"):
        assert f"<legend>{legend}</legend>" in page
    assert 'data-show-when="repeat=daily|weekly|monthly|yearly"' in page
    with actor_tenant(agenda.alice, agenda.a):
        calendar = Calendar.objects.get(owner=agenda.alice, kind="personal")
    response = client.post(
        url,
        {
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            "calendar": str(calendar.pk),
            "title": "Sem horário",
            "day": "2026-12-14",
            "repeat": "none",
        },
    )
    assert response.status_code == 400
    form = response.context["form"]
    assert form.errors.get("start") == ["Informe o horário ou marque Dia inteiro."]
    assert form.errors.get("end") == ["Informe o horário ou marque Dia inteiro."]
    assert not form.non_field_errors()
    assert form["title"].value() == "Sem horário"
