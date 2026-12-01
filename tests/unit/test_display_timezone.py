"""Display time zone order and readable names (#1079), without a database."""

from types import SimpleNamespace

import pytest

from skeleton.common import locale


def person(zone):
    return SimpleNamespace(is_anonymous=False, profile=SimpleNamespace(language="", timezone=zone))


@pytest.mark.parametrize(
    ("profile", "organization", "instance", "expected"),
    [
        ("Asia/Tokyo", "America/Sao_Paulo", "America/Manaus", "Asia/Tokyo"),
        ("", "America/Sao_Paulo", "America/Manaus", "America/Sao_Paulo"),
        ("", None, "America/Manaus", "America/Manaus"),
        ("Not/AZone", "America/Sao_Paulo", "America/Manaus", "America/Sao_Paulo"),
        ("Not/AZone", None, "Not/AZone", "UTC"),
        ("", None, "", "UTC"),
    ],
)
def test_profile_then_organization_then_instance(monkeypatch, settings, profile, organization, instance, expected):
    settings.SKELETON_DEFAULT_TIMEZONE = instance
    # organization_preferences already drops an invalid stored zone (valid_timezone).
    monkeypatch.setattr(locale, "organization_preferences", lambda: (None, organization))
    assert locale.preferences_for(person(profile)).timezone == expected


def test_an_invalid_organization_zone_is_dropped(monkeypatch, settings):
    settings.SKELETON_DEFAULT_TIMEZONE = "America/Manaus"
    monkeypatch.setattr(locale, "_organization_defaults", lambda: ("", "Not/AZone"))
    monkeypatch.setattr("skeleton.common.context.current_context", lambda: SimpleNamespace(organization_id=1))
    assert locale.organization_preferences() == (None, None)
    assert locale.preferences_for(person("")).timezone == "America/Manaus"


@pytest.mark.parametrize(
    ("zone", "label"),
    [
        ("America/Sao_Paulo", "Horário de Brasília"),
        ("America/Recife", "Horário de Brasília"),
        ("America/Manaus", "Horário do Amazonas"),
        ("America/Rio_Branco", "Horário do Acre"),
        ("UTC", "UTC"),
        ("America/New_York", "America/New York"),
        ("Asia/Tokyo", "Asia/Tokyo"),
    ],
)
def test_readable_names(zone, label):
    assert locale.timezone_label(zone) == label


def test_every_curated_name_is_a_valid_zone():
    assert all(locale.valid_timezone(zone) == zone for zone in locale.TIMEZONE_LABELS)
