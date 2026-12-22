"""The fixed routes of the help center and the header's Ajuda button (#1278), with a throwaway center.

The core mounts the URL modules the registered center names at ``/o/<org>/help/`` and ``/help/``
(#1328; ``/platform/help/`` redirects there); here a test module plays the center, owned by the
example app.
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
ACCOUNT_MODULE = "skeleton_test_help_center_account_urls"
PLATFORM_MODULE = "skeleton_test_help_center_platform_urls"
BUTTON = "data-help"


def center_view(request, organization_id=None):
    from skeleton.system.help import effective_help_catalog
    from skeleton.web.help import origin_route

    origin = origin_route(request, effective_help_catalog())
    return HttpResponse(f"central {organization_id or 'conta'} origem={origin}")


def _module(name):
    module = types.ModuleType(name)
    module.urlpatterns = [path("", center_view, name="home")]
    return module


def _reload_urls():
    import skeleton.web.account_help_urls
    import skeleton.web.help_urls
    import skeleton.web.platform.urls
    from config import urls

    importlib.reload(skeleton.web.help_urls)
    importlib.reload(skeleton.web.account_help_urls)
    importlib.reload(skeleton.web.platform.urls)
    importlib.reload(urls)
    clear_url_caches()


@contextmanager
def registered_center(*, account=True, platform=False):
    sys.modules[MODULE] = _module(MODULE)
    sys.modules[ACCOUNT_MODULE] = _module(ACCOUNT_MODULE)
    sys.modules[PLATFORM_MODULE] = _module(PLATFORM_MODULE)
    help_module.unregister_help_center()
    register_help_center(
        HelpCenter(
            "example_notes",
            MODULE,
            platform_urls=PLATFORM_MODULE if platform else "",
            account_urls=ACCOUNT_MODULE if account else "",
        )
    )
    _reload_urls()
    try:
        yield
    finally:
        help_module.unregister_help_center()
        sys.modules.pop(MODULE, None)
        sys.modules.pop(ACCOUNT_MODULE, None)
        sys.modules.pop(PLATFORM_MODULE, None)
        _reload_urls()


@contextmanager
def catalog_with_route(route, *, app_label="example_notes", audience="member"):
    article = HelpArticle(
        key=f"{app_label}/notas",
        app_label=app_label,
        app_name="Anotações",
        slug="notas",
        title="Notas",
        category="geral",
        summary="",
        keywords=(),
        audience=audience,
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


def _refresh(*organizations):
    from django.db import transaction

    from skeleton.system.help_scope import refresh_here
    from skeleton.tenancy.context import system_context

    for organization in organizations:
        with transaction.atomic(), system_context(reason="test:help-scope", organization_id=organization.pk):
            refresh_here()


def test_outside_an_organization_the_center_answers_at_help(scenario, subtests):
    from skeleton.tenancy.context import system_context

    with registered_center(), catalog_with_route("platform:overview"):
        with system_context(reason="test:platform-admin"):
            scenario.admin_b.is_staff = scenario.admin_b.is_superuser = True
            scenario.admin_b.save(update_fields=["is_staff", "is_superuser"])
        _refresh(scenario.a, scenario.b)
        url = reverse("account_help:home")
        admin = login(scenario.admin_b)
        with subtests.test("route and guard"):
            assert url == "/help/"
            assert "central conta" in admin.get(url).content.decode()
            assert Client().get(url).status_code == 302  # Login first.
        with subtests.test("the header of the platform and of the list of organizations"):
            overview = admin.get(reverse("platform:overview")).content.decode()
            assert BUTTON in overview and f'href="{url}?from=platform%3Aoverview"' in overview
            assert BUTTON in admin.get(reverse("web:home")).content.decode()
        with subtests.test("/platform/help/ redirects, keeping from"):
            response = admin.get(reverse("platform:help:home"), {"from": "platform:overview"})
            assert response.status_code == 302 and response["Location"] == f"{url}?from=platform%3Aoverview"
        # In no organization: the center's own articles say how to get into one (#1491).
        outsider = login(scenario.outsider)
        with subtests.test("no organization: the center's own member articles"):
            assert BUTTON in outsider.get(reverse("web:home")).content.decode()
    with registered_center():
        for case in ({"app_label": "other_app"}, {"audience": "organization_admin"}, {"audience": "platform"}):
            with subtests.test("no organization and nothing to read: no button", **case):
                with catalog_with_route("platform:overview", **case):
                    assert BUTTON not in outsider.get(reverse("web:home")).content.decode()
    with registered_center(account=False):
        admin = login(scenario.admin_b)
        assert admin.get("/help/").status_code == 404
        assert admin.get("/platform/help/").status_code == 404
        assert BUTTON not in admin.get(reverse("platform:overview")).content.decode()


def test_a_center_with_only_platform_urls_keeps_its_platform_pages(scenario):
    """A center registered before #1328, with ``platform_urls`` and no ``account_urls``, works as it did."""
    from skeleton.tenancy.context import system_context

    with registered_center(account=False, platform=True):
        with system_context(reason="test:platform-admin"):
            scenario.admin_b.is_staff = scenario.admin_b.is_superuser = True
            scenario.admin_b.save(update_fields=["is_staff", "is_superuser"])
        admin = login(scenario.admin_b)
        assert reverse("platform:help:home") == "/platform/help/"
        assert "central conta" in admin.get("/platform/help/").content.decode()
        assert admin.get("/help/").status_code == 404
        assert login(scenario.member).get("/platform/help/").status_code in (302, 403, 404)
        overview = admin.get(reverse("platform:overview")).content.decode()
        assert BUTTON in overview and 'href="/platform/help/' in overview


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
