"""The profile's time zone list (#1167): drawn in Python from the zones read once, still validated."""

import re

import pytest

from skeleton.accounts.models import UserProfile
from skeleton.common.timezones import time_zones
from skeleton.tenancy.context import system_context
from tests.integration.appearance_support import login, member

pytestmark = pytest.mark.usefixtures("skeleton_db")


def form(client, user, zone):
    with system_context(reason="test:profile-zone"):
        profile_revision = UserProfile.objects.get(user=user).revision
    return {
        "first_name": "",
        "last_name": "",
        "display_name": "",
        "timezone": zone,
        "language": "",
        "color_scheme": "",
        "user_revision": type(user).objects.get(pk=user.pk).revision,
        "profile_revision": profile_revision,
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }


def saved_zone(user):
    with system_context(reason="test:profile-zone"):
        return UserProfile.objects.get(user=user).timezone


def test_the_profile_lists_every_zone_and_saves_only_a_known_one(subtests):
    user = member("profile-zone@example.test")
    client = login(user.email)
    html = client.get("/profile/").content.decode()
    select = re.search(r'<select name="timezone".*?</select>', html, re.S).group(0)
    with subtests.test("every zone, in order, after the default"):
        values = re.findall(r'<option value="([^"]*)"', select)
        assert values == ["", *time_zones()]
        assert "data-combobox" in select
    with subtests.test("an unknown zone is refused and nothing changes"):
        response = client.post("/profile/", form(client, user, "Mars/Olympus"))
        assert response.status_code == 400 and saved_zone(user) == ""
        assert "Mars/Olympus" not in re.findall(r"<option value=\"([^\"]*)\"", response.content.decode())
    with subtests.test("a known zone is saved and shown selected"):
        response = client.post("/profile/", form(client, user, "America/Sao_Paulo"))
        assert response.status_code == 302, response.content.decode()[:500]
        assert saved_zone(user) == "America/Sao_Paulo"
        html = client.get("/profile/").content.decode()
        assert '<option value="America/Sao_Paulo" selected>America/Sao_Paulo</option>' in html
