"""Application groups share authorization with their executable routes."""

import re
import sys
import types
from dataclasses import replace
from importlib import import_module

import pytest
from django.conf import settings
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import include, path, resolve, reverse
from django.urls.resolvers import URLResolver
from rest_framework.response import Response

from skeleton.accounts.services import bootstrap_identity
from skeleton.api.views import TenantAPI
from skeleton.system import app_registry, presentation
from skeleton.system.applications import application_state, configure_application
from skeleton.system.presentation import AdministrationSpec, AdminScreenSpec, AdminSectionSpec
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.testing.applications import activation_revision

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PASSWORD = "Application-administration-Password!54"


@pytest.fixture
def actor():
    user, organization = bootstrap_identity(
        email="administration@example.test", organization="administration", name="Administration", password=PASSWORD
    )
    with system_context(reason="test:organization-only-administrator"):
        user.is_staff = user.is_superuser = False
        user.save(update_fields=["is_staff", "is_superuser"])
    client = Client(enforce_csrf_checks=True)
    client.get(reverse("account_login"))
    assert (
        client.post(
            reverse("account_login"),
            {"login": user.email, "password": PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
        ).status_code
        == 302
    )
    user.refresh_from_db()
    return user, organization, client


@pytest.fixture
def app_screens(monkeypatch):
    original = app_registry.get_app("example_notes")
    metadata = AdministrationSpec(
        configuration_sections=(AdminSectionSpec("general", "General configuration"),),
        sections=(AdminSectionSpec("parameters", "Parameters"),),
        screens=(
            AdminScreenSpec(
                "configuration",
                "parameters",
                "Application configuration",
                "organization",
                "configuration",
                organization_admin_only=True,
            ),
            AdminScreenSpec(
                "platform", "parameters", "Platform screen", "platform", "custom", handler_id="test_handler"
            ),
        ),
    )
    fields = tuple(
        replace(field, label="Tenant heading", help_text="Displayed in tenant notes", section_id="general")
        for field in original.configuration_fields
    )
    changed = replace(original, administration=metadata, configuration_fields=fields)
    monkeypatch.setitem(app_registry._manifests, original.app_label, changed)
    return changed


@pytest.fixture
def member_actor(actor):
    from skeleton.access.models import MemberRole, Role, TablePermission
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    owner, organization, _ = actor
    member, _ = bootstrap_identity(
        email="administration-member@example.test",
        organization="administration-member",
        name="Member organization",
        password=PASSWORD,
    )
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:admin-screen-member"):
        membership = Membership.objects.create(organization=organization, user=member)
        role = Role.objects.get(code="member")
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
        TablePermission.objects.create(
            organization=organization,
            role=role,
            table=TableDefinition.objects.get(model_label="example_notes.note"),
            action="read",
        )
    client = Client()
    assert client.post(reverse("account_login"), {"login": member.email, "password": PASSWORD}).status_code == 302
    return member, client


def platform(user):
    with system_context(reason="test:administration-platform"):
        user.refresh_from_db()
        user.is_staff = user.is_superuser = True
        user.save(update_fields=["is_staff", "is_superuser"])


def test_notes_parameter_pages_do_not_offer_business_shortcuts(actor):
    _, organization, client = actor
    values = {"organization_id": organization.pk, "app_label": "example_notes"}
    business_url = reverse("example_notes:home", kwargs={"organization_id": organization.pk})
    records_url = reverse("web:records", kwargs={"organization_id": organization.pk, "table_key": "example_notes.note"})
    for name in ("application-admin", "application-configuration"):
        response = client.get(reverse(name, kwargs=values))
        assert response.status_code == 200
        assert response.context["parameter_panel"] is True
        links = re.findall(r'href="([^"]+)"', response.content.decode())
        assert business_url not in links
        assert records_url not in links
    group = client.get(reverse("application-admin", kwargs=values))
    assert [screen["id"] for section in group.context["sections"] for screen in section["screens"]] == ["configuration"]
    assert client.get(records_url).status_code == 200


def test_disabled_app_retains_parameters_but_blocks_business_routes(actor, app_screens):
    user, organization, client = actor
    with tenant_context(organization_id=organization.pk, actor=user, source="test:disable-admin-app"):
        configure_application(
            "example_notes",
            user=user,
            enabled=False,
            configuration={"heading": "Saved heading"},
            revision=activation_revision("example_notes"),
        )
    base = f"/o/{organization.pk}/apps/example_notes/"
    group = client.get(base + "admin/")
    assert group.status_code == 200
    assert [[screen["id"] for screen in section["screens"]] for section in group.context["sections"]] == [
        ["configuration"]
    ]
    assert "models" not in group.context
    assert not any(
        url.startswith(f"/o/{organization.pk}/tables/") for url in re.findall(r'href="([^"]+)"', group.content.decode())
    )
    assert client.get(base + "admin/screens/records/").status_code == 404
    assert client.get(base).status_code == 403
    assert client.get(base + "admin/screens/configuration/").url == base + "configuration/"
    configuration = client.get(base + "configuration/")
    assert configuration.status_code == 200
    form = configuration.context["form"]
    assert form["heading"].value() == "Saved heading"
    assert form.fields["heading"].label == "Tenant heading"
    assert form.fields["heading"].help_text == "Displayed in tenant notes"
    # example_notes declares the secret provider_token (#1202): its section follows the configuration.
    assert [section["id"] for section in configuration.context["sections"]] == [
        "application-activation",
        "general",
        "application-secrets",
    ]
    with tenant_context(organization_id=organization.pk, actor=user, source="test:read-saved-revision"):
        saved_revision = activation_revision("example_notes")
    assert (
        client.post(
            base + "configuration/",
            {
                "enabled": "on",
                "revision": str(saved_revision),
                "heading": "Saved heading",
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            },
        ).status_code
        == 302
    )
    assert client.get(base + "admin/screens/records/").status_code == 404
    assert client.get(base).status_code == 200
    assert client.get(f"/o/{organization.pk}/tables/example_notes.note/").status_code == 200


def test_configuration_post_keeps_compare_and_swap_and_csrf(actor, app_screens):
    user, organization, client = actor
    url = f"/o/{organization.pk}/apps/example_notes/configuration/"
    assert client.post(url, {"enabled": "on", "revision": "0", "heading": "CSRF missing"}).status_code == 403
    client.get(url)
    with tenant_context(organization_id=organization.pk, actor=user, source="test:read-revision"):
        current = activation_revision("example_notes")
    values = {
        "enabled": "on",
        "revision": str(current),
        "heading": "First",
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }
    assert client.post(url, values).status_code == 302
    assert client.post(url, {**values, "heading": "Stale"}).status_code == 409
    with tenant_context(organization_id=organization.pk, actor=user, source="test:read-admin-config"):
        assert application_state("example_notes")["configuration"]["heading"] == "First"


def test_platform_apps_are_unique_and_removed_with_registry(actor, app_screens, monkeypatch):
    user, organization, client = actor
    platform(user)
    index = client.get(reverse("platform:apps"))
    assert index.status_code == 200
    assert [app["app_id"] for app in index.context["applications"]].count(app_screens.app_id) == 1
    assert app_registry.get_app("example_notes").label.encode() in index.content
    group = client.get(reverse("platform:app", kwargs={"app_label": app_screens.app_label}))
    assert group.status_code == 200
    assert "models" not in group.context
    assert [screen.id for screen in group.context["tenant_screens"]] == ["configuration"]
    links = re.findall(r'href="([^"]+)"', group.content.decode())
    assert not any("/tables/" in url for url in links)
    # The header switcher lists the user's own memberships; the page body never routes into tenants.
    main = re.search(r"<main.*?</main>", group.content.decode(), re.S).group()
    assert not any(url.startswith("/o/") for url in re.findall(r'href="([^"]+)"', main))
    monkeypatch.delitem(app_registry._manifests, "example_notes")
    assert client.get("/platform/apps/example_notes/").status_code == 404
    assert client.get("/platform/apps/example_notes/screens/platform/").status_code == 404
    assert client.get(f"/o/{organization.pk}/apps/example_notes/").status_code == 404
    refreshed = client.get(reverse("platform:apps"))
    assert not any(app["app_id"] == app_screens.app_id for app in refreshed.context["applications"])


def test_table_read_permission_does_not_grant_parameter_panel(actor, app_screens, member_actor):
    _, organization, _ = actor
    _, client = member_actor
    base = f"/o/{organization.pk}/apps/example_notes/"
    # The parameter panel exists only for apps.manage: a member gets 404 (#24).
    assert client.get(base + "admin/").status_code == 404
    assert client.get(base + "admin/screens/configuration/").status_code == 404
    assert client.get(base + "configuration/").status_code == 404
    assert client.get(f"/o/{organization.pk}/apps/").status_code == 404
    assert client.get(f"/api/v1/o/{organization.pk}/apps/").status_code == 404
    assert client.get(f"/api/v1/o/{organization.pk}/apps/example_notes/configuration/").status_code == 404
    assert client.get(base).status_code == 200
    assert client.get(f"/o/{organization.pk}/catalog/").status_code == 200
    assert client.get(f"/o/{organization.pk}/tables/example_notes.note/").status_code == 200


def test_custom_parameter_wrapper_guards_direct_route_without_activation_gate(
    actor, app_screens, member_actor, monkeypatch
):
    from django.core.exceptions import PermissionDenied
    from django.test import RequestFactory

    from skeleton.system.administration import screen_sections
    from skeleton.web.app_routing import guard_application_urls
    from skeleton.web.applications import application_configuration

    user, organization, client = actor
    member, member_client = member_actor
    parameter = AdminScreenSpec(
        "custom",
        "parameters",
        "Custom parameters",
        "organization",
        "custom",
        url_name="example_notes:parameters",
        organization_admin_only=True,
    )
    manifest = replace(
        app_screens,
        administration=replace(app_screens.administration, screens=(*app_screens.administration.screens, parameter)),
    )
    monkeypatch.setitem(app_registry._manifests, manifest.app_label, manifest)
    original = path("parameters/", application_configuration, {"app_label": manifest.app_label}, name="parameters")
    guarded = guard_application_urls([original], manifest)
    routes = (path("", include((guarded, manifest.app_label), namespace=manifest.app_label)),)
    request = RequestFactory().get("/parameters/")
    request.resolver_match = resolve("/parameters/", urlconf=routes)
    request.user, request.session = user, client.session
    with tenant_context(organization_id=organization.pk, actor=user, source="test:disabled-custom-parameters"):
        configure_application(
            manifest.app_label,
            user=user,
            enabled=False,
            configuration={"heading": "Saved"},
            revision=activation_revision(manifest.app_label),
        )
        sections = screen_sections(manifest, user=user, scope="organization")
        assert [screen["id"] for screen in sections[0]["screens"]] == ["configuration", "custom"]
        response = request.resolver_match.func(
            request, organization_id=organization.pk, **request.resolver_match.kwargs
        )
        assert response.status_code == 200
        assert original.callback is application_configuration
    request.user, request.session = member, member_client.session
    with tenant_context(organization_id=organization.pk, actor=member, source="test:custom-parameters-member"):
        assert screen_sections(manifest, user=member, scope="organization") == []
        with pytest.raises(PermissionDenied):
            request.resolver_match.func(request, organization_id=organization.pk, **request.resolver_match.kwargs)
    assert client.get(f"/o/{organization.pk}/apps/example_notes/").status_code == 403


def test_platform_app_page_never_routes_into_tenants(actor, app_screens):
    user, organization, client = actor
    _, foreign = bootstrap_identity(
        email="foreign-administration@example.test",
        organization="foreign-administration",
        name="Foreign administration",
        password=PASSWORD,
    )
    platform(user)
    page = client.get(reverse("platform:app", kwargs={"app_label": "example_notes"}))
    assert page.status_code == 200
    main = re.search(r"<main.*?</main>", page.content.decode(), re.S).group()
    assert str(organization.pk) not in main
    assert str(foreign.pk).encode() not in page.content
    # The former "configuration per organization" selector is gone; tenants configure apps themselves.
    assert client.get("/admin/system/apps/example_notes/organizations/").status_code == 404
    assert client.get(f"/o/{foreign.pk}/apps/example_notes/admin/").status_code == 404
    assert client.get(f"/o/{foreign.pk}/apps/example_notes/configuration/").status_code == 404


def test_documentation_is_escaped_and_not_client_selected(actor, app_screens, tmp_path, monkeypatch):
    user, _, client = actor
    platform(user)
    (tmp_path / "spec.md").write_text('<script>alert("package")</script>', encoding="utf-8")
    (tmp_path / "adr.md").write_text("Decision", encoding="utf-8")
    monkeypatch.setitem(
        app_registry._manifests, "example_notes", replace(app_screens, documentation_root=str(tmp_path))
    )
    response = client.get("/platform/apps/example_notes/documentation/", {"path": "/etc/passwd"})
    assert response.status_code == 200
    assert b"&lt;script&gt;" in response.content and b"<script>alert(" not in response.content
    assert b"root:x:" not in response.content
    assert b"service-api.md" not in response.content
    (tmp_path / "service-api.md").write_text("## Serviços\n<b>NoteService</b>", encoding="utf-8")
    response = client.get("/platform/apps/example_notes/documentation/")
    assert b"service-api.md" in response.content and b"&lt;b&gt;NoteService" in response.content


def test_platform_handler_has_platform_guard_mfa_csrf_and_sensitive_reauth(actor, app_screens, monkeypatch):
    from django.apps import apps

    user, _, client = actor
    invoked = []

    def handler(request):
        invoked.append(request.method)
        return HttpResponse("Owned handler")

    handler.__module__ = apps.get_app_config("example_notes").name + ".admin_handlers"
    monkeypatch.setattr(presentation, "_handlers", dict(presentation._handlers))
    presentation.register_admin_handler("example_notes", "test_handler", handler)
    url = "/platform/apps/example_notes/screens/platform/"
    assert client.get(url).status_code == 403
    platform(user)
    with override_settings(SKELETON_REQUIRE_ADMIN_MFA=True):
        assert client.get(url).status_code == 302
    assert invoked == []
    assert client.get(url).content == b"Owned handler"
    assert client.post(url).status_code == 403
    sensitive = replace(app_screens.administration.screens[-1], sensitive=True)
    monkeypatch.setitem(
        app_registry._manifests,
        "example_notes",
        replace(
            app_screens,
            administration=replace(
                app_screens.administration, screens=(*app_screens.administration.screens[:-1], sensitive)
            ),
        ),
    )
    with override_settings(ACCOUNT_REAUTHENTICATION_TIMEOUT=0):
        assert client.get(url).status_code == 302
    assert invoked == ["GET"]


def test_removed_screen_dispatch_returns_not_found(actor, app_screens):
    _, organization, client = actor
    assert client.get(f"/o/{organization.pk}/apps/example_notes/admin/screens/removed/").status_code == 404
    assert (
        client.post(
            f"/o/{organization.pk}/apps/example_notes/admin/screens/configuration/",
            {
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            },
        ).status_code
        == 405
    )


def test_api_namespace_wrapper_uses_owning_app_activation(actor, app_screens, monkeypatch):
    from django.core.exceptions import PermissionDenied
    from django.http import Http404
    from django.test import RequestFactory

    from examples.notes.views import SummaryView
    from skeleton.web.app_routing import guard_application_urls

    user, organization, _ = actor
    summary = SummaryView.as_view()
    original = path("summary/", summary, name="summary")
    guarded = guard_application_urls([original], app_screens)
    routes = (path("", include((guarded, "example_notes_api"), namespace="example_notes_api")),)
    request = RequestFactory().get("/summary/")
    request.user = user
    request.resolver_match = resolve("/summary/", urlconf=routes)
    with tenant_context(organization_id=organization.pk, actor=user, source="test:api-wrapper"):
        response = request.resolver_match.func(request, organization_id=organization.pk)
        assert response.status_code == 200
        assert response.data["count"] == 0
        assert original.callback is summary
        configure_application(
            "example_notes", user=user, enabled=False, configuration={}, revision=activation_revision("example_notes")
        )
        with pytest.raises(PermissionDenied):
            request.resolver_match.func(request, organization_id=organization.pk)
        monkeypatch.delitem(app_registry._manifests, "example_notes")
        with pytest.raises(Http404):
            request.resolver_match.func(request, organization_id=organization.pk)


class BareAPI(TenantAPI):
    """An app endpoint that never calls ``authorized_queryset``: only the URL guard closes it."""

    def get(self, request, organization_id):
        return Response({"ok": True})


def bare_api_urlconf(monkeypatch):
    original = app_registry.get_app("example_notes")
    nested = [path("bare/", BareAPI.as_view(), name="bare")]
    changed = replace(original, api_urls=([path("v/", include(nested))], "example_notes_api"))
    monkeypatch.setitem(app_registry._manifests, original.app_label, changed)
    urlconf = types.ModuleType("tests_application_api_guard_urlconf")
    from skeleton.web.app_routing import application_urlpatterns

    urlconf.urlpatterns = [*application_urlpatterns(), *import_module(settings.ROOT_URLCONF).urlpatterns]
    monkeypatch.setitem(sys.modules, urlconf.__name__, urlconf)
    return urlconf.__name__


@pytest.fixture
def api_guard(monkeypatch):
    user, organization = bootstrap_identity(
        email="api-guard@example.test", organization="api-guard", name="API guard", password=PASSWORD
    )
    _, other = bootstrap_identity(email=user.email, organization="api-guard-other", name="API guard other")
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": PASSWORD}).status_code == 302
    with override_settings(ROOT_URLCONF=bare_api_urlconf(monkeypatch)):
        yield user, organization, other, client


def bare_url(organization):
    return reverse("example_notes_api:bare", kwargs={"organization_id": organization.pk})


def test_disabled_app_closes_api_routes_that_skip_authorized_queryset(api_guard):
    user, organization, other, client = api_guard
    url = bare_url(organization)
    assert url == f"/api/v1/o/{organization.pk}/apps/example_notes/v/bare/"
    assert client.get(url).json() == {"ok": True}
    with tenant_context(organization_id=other.pk, actor=user, source="test:api-guard-other"):
        configure_application(
            "example_notes", user=user, enabled=False, configuration={}, revision=activation_revision("example_notes")
        )
    # Tenant B disabled the app: B is closed, A keeps answering.
    closed = client.get(bare_url(other))
    assert closed.status_code == 404
    assert closed.json() == {"code": "not_found", "detail": "Not found."}
    assert client.get(url).status_code == 200
    with tenant_context(organization_id=organization.pk, actor=user, source="test:api-guard-disable"):
        configure_application(
            "example_notes", user=user, enabled=False, configuration={}, revision=activation_revision("example_notes")
        )
    response = client.get(url)
    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "detail": "Not found."}
    assert response["X-Request-ID"]
    # Core configuration stays reachable so the administrator can re-enable the app.
    configuration = client.get(f"/api/v1/o/{organization.pk}/apps/example_notes/configuration/")
    assert configuration.status_code == 200
    assert Client().get(url).status_code == 403


def test_disabled_transitive_dependency_closes_app_api(api_guard, monkeypatch):
    from skeleton.system import applications

    _, organization, _, client = api_guard
    url = bare_url(organization)
    assert client.get(url).status_code == 200
    real_state = applications.application_state
    monkeypatch.setattr(
        applications, "required_app_labels", lambda label: ("example_dependency",) if label == "example_notes" else ()
    )
    monkeypatch.setattr(
        applications,
        "application_state",
        lambda label: {"enabled": False} if label == "example_dependency" else real_state(label),
    )
    response = client.get(url)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_removed_app_api_route_answers_not_found(api_guard, monkeypatch):
    _, organization, _, client = api_guard
    url = bare_url(organization)
    monkeypatch.delitem(app_registry._manifests, "example_notes")
    assert client.get(url).status_code == 404


def test_api_guard_clones_nested_patterns_and_keeps_view_attributes(app_screens):
    from skeleton.web.app_routing import guard_application_api_urls

    view = BareAPI.as_view()
    nested = [path("bare/", view, name="bare")]
    guarded = guard_application_api_urls([path("v/", include((nested, "inner"), namespace="inner"))], app_screens)
    resolver = guarded[0]
    assert isinstance(resolver, URLResolver)
    assert (resolver.app_name, resolver.namespace) == ("inner", "inner")
    pattern = resolver.url_patterns[0]
    assert pattern.name == "bare"
    assert pattern.callback is not view
    assert nested[0].callback is view
    assert pattern.callback.csrf_exempt is True
    assert pattern.callback.cls is BareAPI
    assert pattern.callback.initkwargs == view.initkwargs
    with pytest.raises(TypeError):
        guard_application_api_urls([object()], app_screens)


# --------------------------------------------------------------------------- incompatible stored configuration (#251)


def store_incompatible_configuration(monkeypatch, organization, user):
    """A row written by an older release, with a field the installed manifest no longer declares."""
    from skeleton.system.app_registry import ConfigField
    from skeleton.system.models import AppInstallation

    manifest = app_registry.get_app("example_notes")
    with monkeypatch.context() as old_release:
        old_release.setitem(
            app_registry._manifests,
            "example_notes",
            replace(
                manifest, configuration_fields=(*manifest.configuration_fields, ConfigField("removed_field", str, ""))
            ),
        )
        with tenant_context(organization_id=organization.pk, actor=user, source="test:legacy-configuration"):
            record = AppInstallation.objects.get(app_label="example_notes")
            record.configuration = {"removed_field": "must not be silently discarded"}
            record.save(update_fields={"configuration"})
    with tenant_context(organization_id=organization.pk, actor=user, source="test:legacy-configuration-read"):
        record = AppInstallation.objects.get(app_label="example_notes")
        return record.revision, dict(record.configuration)


def test_incompatible_stored_configuration_closes_only_that_app(actor, monkeypatch):
    from django.core.exceptions import PermissionDenied

    from examples.notes.models import Note
    from skeleton.access.policies import authorized_queryset

    user, organization, client = actor
    store_incompatible_configuration(monkeypatch, organization, user)
    home = client.get(reverse("web:dashboard", kwargs={"organization_id": organization.pk}))
    assert home.status_code == 200
    navigation = home.context["application_navigation"]
    assert not any("example_notes" in str(entry) for entry in navigation)
    assert client.get(reverse("example_notes:home", kwargs={"organization_id": organization.pk})).status_code == 403
    with tenant_context(organization_id=organization.pk, actor=user, source="test:incompatible-state"):
        assert application_state("example_notes")["configuration_valid"] is False
        with pytest.raises(PermissionDenied):
            authorized_queryset(Note, user=user, action="read")


def test_incompatible_configuration_is_not_rewritten_over_http(actor, monkeypatch):
    import json

    from skeleton.system.models import AppInstallation

    user, organization, client = actor
    revision, stored = store_incompatible_configuration(monkeypatch, organization, user)
    values = {"organization_id": organization.pk, "app_label": "example_notes"}
    page = reverse("application-configuration", kwargs=values)
    client.get(page)
    posted = client.post(
        page, {"enabled": "on", "revision": revision, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    )
    assert posted.status_code == 400
    put = client.put(
        reverse("api-application-configuration", kwargs=values),
        data=json.dumps({"enabled": True, "configuration": {}}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        HTTP_IF_MATCH=f'"{revision}"',
    )
    assert put.status_code == 400
    with tenant_context(organization_id=organization.pk, actor=user, source="test:incompatible-row"):
        record = AppInstallation.objects.get(app_label="example_notes")
        assert (record.revision, dict(record.configuration)) == (revision, stored)


def test_incompatible_configuration_page_explains_and_lists_apps(actor, monkeypatch):
    user, organization, client = actor
    store_incompatible_configuration(monkeypatch, organization, user)
    assert client.get(reverse("application-list", kwargs={"organization_id": organization.pk})).status_code == 200
    page = client.get(
        reverse("application-configuration", kwargs={"organization_id": organization.pk, "app_label": "example_notes"})
    )
    assert page.status_code == 200
    assert "incompatível com a versão instalada" in page.content.decode()


def test_incompatible_configuration_does_not_affect_other_organization(actor, monkeypatch):
    from skeleton.testing.applications import activate_app

    user, organization, client = actor
    store_incompatible_configuration(monkeypatch, organization, user)
    other_user, other = bootstrap_identity(
        email="administration-b@example.test", organization="administration-b", name="B", password=PASSWORD
    )
    activate_app("example_notes", other.pk)
    with tenant_context(organization_id=other.pk, actor=other_user, source="test:other-organization"):
        state = application_state("example_notes")
        assert state["configuration_valid"] is True and state["effective"] is True


def test_configure_application_requires_role_under_lock(actor, monkeypatch):
    """configure_application takes the organization lock itself, wherever it is called from (#253)."""
    from skeleton.access import services as access_services

    user, organization, _ = actor
    real, calls = access_services.organization_lock, []

    def spy(lock_user=None, **kwargs):
        calls.append((lock_user, kwargs))
        return real(lock_user, **kwargs)

    monkeypatch.setattr(access_services, "organization_lock", spy)
    with tenant_context(organization_id=organization.pk, actor=user, source="test:configure-lock"):
        state = application_state("example_notes")
        configure_application(
            "example_notes",
            user=user,
            enabled=state["enabled"],
            configuration=state["configuration"],
            revision=state["revision"],
        )
    assert calls and calls[0][0] == user and calls[0][1].get("capability") == "apps.manage"


def test_configuration_form_reports_specific_service_error(actor, monkeypatch):
    """The form shows the service's own message, not a generic one (#338)."""
    from django.core.exceptions import ValidationError

    from skeleton.system import applications

    user, organization, client = actor
    url = reverse(
        "application-configuration", kwargs={"organization_id": organization.pk, "app_label": "example_notes"}
    )
    client.get(url)
    with tenant_context(organization_id=organization.pk, actor=user, source="test:read-revision"):
        current = activation_revision("example_notes")

    def refuse(*args, **kwargs):
        raise ValidationError(
            {"enabled": ValidationError("Ative antes a dependência Base.", code="dependency_disabled")}
        )

    monkeypatch.setattr(applications, "configure_application", refuse)
    response = client.post(
        url,
        {
            "enabled": "on",
            "revision": str(current),
            "heading": "Any",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assert response.status_code == 400
    page = response.content.decode()
    assert "Ative antes a dependência Base." in page
    assert "Verifique os campos e as dependências ativas." not in page
