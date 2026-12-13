"""The fixed cost of an authenticated page and of the first visit (#1225), on PostgreSQL with the runtime role.

The profile comes with the user in one statement; a person without a profile row still signs in and
browses. The shell preloads the core font only when the active theme does not replace it.
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.templatetags.static import static
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.accounts.backends import SkeletonAuthenticationBackend
from skeleton.common.locale import preferences_for
from skeleton.tenancy.context import system_context
from skeleton.web.color_scheme import profile_scheme
from tests.integration.appearance_support import PASSWORD, acting, member, platform_admin

pytestmark = pytest.mark.usefixtures("skeleton_db")
FONT = "skeleton/web/vendor/ibm-plex-sans-5.3.1/ibm-plex-sans-latin-wght-normal.woff2"
PRELOAD = re.compile(r'<link rel="preload" href="(/static/[^"]+\.woff2)" as="font" type="font/woff2" crossorigin>')


def test_the_profile_comes_with_the_user_in_one_statement():
    user = member("one-statement@example.test")
    with CaptureQueriesContext(connection) as queries:
        found = SkeletonAuthenticationBackend().get_user(user.pk)
        assert found.profile.user_id == user.pk  # Already loaded: no second statement.
    assert len(queries.captured_queries) == 1
    assert '"sk_accounts_userprofile"' in queries.captured_queries[0]["sql"]


def test_a_person_without_a_profile_row_signs_in_and_browses_as_before():
    with system_context(reason="test:no-profile"):
        user = get_user_model()(email="no-profile@example.test")
        user.set_password(PASSWORD)
        user.save()  # Straight to the model: the services always add the profile.
    found = SkeletonAuthenticationBackend().get_user(user.pk)
    assert found is not None and not hasattr(found, "profile")
    assert profile_scheme(found) is None
    assert preferences_for(found).language  # The instance default.
    client = Client()
    client.force_login(user)  # The allauth login adds the profile (ensure_profile): only this skips it.
    response = client.get(reverse("web:home"))
    assert response.status_code == 200 and response.wsgi_request.user.pk == user.pk


@pytest.mark.usefixtures("live_appearance")
def test_the_shell_preloads_the_core_font_unless_the_active_theme_replaces_it(subtests):
    from skeleton.appearance.services import activate_theme, create_theme, current_brand, revision_of

    admin = platform_admin()
    client = Client()
    client.force_login(admin)
    with subtests.test("core theme"):
        response = client.get(reverse("web:profile"))
        [href] = PRELOAD.findall(response.content.decode())
        assert "font-src 'self'" in response["Content-Security-Policy"]  # Same origin: nothing to allow.
        assert href == static(FONT)
    with acting(admin):
        serif = create_theme(actor=admin, data={"name": "Serifa", "font": "serif"})
        activate_theme(actor=admin, theme_id=serif.pk, expected_revision=revision_of(current_brand()))
    with subtests.test("theme with another font"):
        assert PRELOAD.findall(client.get(reverse("web:profile")).content.decode()) == []
        assert PRELOAD.findall(Client().get("/no-such-page/").content.decode()) == []
    with acting(admin):
        activate_theme(actor=admin, builtin="grafite", expected_revision=revision_of(current_brand()))
    with subtests.test("builtin theme keeps the core font"):
        assert len(PRELOAD.findall(client.get(reverse("web:profile")).content.decode())) == 1
