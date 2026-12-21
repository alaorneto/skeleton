"""From the "contract" button of a public page to the signup with the package marked (#1474)."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import reverse

from tests.integration.test_signup_packages import clean_rate_limit, packages, person  # noqa: F401
from tests.landing_support import register_landing_app, unregister_landing_app

pytestmark = [pytest.mark.usefixtures("skeleton_db", "live_home_page"), pytest.mark.needs_example_app]
START = "/organizations/new/start/"
SIGNUP = "/organizations/new/"
KEY = "organization_signup_choice"
PASSWORD = "Fixture-only-password-2026!"  # noqa: S105


def signed_in(user):
    client = Client()
    client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD})
    return client


def test_the_choice_reaches_the_signup_and_marks_the_form(packages):  # noqa: F811
    client = signed_in(person("start-in@example.test"))
    response = client.get(START, {"bundle": "essencial", "addons": ["relatorios", "interno", "<x>"]})
    assert response.status_code == 302 and response["Location"] == SIGNUP
    assert client.session[KEY] == {"bundle": "essencial", "addons": ["relatorios"]}  # Only what is offered.
    form = client.get(SIGNUP).context["form"]
    assert form.initial["bundle"] == "essencial" and form.initial["addons"] == ["relatorios"]
    html = client.get(SIGNUP).content.decode()
    marked = html.split('value="relatorios"')[1].split(">")[0]
    assert "checked" in marked


def test_who_has_no_account_goes_through_it_and_comes_back(packages, settings):  # noqa: F811
    settings.SKELETON_PUBLIC_SIGNUP = True
    anonymous = Client()
    response = anonymous.get(START, {"bundle": "essencial"})
    target = urlsplit(response["Location"])
    assert target.path in (reverse("account_signup"), reverse("account_login"))
    assert parse_qs(target.query)["next"] == [SIGNUP]
    # The session survives the login, so the root also leads to the signup, only until it is seen.
    user = person("start-out@example.test")
    anonymous.post(reverse("account_login"), {"login": user.email, "password": PASSWORD})
    assert anonymous.session[KEY]["bundle"] == "essencial"
    assert anonymous.get("/")["Location"] == SIGNUP
    assert anonymous.get(SIGNUP).status_code == 200
    assert anonymous.get("/").status_code == 200


def test_the_choice_leaves_the_session_with_the_organization(packages):  # noqa: F811
    client = signed_in(person("start-create@example.test"))
    client.get(START, {"bundle": "essencial", "addons": "relatorios"})
    client.get(SIGNUP)
    assert KEY in client.session
    data = {"name": "Início", "slug": "start-create", "bundle": "essencial", "addons": ["relatorios"]}
    refused = client.post(SIGNUP, {**data, "action": "create"})
    assert refused.status_code == 400 and KEY in client.session  # Nothing was created: the choice stays.
    created = client.post(SIGNUP, {**data, "accept_terms": "on", "action": "create"})
    assert created.status_code == 302 and KEY not in client.session


def test_nothing_is_offered_while_the_signup_is_off(packages, settings):  # noqa: F811
    settings.SKELETON_ORGANIZATION_SIGNUP_ENABLED = False
    assert Client().get(START, {"bundle": "essencial"}).status_code == 404


def test_the_start_only_reads(packages):  # noqa: F811
    assert Client().post(START, {"bundle": "essencial"}).status_code == 405
    client = Client()
    client.get(START, {"bundle": "essencial"})
    client.get(START, {"bundle": "nada"})
    assert KEY not in client.session  # A new click replaces the old choice, even by none.


def test_the_landing_page_shows_the_prices_of_the_catalog(packages, tmp_path):  # noqa: F811
    from skeleton.appearance.pages import save_home_page
    from skeleton.tenancy.signup_offers import reset_offers_cache
    from tests.integration.appearance_support import acting, platform_admin

    admin = platform_admin()
    register_landing_app(tmp_path)
    try:
        values = {"main": "essencial", "extra": "relatorios"}
        blocks = [{"type": "plans", "heading": "Preços", "addons": True}]
        page = {"version": 1, "blocks": blocks, "landing": {"key": "app:landing_demo:aurora", "values": values}}
        with acting(admin):
            state = save_home_page(actor=admin, document=page, published=True, expected_revision=0)
        html = Client().get("/").content.decode()
        assert f'class="buy" href="{START}?bundle=essencial&addons=relatorios"' in html.replace("&amp;", "&")
        assert "99,00" in html and 'class="talk"' not in html
        with acting(admin):
            page.pop("landing")
            save_home_page(actor=admin, document=page, published=True, expected_revision=state.revision)
        html = Client().get("/").content.decode()
        assert "Preços" in html and "99,00" in html and "30,00" in html
        assert f'href="{START}?bundle=essencial"' in html and "interno" not in html
    finally:
        unregister_landing_app()
        reset_offers_cache()
