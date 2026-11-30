"""``require`` on organization custom screens (#1058): manifest shape, core floor and registration."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.core.exceptions import ValidationError

from skeleton.system import presentation
from skeleton.system.app_registry import AppManifest, get_app, register_app, unregister_app
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.packaging.limits import ADMIN_REQUIREMENT_CORE_MINIMUM
from skeleton.system.presentation import (
    AdministrationSpec,
    AdminScreenSpec,
    AdminSectionSpec,
    get_admin_requirement,
    presentation_from_runtime,
    register_admin_requirement,
    validate_presentation,
    validate_runtime_presentation,
)


def screen(**changes):
    value = {
        "id": "billing_rules",
        "section_id": "parameters",
        "label": "Regras",
        "scope": "organization",
        "kind": "custom",
        "url_name": "acme_orders:rules",
        "organization_admin_only": True,
        "require": "acme_orders.unlocked",
    }
    value.update(changes)
    return {key: item for key, item in value.items() if item is not None}


def runtime(*screens):
    return {"administration": {"sections": [{"id": "parameters", "label": "Parâmetros"}], "screens": list(screens)}}


def manifest(floor, *screens):
    value = manifest_template(
        app_id="org.test.orders", app_label="acme_orders", package_name="acme_orders", publisher="test-publisher"
    )
    value["compatibility"]["skeleton"] = f">={floor},<1.0.0"
    value["runtime"].update(runtime(*screens))
    return json.loads(canonical_json(value))


def test_runtime_accepts_require_only_on_owned_organization_custom_screens(subtests):
    validate_runtime_presentation(runtime(screen()), "acme_orders")
    administration, _ = presentation_from_runtime(runtime(screen()))
    assert administration.screens[0].require == "acme_orders.unlocked"
    assert presentation_from_runtime(runtime(screen(require=None)))[0].screens[0].require is None
    for case, value in (
        ("another app", screen(require="other_app.unlocked")),
        ("no name", screen(require="acme_orders")),
        ("not an identifier", screen(require="acme_orders.Unlocked-now")),
        ("not a text", screen(require=["acme_orders.unlocked"])),
        ("configuration screen", screen(kind="configuration", url_name=None)),
        (
            "platform screen",
            screen(scope="platform", url_name=None, organization_admin_only=None, handler_id="rules"),
        ),
    ):
        with subtests.test(case=case), pytest.raises(ValueError):
            validate_runtime_presentation(runtime(value), "acme_orders")


def test_require_needs_the_core_floor_in_the_manifest(subtests):
    assert ADMIN_REQUIREMENT_CORE_MINIMUM == "0.14.0"
    accepted = validate_manifest(manifest("0.14.0", screen()))
    assert accepted["runtime"]["administration"]["screens"][0]["require"] == "acme_orders.unlocked"
    validate_manifest(manifest("0.3.0", screen(require=None)))  # Without require, old floors stay valid.
    with subtests.test("below the floor"), pytest.raises(PackageError, match="core minimum of 0.14.0"):
        validate_manifest(manifest("0.13.0", screen()))
    with subtests.test("another app"), pytest.raises(PackageError):
        validate_manifest(manifest("0.14.0", screen(require="other_app.unlocked")))


def test_registration_is_owned_keyword_only_and_removed_with_the_app(monkeypatch):
    fixture = AppManifest("requirement_fixture", "Fixture", "Contract")
    register_app(fixture)
    monkeypatch.setattr(apps, "get_app_config", lambda label: SimpleNamespace(name="requirement_fixture"))
    monkeypatch.setattr(presentation, "_requirements", dict(presentation._requirements))

    def unlocked(*, request, actor):
        return None

    def other(*, request, actor):
        return "Bloqueada"

    def positional(request):
        return None

    for check in (unlocked, other, positional):
        check.__module__ = "requirement_fixture.admin"
    try:
        assert register_admin_requirement("requirement_fixture.unlocked", unlocked) is unlocked
        assert register_admin_requirement("requirement_fixture.unlocked", unlocked) is unlocked  # Idempotent.
        assert get_admin_requirement("requirement_fixture.unlocked") is unlocked
        for name, check in (
            ("requirement_fixture.unlocked", other),  # Another callable under a taken name.
            ("requirement_fixture.positional", positional),  # Not request/actor keywords.
            ("requirement_fixture", unlocked),  # Not <app_label>.<name>.
            ("unknown_app.unlocked", unlocked),  # No registered owning app.
            ("requirement_fixture.foreign", test_require_needs_the_core_floor_in_the_manifest),  # Foreign code.
        ):
            with pytest.raises(ValidationError):
                register_admin_requirement(name, check)
    finally:
        unregister_app(fixture.app_label)
    with pytest.raises(KeyError):
        get_admin_requirement("requirement_fixture.unlocked")


def test_unregistered_requirement_fails_the_presentation_check(monkeypatch):
    """``skeleton.E013``: a screen that requires a condition nobody registered."""
    manifest = get_app("example_notes")
    custom = AdminScreenSpec(
        "rules",
        "operations",
        "Regras",
        "organization",
        "custom",
        url_name="example_notes:home",
        organization_admin_only=True,
        require="example_notes.unlocked",
    )
    changed = replace(
        manifest,
        administration=AdministrationSpec(
            configuration_sections=manifest.administration.configuration_sections,
            sections=(AdminSectionSpec("operations", "Operações"),),
            screens=(custom,),
        ),
    )
    monkeypatch.setattr(presentation, "_requirements", {})
    with pytest.raises(ValidationError, match="example_notes.unlocked is not registered"):
        validate_presentation(changed)

    def unlocked(*, request, actor):
        return None

    unlocked.__module__ = apps.get_app_config("example_notes").name + ".admin"
    register_admin_requirement("example_notes.unlocked", unlocked)
    validate_presentation(changed)
