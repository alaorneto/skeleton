"""The installed suite in the core state and SuiteService (#1149)."""

from dataclasses import asdict

import pytest

from skeleton.service_api.errors import ContextRequired, Forbidden, NotFound
from skeleton.service_api.suites import SuiteInfo, SuiteMember, SuiteService
from skeleton.testing.service_api import (
    acting_as,
    assert_rejects_other_actor,
    assert_service_contract,
    build_service_scenario,
)

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTES = "example_notes"
SUITE = "com.example.notes-suite"


@pytest.fixture
def scenario(monkeypatch):
    from examples.notes.models import Note
    from skeleton.system import app_registry

    scenario = build_service_scenario(Note, slug="suites")
    notes = app_registry.get_app(NOTES)
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_suite(
        app_registry.SuiteManifest(
            suite_id=SUITE,
            name="Notas",
            description="Notas em suíte.",
            version=notes.version,
            publisher="example",
            required=(notes.app_id,),
            optional=("com.example.notes-extra",),
            documentation_root="docs",
            icon='<path d="M4 4h16"/>',
        )
    )
    return scenario


def test_contract():
    assert_service_contract(SuiteService)


def test_suites_suite_and_suite_of_for_a_member(scenario):
    from skeleton.system.app_registry import get_app

    service = SuiteService()
    notes = get_app(NOTES)
    with acting_as(scenario.member, scenario.a) as actor:
        [listed] = service.suites(actor=actor)
        one = service.suite(actor=actor, suite_id=SUITE)
        by_id = service.suite_of(actor=actor, app_id=notes.app_id)
        by_label = service.suite_of(actor=actor, app_id=NOTES)
        assert service.suite_of(actor=actor, app_id="com.example.missing") is None
        with pytest.raises(NotFound):
            service.suite(actor=actor, suite_id="com.example.missing")
    assert listed == one == by_id == by_label
    assert (one.suite_id, one.name, one.version, one.active) == (SUITE, "Notas", notes.version, True)
    member, extra = one.members
    assert member == SuiteMember(
        app_id=notes.app_id, app_label=NOTES, name=notes.label, version=notes.version, optional=False, enabled=True
    )
    # A chosen optional member that is not registered answers without a label and closed.
    assert (extra.app_label, extra.optional, extra.enabled) == ("", True, False)


def test_active_follows_the_organization_of_the_context(scenario):
    service = SuiteService()
    with scenario.application_disabled(scenario.a):
        with acting_as(scenario.member, scenario.a) as actor:
            suite = service.suite(actor=actor, suite_id=SUITE)
            assert not suite.active and not suite.members[0].enabled
        with acting_as(scenario.member, scenario.b) as actor:
            assert service.suite(actor=actor, suite_id=SUITE).active


def test_default_deny_other_actor_and_missing_context(scenario):
    from django.core.exceptions import PermissionDenied

    service = SuiteService()
    # Without membership the tenant context itself refuses, before the service reads anything.
    with pytest.raises((Forbidden, PermissionDenied)), acting_as(scenario.outsider, scenario.a) as actor:
        service.suites(actor=actor)
    assert_rejects_other_actor(scenario.caller(lambda actor: service.suites(actor=scenario.denied)))
    with pytest.raises(ContextRequired):
        service.suites(actor=scenario.member)


def test_dtos_never_carry_paths_digests_nor_the_publisher(scenario):
    fields = set(SuiteInfo.__dataclass_fields__) | set(SuiteMember.__dataclass_fields__)
    assert not fields & {"digest", "publisher", "documentation_root", "icon", "path", "root", "organization_id"}
    with acting_as(scenario.member, scenario.a) as actor:
        suite = SuiteService().suite(actor=actor, suite_id=SUITE)
    assert "docs" not in str(asdict(suite)) and "<path" not in str(asdict(suite))


def test_the_inventory_writes_the_suite_row_and_the_suite_of_each_member():
    from skeleton.system.models import ComponentInstallation
    from skeleton.system.releases import synchronize_inventory
    from skeleton.tenancy.context import system_context

    def inventory(generation, *, suites=True):
        member = {"app_id": "com.example.suite-a", "app_label": "suite_fixture_a", "version": "1.4.0"}
        entry = {"manifest": member, "state": "installed", "digest": "a" * 64}
        record = {
            "version": "1.4.0",
            "digest": "b" * 64,
            "publisher": "example",
            "members": {"required": ["com.example.suite-a"], "optional": []},
        }
        return {
            "generation": generation,
            "apps": [{**entry, "suite_id": SUITE} if suites else entry],
            "suites": {SUITE: record} if suites else {},
        }

    def rows():
        with system_context(reason="test:suite-rows"):
            return {
                row.component_id: (row.kind, row.state, row.suite_id, row.version, row.generation)
                for row in ComponentInstallation.objects.filter(component_id__in=(SUITE, "com.example.suite-a"))
            }

    with system_context(reason="deployment:reconcile"):
        synchronize_inventory(inventory(4))
    assert rows() == {
        SUITE: ("suite", "installed", "", "1.4.0", 4),
        "com.example.suite-a": ("app", "installed", SUITE, "1.4.0", 4),
    }
    with system_context(reason="deployment:reconcile"):
        synchronize_inventory(inventory(5, suites=False))
    assert rows() == {
        SUITE: ("suite", "removed", "", "1.4.0", 5),
        "com.example.suite-a": ("app", "installed", "", "1.4.0", 5),
    }
    with system_context(reason="deployment:reconcile"):
        synchronize_inventory(inventory(6))
    assert rows()[SUITE] == ("suite", "installed", "", "1.4.0", 6)
