"""Retiring and reinstalling the help center (#1518): an app without tables is opted out like the others."""

import hashlib
from dataclasses import replace
from pathlib import Path

from django.apps import apps
from django.core.management import call_command
from django.test import override_settings

from skeleton.conf.bundled import retained_snapshot_paths
from skeleton.system import app_registry
from skeleton.system.bundled import bundled_divergences, sync_bundled_components
from skeleton.system.default_apps import apply_default_apps
from skeleton.system.models import AppInstallation, ComponentInstallation
from skeleton.tenancy.context import system_context

LABEL = "skeleton_helpcenter"


def enabled(organization):
    with system_context(reason="test:retention", organization_id=organization.pk):
        return AppInstallation.all_objects.get(app_label=LABEL).enabled


def state():
    with system_context(reason="test:retention"):
        return ComponentInstallation.all_objects.get(app_label=LABEL).state


def test_the_app_has_no_tables_to_snapshot():
    assert list(apps.get_app_config(LABEL).get_models()) == []


def test_opt_out_after_migrating_and_opt_in_again(helpdesk, monkeypatch, settings):
    sync_bundled_components()
    assert enabled(helpdesk.a)
    manifest = app_registry.get_app(LABEL)
    monkeypatch.setitem(app_registry._manifests, LABEL, replace(manifest, bundled=False))
    assert any("without SKELETON_BUNDLED_RETAINED" in problem for problem in bundled_divergences())
    settings.SKELETON_BUNDLED_RETAINED = ("helpcenter",)
    retained = [
        {"path": path, "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()}
        for path in retained_snapshot_paths(["helpcenter"])
    ]
    with override_settings(SKELETON_RETAINED_SCHEMA_PATHS=retained):
        assert sync_bundled_components()["retained"] == [LABEL]
        call_command("check_skeleton_schema", verbosity=0)
    assert state() == "schema_retained"
    assert not enabled(helpdesk.a)
    assert bundled_divergences() == []
    # Opted in again: recorded as bundled, and off until the organization turns it on.
    monkeypatch.setitem(app_registry._manifests, LABEL, manifest)
    settings.SKELETON_BUNDLED_RETAINED = ()
    assert sync_bundled_components()["reinstalled"] == [LABEL]
    assert state() == "bundled"
    apply_default_apps()
    assert not enabled(helpdesk.a)
    assert bundled_divergences() == []
