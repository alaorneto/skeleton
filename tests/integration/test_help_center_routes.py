"""The fixed routes of the help center and the header's Ajuda button (#1278), with a throwaway center.

The core mounts the URL modules the registered center names at ``/o/<org>/help/`` and
``/platform/help/``; here a test module plays the center, owned by the example app.
"""

import importlib
import sys
import types
from contextlib import contextmanager

import pytest
from django.http import HttpResponse
from django.test import Client
from django.urls import clear_url_caches, path, reverse

from skeleton.system import help as help_module
from skeleton.system.help import HelpArticle, HelpCatalog, HelpCategory, HelpCenter, register_help_center
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
MODULE = "skeleton_test_help_center_urls"
PLATFORM_MODULE = "skeleton_test_help_center_platform_urls"
BUTTON = "data-help"


def center_view(request, organization_id=None):
    from skeleton.system.help import effective_help_catalog
    from skeleton.web.help import origin_route

    origin = origin_route(request, effective_help_catalog())
    return HttpResponse(f"central {organization_id or 'plataforma'} origem={origin}")


def _module(name):
    module = types.ModuleType(name)
    module.urlpatterns = [path("", center_view, name="home")]
    return module


def _reload_urls():
    import skeleton.web.help_urls
    import skeleton.web.platform.urls
    from config import urls

    importlib.reload(skeleton.web.help_urls)
    importlib.reload(skeleton.web.platform.urls)
    importlib.reload(urls)
    clear_url_caches()


@contextmanager
def registered_center(*, platform=True):
    sys.modules[MODULE] = _module(MODULE)
    sys.modules[PLATFORM_MODULE] = _module(PLATFORM_MODULE)
    help_module.unregister_help_center()
    register_help_center(HelpCenter("example_notes", MODULE, PLATFORM_MODULE if platform else ""))
    _reload_urls()
    try:
        yield
    finally:
        help_module.unregister_help_center()
        sys.modules.pop(MODULE, None)
        sys.modules.pop(PLATFORM_MODULE, None)
        _reload_urls()


@contextmanager
def catalog_with_route(route):
    article = HelpArticle(
        key="example_notes/notas",
        app_label="example_notes",
        app_name="Anotações",
        slug="notas",
        title="Notas",
        category="geral",
        summary="",
        keywords=(),
        audience="member",
        routes=(route,),
        order=1,
        body="# Notas\n",
    )
    help_module._CACHE.update(catalog=HelpCatalog((HelpCategory("geral", "Geral", 1),), (article,)), problems={})
    try:
        yield
    finally:
        help_module.forget()


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="help-center")


def login(user):
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": FIXTURE_PASSWORD}).status_code == 302
    return client


def test_without_a_center_there_is_no_route_and_no_button(scenario):
    help_module.unregister_help_center()
    _reload_urls()
    client = login(scenario.member)
    assert client.get(f"/o/{scenario.a.pk}/help/").status_code == 404
    home = client.get(reverse("web:home"))
    assert BUTTON not in home.content.decode()


def test_the_center_answers_where_its_app_is_effective(scenario, subtests):
    with registered_center(), catalog_with_route("web:catalog"):
        client = login(scenario.member)
        url = reverse("help:home", kwargs={"organization_id": scenario.a.pk})
        with subtests.test("route and guard"):
            assert url == f"/o/{scenario.a.pk}/help/"
            response = client.get(url)
            assert response.status_code == 200 and f"central {scenario.a.pk}" in response.content.decode()
        with subtests.test("the header shows Ajuda between Tarefas and the account"):
            content = client.get(reverse("web:catalog", kwargs={"organization_id": scenario.a.pk})).content.decode()
            assert BUTTON in content
            assert content.index("data-flow-tasks") < content.index(BUTTON) < content.index("user-menu-button")
            # The catalog explains this page: the button carries its route name, never an address.
            assert f'href="{url}?from=web%3Acatalog"' in content
        with subtests.test("a known origin is kept; an address or unknown route is dropped"):
            assert "origem=web:catalog" in client.get(url, {"from": "web:catalog"}).content.decode()
            for origin in ("https://evil.test/", "//evil.test", "web:home", "../x"):
                assert "origem= " not in (body := client.get(url, {"from": origin}).content.decode())
                assert body.endswith("origem=")
        with subtests.test("disabled app: no route and no button"), scenario.application_disabled():
            assert client.get(url).status_code == 404
            home = client.get(reverse("web:catalog", kwargs={"organization_id": scenario.a.pk}))
            assert BUTTON not in home.content.decode()
        with subtests.test("outsider: no tenant context, 404"):
            outsider = login(scenario.outsider)
            assert outsider.get(url).status_code == 404


def test_the_platform_center_is_only_for_platform_roles(scenario, subtests):
    from skeleton.tenancy.context import system_context

    with registered_center():
        with system_context(reason="test:platform-admin"):
            scenario.admin_b.is_staff = scenario.admin_b.is_superuser = True
            scenario.admin_b.save(update_fields=["is_staff", "is_superuser"])
        url = reverse("platform:help:home")
        with subtests.test("platform administrator"):
            admin = login(scenario.admin_b)
            assert url == "/platform/help/"
            assert "central plataforma" in admin.get(url).content.decode()
            overview = admin.get(reverse("platform:overview")).content.decode()
            assert BUTTON in overview and f'href="{url}"' in overview
        with subtests.test("organization member: refused"):
            assert login(scenario.member).get(url).status_code == 403
    with registered_center(platform=False):
        admin = login(scenario.admin_b)
        assert admin.get("/platform/help/").status_code == 404
        assert BUTTON not in admin.get(reverse("platform:overview")).content.decode()


def test_a_second_center_is_refused_and_reported():
    from skeleton.system.help import help_center, help_center_problems

    help_module.unregister_help_center()
    try:
        first = register_help_center(HelpCenter("example_notes", "examples.notes.urls"))
        assert register_help_center(HelpCenter("other_app", "other.urls")) is first
        assert help_center() is first
        assert any("already registered" in problem for problem in help_center_problems())
        help_module.unregister_help_center()
        register_help_center(HelpCenter("example_notes", "skeleton.web.urls"))
        assert any("not a module of the owner app" in problem for problem in help_center_problems())
        help_module.unregister_help_center()
        register_help_center(HelpCenter("missing_app", "missing_app.urls"))
        assert any("not an installed app" in problem for problem in help_center_problems())
    finally:
        help_module.unregister_help_center()
