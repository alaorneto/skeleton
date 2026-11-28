"""F3 (#890): calendar name control chars + ICS vText escaping, BYSETPOS bounds, extreme ?date,
and all-day recurring event windows across time zones and DST.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError

from skeleton.contrib.calendar import ics, recurrence, services
from skeleton.contrib.calendar.models import Calendar
from skeleton.contrib.calendar.service_api import CalendarService
from skeleton.service_api import InvalidInput
from tools.security_fixtures import actor_tenant


def test_calendar_name_rejects_control_characters_and_ics_escapes_specials(agenda):
    with actor_tenant(agenda.admin, agenda.a):
        bad = Calendar(
            organization_id=agenda.a.pk,
            owner=agenda.admin,
            name="A\nB",
            kind=Calendar.Kind.SHARED,
            visibility=Calendar.Visibility.ORGANIZATION,
        )
        with pytest.raises(ValidationError) as err:
            bad.save()
        assert "name" in err.value.error_dict

        with pytest.raises(InvalidInput):
            CalendarService().create_shared_calendar(
                actor=agenda.admin,
                name="Equipe\r\nSul",
                owner_user_id=agenda.admin.pk,
                timezone="UTC",
                idempotency_key="f3-bad-name",
            )

    raw = ics.calendar_bytes(r"Time, A; B\C", []).decode("utf-8")
    assert r"X-WR-CALNAME:Time\, A\; B\\C" in raw


def test_bysetpos_out_of_range_rejected_with_validation_error(agenda):
    with pytest.raises(ValidationError):
        recurrence.validate_rule("FREQ=MONTHLY;BYDAY=MO;BYSETPOS=400;COUNT=5")
    with pytest.raises(ValidationError):
        recurrence.validate_rule("FREQ=YEARLY;BYDAY=MO;BYSETPOS=-367;COUNT=5")
    assert recurrence.validate_rule("FREQ=YEARLY;BYDAY=MO;BYSETPOS=366;COUNT=2") == (
        "FREQ=YEARLY;BYDAY=MO;BYSETPOS=366;COUNT=2"
    )

    with actor_tenant(agenda.alice, agenda.a):
        cal = services.ensure_personal_calendar(agenda.alice)
        with pytest.raises(InvalidInput):
            CalendarService().create_event(
                actor=agenda.alice,
                calendar_id=cal.pk,
                data={
                    "title": "Regra invalida",
                    "starts_at": datetime(2027, 6, 1, 9, 0, tzinfo=UTC),
                    "ends_at": datetime(2027, 6, 1, 10, 0, tzinfo=UTC),
                    "rrule": "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=400;COUNT=5",
                },
            )


def test_my_agenda_rejects_extreme_date_with_400(agenda, login):
    client = login(agenda.alice)
    resp = client.get("/me/apps/skeleton_calendar/?date=9999-12-25")
    assert resp.status_code == 400
    bad = client.get("/me/apps/skeleton_calendar/?date=not-a-date")
    assert bad.status_code == 400


def test_all_day_recurring_window_across_timezones_and_dst(agenda, subtests):
    # Test Asia/Tokyo (UTC+9), America/Sao_Paulo (UTC-3), and America/New_York across DST spring-forward (2027-03-14).
    cases = [
        ("tokyo-midnight", "Asia/Tokyo", date(2027, 6, 1), date(2027, 6, 5), 1),
        ("sao-paulo-midnight", "America/Sao_Paulo", date(2027, 6, 1), date(2027, 6, 5), 1),
        ("ny-dst-spring", "America/New_York", date(2027, 3, 10), date(2027, 3, 14), 1),
        ("tokyo-evening-utc-slice", "Asia/Tokyo", date(2027, 6, 1), date(2027, 6, 5), 0),
    ]
    with actor_tenant(agenda.alice, agenda.a):
        cal = services.ensure_personal_calendar(agenda.alice)
        for label, tz_name, start_day, query_day, span_days in cases:
            with subtests.test(case=label):
                event = services.create_event(
                    actor=agenda.alice,
                    calendar_id=cal.pk,
                    data={
                        "title": f"AllDay {label}",
                        "all_day": True,
                        "start_date": start_day,
                        "end_date": start_day + timedelta(days=1),
                        "tzid": tz_name,
                        "rrule": "FREQ=DAILY;COUNT=10",
                    },
                )
                zone = ZoneInfo(tz_name)
                if span_days:
                    win_start = datetime.combine(query_day, time(), tzinfo=zone)
                    win_end = datetime.combine(query_day + timedelta(days=span_days), time(), tzinfo=zone)
                else:
                    # 16:00Z..23:00Z on query_day (01:00..08:00 next day in Tokyo): overlaps query_day UTC midnight..+24h.
                    win_start = datetime.combine(query_day, time(16, 0), tzinfo=UTC)
                    win_end = datetime.combine(query_day, time(23, 0), tzinfo=UTC)
                expanded = recurrence.expand(event, win_start, win_end)
                dates = {occ.start_date for occ in expanded.occurrences}
                assert query_day in dates
