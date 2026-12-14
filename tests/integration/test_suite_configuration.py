"""The suite's own configuration and the navigation grouped by suite (#1141)."""

from uuid import uuid4

import pytest

from skeleton.service_api import suites as suite_api
from skeleton.service_api.errors import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.suites import SuiteAdministrationService, SuiteService
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.service_api import acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTES = "example_notes"
EXTRA = "suite_extra"
SUITE = "com.example.notes-suite"
PASSWORD = "Suite-configuration-Password!1141"
ICON = '<path d="M4 4h16"/>'


@pytest.fixture
def scenario(monkeypatch):
    """Notes (required) and a fixture app (optional) in one suite that declares configuration."""
    from examples.notes.models import Note
    from skeleton.system import app_registry
    from skeleton.system.models import AppAvailability

    scenario = build_service_scenario(Note, slug="suite-configuration")
    notes = app_registry.get_app(NOTES)
    extra = app_registry.AppManifest(
        app_label=EXTRA, label="Extra", description="Opcional.", app_id="com.example.suite-extra", version=notes.version
    )
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_app(extra)
    app_registry.register_suite(
        app_registry.SuiteManifest(
            suite_id=SUITE,
            name="Notas",
            description="Notas em suíte.",
            version=notes.version,
            publisher="example",
            required=(notes.app_id,),
            optional=(extra.app_id,),
            configuration_fields=(
                app_registry.ConfigField("region", str, "sul", label="Região"),
                app_registry.ConfigField("seats", int, 3, managed_by="platform"),
                app_registry.ConfigField("shared", bool, False),
            ),
            icon=app_registry._suite_icon(ICON),
        )
    )
    with system_context(reason="test:suite-configuration"):
        if not AppAvailability.objects.filter(app_label=EXTRA).exists():
            AppAvailability(app_label=EXTRA, mode="all", upgrade_state=AppAvailability.UPGRADE_DONE).save()
        AppAvailability.objects.filter(app_label=NOTES).update(mode="all")
    yield scenario
    app_registry.unregister_app(EXTRA)


def _admin(scenario, organization):
    return scenario.admin_a if organization == scenario.a else scenario.admin_b


def _settings(scenario, organization=None):
    organization = organization or scenario.a
    with acting_as(_admin(scenario, organization), organization) as actor:
        return SuiteAdministrationService().settings(actor=actor, suite_id=SUITE)


def _write(scenario, values, *, revision=None, organization=None):
    organization = organization or scenario.a
    current = _settings(scenario, organization)
    with acting_as(_admin(scenario, organization), organization) as actor:
        return SuiteAdministrationService().configure_settings(
            actor=actor,
            suite_id=SUITE,
            configuration=tuple(values.items()),
            expected_revision=current.revision if revision is None else revision,
        )


def _read_as(scenario, monkeypatch, caller, organization=None):
    organization = organization or scenario.a
    monkeypatch.setattr(suite_api, "calling_app_label", lambda: caller)
    with acting_as(scenario.member, organization) as actor:
        return SuiteService().configuration(actor=actor, suite_id=SUITE)


def test_the_manager_writes_and_the_members_read_the_suite_configuration(scenario, monkeypatch):
    before = _settings(scenario)
    assert before.revision == 0 and [(item.name, item.value) for item in before.values] == [
        ("region", "sul"),
        ("seats", 3),
        ("shared", False),
    ]
    after = _write(scenario, {"region": "norte", "shared": True})
    assert after.revision == 1 and after.get("region") == "norte" and after.get("shared") is True
    assert after.get("seats") == 3  # Not posted: kept.
    read = _read_as(scenario, monkeypatch, NOTES)
    assert read.get("region") == "norte" and read.suite_id == SUITE
    assert _settings(scenario, scenario.b).get("region") == "sul"  # B keeps its own configuration.
    with pytest.raises(KeyError):
        read.get("missing")


def test_refusals_of_the_suite_configuration(scenario, monkeypatch, subtests):
    _write(scenario, {"region": "norte"})
    with subtests.test("stale revision"), pytest.raises(Conflict) as stale:
        _write(scenario, {"region": "leste"}, revision=0)
    assert stale.value.code == "stale_revision"
    with subtests.test("platform field"), pytest.raises(Conflict) as platform:
        _write(scenario, {"seats": 9})
    assert platform.value.code == "setting_locked"
    for name, values in {"unknown field": {"other": 1}, "invalid value": {"region": 7}}.items():
        with subtests.test(name), pytest.raises(InvalidInput):
            _write(scenario, values)
    with subtests.test("without apps.manage"), acting_as(scenario.member, scenario.a) as actor:
        for call in (
            lambda: SuiteAdministrationService().settings(actor=actor, suite_id=SUITE),
            lambda: SuiteAdministrationService().configure_settings(
                actor=actor, suite_id=SUITE, configuration=(("region", "x"),), expected_revision=1
            ),
        ):
            with pytest.raises(NotFound):
                call()
    with subtests.test("not a member of the suite"), pytest.raises(Forbidden):
        _read_as(scenario, monkeypatch, None)
    with subtests.test("unknown suite"), acting_as(scenario.admin_a, scenario.a) as actor, pytest.raises(NotFound):
        SuiteAdministrationService().settings(actor=actor, suite_id="com.example.nope")
    assert _settings(scenario).get("region") == "norte"


def test_a_member_of_a_suite_that_is_off_cannot_read_it(scenario, monkeypatch):
    current = None
    with acting_as(scenario.admin_a, scenario.a) as actor:
        current = SuiteAdministrationService().suite(actor=actor, suite_id=SUITE)
        SuiteAdministrationService().configure(
            actor=actor, suite_id=SUITE, enabled=False, expected_revision=current.revision
        )
    with pytest.raises(Unavailable):
        _read_as(scenario, monkeypatch, NOTES)
    with pytest.raises(Unavailable):  # The optional member, off, either.
        _read_as(scenario, monkeypatch, EXTRA, scenario.b)


def test_the_audit_redacts_the_suite_configuration(scenario):
    from skeleton.audit.models import AuditEvent

    _write(scenario, {"region": "segredo-regional"})
    with system_context(reason="test:suite-configuration-audit", organization_id=scenario.a.pk):
        events = list(AuditEvent.objects.filter(table_name="sk_system_suiteconfiguration"))
    assert events and all("segredo-regional" not in str(event.changes) for event in events)


def test_the_platform_locks_a_field_of_the_suite(scenario):
    from skeleton.accounts.services import bootstrap_identity
    from skeleton.tenancy.setting_locks import lock_setting, lockable_settings

    platform, _ = bootstrap_identity(
        email=f"suite-lock-{uuid4().hex[:8]}@example.test",
        organization=f"suite-lock-{uuid4().hex[:8]}",
        name="Plataforma",
        password=PASSWORD,
    )
    assert {f"suite.{SUITE}.region", f"suite.{SUITE}.seats", f"suite.{SUITE}.shared"} <= set(lockable_settings())
    with request_context(actor=platform, request_id=uuid4(), source="test:suite-lock"):
        lock_setting(
            actor=platform, organization=scenario.a, key=f"suite.{SUITE}.region", value="oeste", reason="Contrato"
        )
        lock_setting(actor=platform, organization=scenario.a, key=f"suite.{SUITE}.seats", value=7, reason="Plano")
    locked = _settings(scenario)
    assert locked.get("region") == "oeste" and locked.get("seats") == 7
    assert set(locked.locked_fields) == {"region", "seats"}
    with pytest.raises(Conflict) as refused:
        _write(scenario, {"region": "sul"})
    assert refused.value.code == "setting_locked"
    assert _write(scenario, {"shared": True}).get("region") == "oeste"  # Other fields stay free.


def _login(user, password):
    from tests import support

    return support.login(user, password=password)


def _post(client, url, data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def test_the_settings_area_groups_the_suite_and_the_page_writes_it(scenario):
    from django.urls import reverse

    client = _login(scenario.admin_a, scenario.password)
    hub = client.get(reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk}))
    groups = {group["id"]: group for group in hub.context["groups"]}
    suite = groups["suite-com-example-notes-suite"]
    assert suite["label"] == "Notas" and ICON in str(suite["icon_svg"])
    labels = [str(item["label"]) for item in suite["items"]]
    assert labels[0] == "Configurações da suíte" and "Configuração de anotações" in labels
    assert all(item.get("app_label") != NOTES for item in groups.get("apps", {"items": []})["items"])
    url = reverse("application-suite-configuration", kwargs={"organization_id": scenario.a.pk, "suite_id": SUITE})
    page = client.get(url)
    assert page.status_code == 200 and page.context["form"].fields["seats"].widget.attrs.get("disabled")
    stale = _post(client, url, {"revision": "5", "region": "norte", "seats": "3"})
    assert stale.status_code == 409
    saved = _post(client, url, {"revision": "0", "region": "norte", "seats": "3", "shared": "on"})
    assert saved.status_code == 302 and _settings(scenario).get("region") == "norte"
    assert _post(client, url, {"revision": "1", "region": "x", "seats": "3", "other": "1"}).status_code == 400
    member = _login(scenario.member, scenario.password)
    assert member.get(url).status_code in (403, 404)
    hub_member = member.get(reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk}))
    assert all(not group["id"].startswith("suite-") for group in hub_member.context["groups"])


def test_the_member_menu_and_the_apps_panel_never_group_by_suite(scenario):
    """#1276: the rail and the apps panel group by subject; the suite stays in the settings area."""
    from django.urls import reverse

    client = _login(scenario.admin_a, scenario.password)
    page = client.get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk}))
    groups = page.context["application_subjects"]
    assert {entry["app_label"] for group in groups for entry in group["entries"]} >= {NOTES}
    assert all(entry["app_label"] != EXTRA for group in groups for entry in group["entries"])  # Optional, off.
    assert "application_groups" not in page.context
    menu = page.content.decode().split('id="org-sidebar"', 1)[1].split("</nav>", 1)[0]
    assert ICON not in menu  # No suite heading with its icon in the rail.


def test_without_a_configurable_suite_on_the_settings_menu_is_as_before(scenario):
    from django.urls import reverse

    with acting_as(scenario.admin_a, scenario.a) as actor:
        current = SuiteAdministrationService().suite(actor=actor, suite_id=SUITE)
        SuiteAdministrationService().configure(
            actor=actor, suite_id=SUITE, enabled=False, expected_revision=current.revision
        )
    client = _login(scenario.admin_a, scenario.password)
    hub = client.get(reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk}))
    assert all(not group["id"].startswith("suite-") for group in hub.context["groups"])
