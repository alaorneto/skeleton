"""Suites in the platform API and in the instance figures (#1151).

PostgreSQL with the runtime role. The instance lists its installed suites with their members;
the snapshot of each organization keeps the suites on there (and the optional members in use),
the listing filters by suite and the daily metrics count the organizations of each suite.
"""

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from skeleton.accounts.services import bootstrap_identity
from skeleton.tenancy.context import system_context
from tests.integration.test_platform_api import bearer, refresh, token

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.closed_app_defaults, pytest.mark.needs_example_app]
PASSWORD = "Platform-api-suites-Password!1151"
NOTES = "example_notes"
EXTRA = "papi_suite_extra"
SUITE = "com.example.papi-suite"


@pytest.fixture
def setup(monkeypatch):
    """Notes (required) and a fixture app (optional) in one suite, on in A with the optional one."""
    from django.core.cache import cache

    from skeleton.system import app_registry

    cache.clear()
    notes = app_registry.get_app(NOTES)
    extra = app_registry.AppManifest(
        app_label=EXTRA, label="Extra", description="Opcional.", app_id="com.example.papi-extra", version="2.0.0"
    )
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_app(extra)
    app_registry.register_suite(
        app_registry.SuiteManifest(
            suite_id=SUITE,
            name="Suíte de notas",
            description="",
            version="1.4.0",
            publisher="example",
            required=(notes.app_id, "com.example.papi-missing"),
            optional=(extra.app_id,),
        )
    )
    platform, org_a = bootstrap_identity(
        email="papi-suites-platform@example.test", organization="papi-suites-a", name="A", password=PASSWORD
    )
    owner_b, org_b = bootstrap_identity(
        email="papi-suites-b@example.test", organization="papi-suites-b", name="B", password=PASSWORD
    )
    with system_context(reason="test:papi-suites"):
        owner_b.is_staff = owner_b.is_superuser = False
        owner_b.save(update_fields=["is_staff", "is_superuser"])
    yield platform, org_a, org_b, notes, extra
    app_registry.unregister_app(EXTRA)
    cache.clear()


def _turn_on(org_a, extra, monkeypatch):
    """The suite on in A (required member and the optional one); B has nothing."""
    from skeleton.system import app_registry
    from skeleton.system.models import AppAvailability, AppInstallation

    # The command refuses an incomplete suite: this one, without its missing member.
    suite = app_registry.get_suite(SUITE)
    complete = app_registry.SuiteManifest(
        suite_id=SUITE,
        name=suite.name,
        description="",
        version=suite.version,
        publisher="example",
        required=(suite.required[0],),
        optional=suite.optional,
    )
    monkeypatch.setitem(app_registry._suites, SUITE, complete)
    call_command("set_app_availability", "--suite", SUITE, "--mode", "all", "--enable", org_a.slug)
    with system_context(reason="test:papi-suites", organization_id=org_a.pk):
        AppInstallation(organization=org_a, app_label=extra.app_label, enabled=True, configuration={}).save()
    with system_context(reason="test:papi-suites"):
        assert AppAvailability.objects.filter(app_label=EXTRA, mode="all").exists()


def test_the_instance_lists_its_suites_with_their_members(setup):
    platform, _, _, notes, extra = setup
    _, issued = token(platform, scopes=["platform.instance:read"])
    data = bearer(issued.text).get(reverse("api:platform-instance")).json()
    [suite] = [item for item in data["suites"] if item["suite_id"] == SUITE]
    assert suite == {
        "suite_id": SUITE,
        "name": "Suíte de notas",
        "version": "1.4.0",
        "members": [
            {"app_id": notes.app_id, "app_label": NOTES, "version": notes.version, "optional": False},
            # A member the instance does not have: no label, no version.
            {"app_id": "com.example.papi-missing", "app_label": None, "version": None, "optional": False},
            {"app_id": extra.app_id, "app_label": EXTRA, "version": "2.0.0", "optional": True},
        ],
    }
    _, organizations_only = token(platform, scopes=["platform.organizations:read"])
    assert bearer(organizations_only.text).get(reverse("api:platform-instance")).status_code == 403


def test_organizations_show_and_filter_by_their_suites(setup, monkeypatch):
    platform, org_a, org_b, _, extra = setup
    _turn_on(org_a, extra, monkeypatch)
    refresh(org_a)
    refresh(org_b)
    _, issued = token(platform, scopes=["platform.organizations:read"])
    api = bearer(issued.text)
    url = reverse("api:platform-organizations")
    a = api.get(reverse("api:platform-organization", args=[org_a.pk])).json()
    b = api.get(reverse("api:platform-organization", args=[org_b.pk])).json()
    assert a["suites"] == [{"suite_id": SUITE, "optional": [EXTRA]}]
    assert b["suites"] == []
    assert [item["id"] for item in api.get(url, {"suite": SUITE}).json()["results"]] == [str(org_a.pk)]
    assert api.get(url, {"suite": "com.example.other"}).json()["results"] == []
    assert api.get(url, {"suite": ""}).json()["code"] == "invalid_filter"
    _, instance_only = token(platform, scopes=["platform.instance:read"])
    assert bearer(instance_only.text).get(url, {"suite": SUITE}).status_code == 403


def test_the_metrics_count_the_organizations_of_each_suite(setup, monkeypatch):
    from skeleton.insights import collect
    from skeleton.insights.models import InstanceMetric, OrganizationSnapshot

    platform, org_a, org_b, _, extra = setup
    _turn_on(org_a, extra, monkeypatch)
    assert refresh(org_a) == "created" and refresh(org_b) == "created"
    assert refresh(org_a) == "unchanged"
    with system_context(reason="test:papi-suites"):
        snapshot = OrganizationSnapshot.all_objects.get(subject_organization=org_a)
        collect.refresh_metrics(timezone.now().date())
        values = {row.code: row.value for row in InstanceMetric.all_objects.filter(code__startswith="suites.")}
    assert snapshot.suites_active == [{"suite_id": SUITE, "optional": [EXTRA]}]
    assert values == {"suites.com.example.papi_suite.organizations": 1}
    with pytest.raises(ValueError):  # The prefix is the core's.
        collect.register_instance_metric("suites", lambda organization_id: {})


def test_suite_metric_codes():
    from skeleton.insights.collect import suite_metric_code

    assert suite_metric_code("com.example.notes-suite") == "suites.com.example.notes_suite.organizations"
    assert suite_metric_code("a" * 100) is None
