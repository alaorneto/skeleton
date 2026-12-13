"""App configuration screens in settings_area (#1103) and routine/configuration separation check (#1105)."""

import json
from dataclasses import replace

import pytest
from django.core.exceptions import ValidationError

from skeleton.system import administration, app_registry
from skeleton.system.app_registry import MenuEntry
from skeleton.system.checks import record_contract_checks
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.packaging.limits import ADMIN_SCREEN_SETTINGS_CORE_MINIMUM
from skeleton.system.presentation import (
    AdministrationSpec,
    AdminScreenSpec,
    AdminSectionSpec,
    navigation_configuration_warnings,
    presentation_from_runtime,
    validate_presentation,
    validate_runtime_presentation,
)
from skeleton.web.navigation import app_settings_entries, settings_navigation


def _screen(**changes):
    value = {
        "id": "schedule_config",
        "section_id": "parameters",
        "label": "Configurar calendário",
        "scope": "organization",
        "kind": "custom",
        "url_name": "acme_orders:config",
        "routes": ["acme_orders:config-edit"],
        "organization_admin_only": False,
        "permission": "acme_orders.order:update",
    }
    value.update(changes)
    return {k: v for k, v in value.items() if v is not None}


def _runtime(*screens):
    return {"administration": {"sections": [{"id": "parameters", "label": "Parâmetros"}], "screens": list(screens)}}


def _manifest(floor, *screens):
    value = manifest_template(
        app_id="org.test.orders", app_label="acme_orders", package_name="acme_orders", publisher="test-publisher"
    )
    value["compatibility"]["skeleton"] = f">={floor},<1.0.0"
    value["runtime"].update(_runtime(*screens))
    return json.loads(canonical_json(value))


def test_runtime_validates_routes_capability_and_permission(subtests):
    validate_runtime_presentation(_runtime(_screen()), "acme_orders")
    admin, _ = presentation_from_runtime(_runtime(_screen()))
    assert admin.screens[0].routes == ("acme_orders:config-edit",)
    assert admin.screens[0].permission == "acme_orders.order:update"

    validate_runtime_presentation(_runtime(_screen(permission=None, capability="flows.manage")), "acme_orders")

    for case, bad in (
        ("no admin and no gate", _screen(permission=None, capability=None, organization_admin_only=False)),
        ("foreign route", _screen(routes=["other_app:edit"])),
        ("duplicate route", _screen(routes=["acme_orders:edit", "acme_orders:edit"])),
        ("foreign permission", _screen(permission="other_app.order:update")),
        ("unknown action", _screen(permission="acme_orders.order:fly")),
        ("bad capability format", _screen(permission=None, capability="NotValid")),
        (
            "routes on configuration",
            _screen(kind="configuration", url_name=None, permission=None, organization_admin_only=True),
        ),
        (
            "routes on platform",
            _screen(scope="platform", url_name=None, handler_id="cfg", permission=None, organization_admin_only=False),
        ),
    ):
        with subtests.test(case=case), pytest.raises(ValueError):
            validate_runtime_presentation(_runtime(bad), "acme_orders")


def test_screen_routes_and_gates_require_0_18_0_core_floor():
    assert ADMIN_SCREEN_SETTINGS_CORE_MINIMUM == "0.18.0"
    validate_manifest(_manifest("0.18.0", _screen()))
    with pytest.raises(PackageError, match="core minimum of 0.18.0"):
        validate_manifest(_manifest("0.17.0", _screen()))


def test_nonexistent_declared_route_fails_presentation_check(monkeypatch):
    manifest = app_registry.get_app("example_notes")
    bad_screen = AdminScreenSpec(
        "notes_cfg",
        "parameters",
        "Configuração avançada",
        "organization",
        "custom",
        url_name="example_notes:home",
        routes=("example_notes:does_not_exist",),
        organization_admin_only=True,
    )
    changed = replace(
        manifest,
        administration=AdministrationSpec(
            configuration_sections=manifest.administration.configuration_sections,
            sections=(AdminSectionSpec("parameters", "Parâmetros"),),
            screens=(bad_screen,),
        ),
    )
    with pytest.raises(ValidationError, match="does_not_exist"):
        validate_presentation(changed)


def test_unknown_capability_fails_presentation_check():
    manifest = app_registry.get_app("example_notes")
    bad_screen = AdminScreenSpec(
        "notes_cfg",
        "parameters",
        "Configuração",
        "organization",
        "custom",
        url_name="example_notes:home",
        organization_admin_only=False,
        capability="unknown.cap",
    )
    changed = replace(
        manifest,
        administration=AdministrationSpec(
            configuration_sections=manifest.administration.configuration_sections,
            sections=(AdminSectionSpec("parameters", "Parâmetros"),),
            screens=(bad_screen,),
        ),
    )
    with pytest.raises(ValidationError, match="unknown capability"):
        validate_presentation(changed)


def test_app_settings_entries_honors_gate_and_marks_subroutes(monkeypatch):
    from uuid import uuid4

    manifest = app_registry.get_app("example_notes")
    org_id = uuid4()
    screen = AdminScreenSpec(
        "notes_rules",
        "parameters",
        "Regras de anotações",
        "organization",
        "custom",
        url_name="example_notes:home",
        routes=("example_notes:note",),
        organization_admin_only=False,
        permission="example_notes.note:update",
    )
    monkeypatch.setattr(administration, "effective_organization_screens", lambda: [(manifest, screen)])
    monkeypatch.setattr(
        administration,
        "tenant_screen_url",
        lambda m, s, oid: f"/o/{oid}/apps/example_notes/rules/",
    )

    # Without apps.manage, but with the declared table permission: entry is shown.
    on_screen = app_settings_entries(
        org_id,
        capabilities=frozenset(),
        path=f"/o/{org_id}/apps/example_notes/rules/",
        view_name="example_notes:home",
        table_permissions=frozenset({("example_notes.note", "update")}),
    )
    assert len(on_screen) == 1 and on_screen[0]["current"] is True

    # Declared sub-route at another path still marks the screen as current.
    on_subroute = app_settings_entries(
        org_id,
        capabilities=frozenset(),
        path=f"/o/{org_id}/apps/example_notes/notes/{uuid4()}/",
        view_name="example_notes:note",
        table_permissions=frozenset({("example_notes.note", "update")}),
    )
    assert len(on_subroute) == 1 and on_subroute[0]["current"] is True

    # Path under the screen's URL prefix also marks it as current.
    on_prefix = app_settings_entries(
        org_id,
        capabilities=frozenset(),
        path=f"/o/{org_id}/apps/example_notes/rules/new/",
        view_name="example_notes:rules-new",
        table_permissions=frozenset({("example_notes.note", "update")}),
    )
    assert len(on_prefix) == 1 and on_prefix[0]["current"] is True

    # Route outside the screen does not mark current.
    outside = app_settings_entries(
        org_id,
        capabilities=frozenset(),
        path=f"/o/{org_id}/apps/example_notes/other/",
        view_name="example_notes:other",
        table_permissions=frozenset({("example_notes.note", "update")}),
    )
    assert len(outside) == 1 and outside[0]["current"] is False

    # Member without the gate sees no entry.
    denied = app_settings_entries(
        org_id,
        capabilities=frozenset(),
        path=f"/o/{org_id}/apps/example_notes/rules/",
        view_name="example_notes:home",
        table_permissions=frozenset({("example_notes.note", "read")}),
    )
    assert denied == []

    # settings_navigation marks only the app entry as current.
    groups = settings_navigation(
        org_id,
        view_name="example_notes:note",
        capabilities=frozenset(),
        is_admin=False,
        table_permissions=frozenset({("example_notes.note", "update")}),
        access_sections=[],
        app_entries=on_subroute,
    )
    assert groups[-1]["id"] == "apps"
    assert groups[-1]["items"][0]["current"] is True


def test_w059_warns_when_navigation_points_to_configuration_screen_or_subroute(monkeypatch):
    manifest = app_registry.get_app("example_notes")
    config_screen = AdminScreenSpec(
        "notes_cfg",
        "parameters",
        "Configurar anotações",
        "organization",
        "custom",
        url_name="example_notes:home",
        routes=("example_notes:note",),
        organization_admin_only=True,
    )
    changed = replace(
        manifest,
        navigation=(MenuEntry("Configurar", "example_notes:home", "example_notes.note"),),
        administration=AdministrationSpec(
            configuration_sections=manifest.administration.configuration_sections,
            sections=(AdminSectionSpec("parameters", "Parâmetros"),),
            screens=(config_screen,),
        ),
    )
    warnings = navigation_configuration_warnings(changed)
    assert len(warnings) == 1 and "example_notes:home" in warnings[0]

    # Also catches a navigation entry pointing to a declared sub-route of the configuration screen.
    sub_changed = replace(
        changed,
        navigation=(MenuEntry("Subtela", "example_notes:note", "example_notes.note"),),
    )
    sub_warnings = navigation_configuration_warnings(sub_changed)
    assert len(sub_warnings) == 1 and "example_notes:note" in sub_warnings[0]

    # And record_contract_checks emits skeleton.W059 for it.
    monkeypatch.setitem(app_registry._manifests, manifest.app_label, changed)
    w059 = [item for item in record_contract_checks() if item.id == "skeleton.W059"]
    assert len(w059) == 1

    # Routine navigation separate from configuration screens emits no warning.
    assert navigation_configuration_warnings(manifest) == []
