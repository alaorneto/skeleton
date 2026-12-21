"""The landing page of an organization on its own address (#1472): only the offered ones, only its values."""

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests.landing_support import APP_ID, files, manifest, register_landing_app, unregister_landing_app
from tests.site_support import enable_site, host_of, sites  # noqa: F401
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "app:landing_demo:aurora"
PLATFORM_ONLY = "app:landing_demo:so-plataforma"


@pytest.fixture
def scenario(sites, tmp_path):  # noqa: F811
    from examples.notes.models import Note

    only = manifest(id=f"{APP_ID}.landing.so-plataforma", scopes=["platform"], name="Da plataforma")
    pages = {
        "aurora": files(manifest_value=manifest(id=f"{APP_ID}.landing.aurora")),
        "so-plataforma": files(manifest_value=only),
    }
    register_landing_app(tmp_path / "app", pages=pages)
    scenario = build_service_scenario(Note, slug="landing-page")
    enable_site(scenario, scenario.a, display_name="Acme Pública")
    enable_site(scenario, scenario.b, display_name="Beta Pública")
    yield scenario
    unregister_landing_app()


def save(scenario, organization, landing, *, published=True, revision=0, slot="public"):
    from skeleton.tenancy.pages import save_organization_page

    admin = scenario.admin_a if organization.pk == scenario.a.pk else scenario.admin_b
    page = {"version": 1, "blocks": [], "landing": landing}
    with acting_as(admin, organization) as actor:
        return save_organization_page(
            actor=actor, slot=slot, document=page, published=published, expected_revision=revision
        )


def test_each_address_shows_its_own_page(scenario):
    save(scenario, scenario.a, {"key": KEY, "values": {"headline": "Título da Acme"}})
    save(scenario, scenario.b, {"key": KEY, "values": {"headline": "Título da Beta"}})
    for organization, own, other in (
        (scenario.a, "Título da Acme", "Título da Beta"),
        (scenario.b, "Título da Beta", "Título da Acme"),
    ):
        host = host_of(organization)
        response = Client(HTTP_HOST=host).get("/")
        html = response.content.decode()
        assert response.status_code == 200 and own in html and other not in html
        assert "sandbox" in response["Content-Security-Policy"] and host in response["Content-Security-Policy"]
        assert 'class="buy"' not in html  # The signup of the platform is never offered on this address.
        css = html.split('<link rel="stylesheet" href="')[1].split('"')[0]
        assert Client(HTTP_HOST=host).get(css).status_code == 200


def test_a_draft_and_a_page_of_the_platform_are_refused(scenario, subtests):
    with subtests.test("draft"):
        save(scenario, scenario.a, {"key": KEY, "values": {}}, published=False)
        assert Client(HTTP_HOST=host_of(scenario.a)).get("/").status_code == 302
    for landing in ({"key": PLATFORM_ONLY, "values": {}}, {"key": "package:org.example.nada", "values": {}}):
        with subtests.test(landing=landing["key"]), pytest.raises(ValidationError):
            save(scenario, scenario.b, landing)
    with subtests.test("the internal home has no landing page"), pytest.raises(ValidationError):
        save(scenario, scenario.b, {"key": KEY, "values": {}}, slot="home")


def test_the_administrator_chooses_only_among_the_offered(scenario):
    client = login(scenario.admin_a, password=FIXTURE_PASSWORD)
    editor = reverse("web:organization-page-public", args=[scenario.a.pk])
    html = client.get(editor).content.decode()
    assert KEY in html and PLATFORM_ONLY not in html
    data = {"revision": 0, "key": KEY, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    assert client.post(f"{editor}landing/", data).status_code == 302
    assert "value_headline" in client.get(f"{editor}landing/fields/").content.decode()
    preview = client.get(f"{editor}preview/")
    assert preview.status_code == 200 and "sandbox" in preview["Content-Security-Policy"]
    for person in (scenario.member, scenario.admin_b):  # A member who does not manage, and another tenant.
        other = login(person, password=FIXTURE_PASSWORD)
        assert other.get(editor).status_code == 404 and other.get(f"{editor}landing/fields/").status_code == 404
        data = {"revision": 1, "key": "", "csrfmiddlewaretoken": other.cookies["csrftoken"].value}
        assert other.post(f"{editor}landing/", data).status_code == 404
    assert "value_headline" in client.get(f"{editor}landing/fields/").content.decode()
