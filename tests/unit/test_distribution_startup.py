"""Startup metadata and maintenance must never require a database connection."""

import hashlib
import json
from pathlib import Path

import pytest
from django.apps.registry import Apps
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test import RequestFactory, override_settings

from skeleton.deployment import (
    DeploymentInventory,
    MaintenanceMiddleware,
    load_deployment_inventory,
    migration_archive_configs,
    release_response,
)
from skeleton.system.packages import manifest_template


def manifest(label="sample_notes", package="sample_notes"):
    return manifest_template(app_id=label, app_label=label, package_name=package, publisher="test-publisher")


def test_private_inventory_runtime_excludes_retained_and_preserves_hashes(tmp_path):
    current, removed = manifest(), manifest("removed_notes", "removed_notes")
    data = {
        "generation": 7,
        "core": {},
        "apps": [
            {"manifest": current, "digest": "a" * 64, "state": "installed", "path": "applications/sample_notes"},
            {
                "manifest": removed,
                "digest": "b" * 64,
                "state": "schema_retained",
                "path": "archives/archive_removed_notes",
            },
        ],
        "retained_schema_paths": [{"path": "retained/removed.json", "sha256": "c" * 64}],
        "migration_archives": [
            {
                "app_label": "removed_notes",
                "package_name": "removed_notes",
                "path": "archives/archive_removed_notes",
                "migrations_module": "archive_removed_notes.migrations",
            }
        ],
    }
    inventory_file = tmp_path / "inventory.json"
    inventory_file.write_text(json.dumps(data))
    state = load_deployment_inventory(inventory_file)
    assert state.generation == 7
    assert state.installed_apps == (current["app_config"],)
    assert state.retained_schema_paths == ({"path": str(tmp_path / "retained/removed.json"), "sha256": "c" * 64},)
    assert len(state.migration_archives) == 1
    data["apps"].append(data["apps"][0])
    inventory_file.write_text(json.dumps(data))
    with pytest.raises(ImproperlyConfigured):
        load_deployment_inventory(inventory_file)


def test_migrator_loads_genuine_archive_with_original_label_no_models_or_ready(tmp_path, monkeypatch):
    archive = tmp_path / "archive_removed_notes"
    (archive / "migrations").mkdir(parents=True)
    (archive / "__init__.py").write_text("")
    (archive / "migrations/__init__.py").write_text("")
    (archive / "migrations/0001_initial.py").write_text(
        "from django.db import migrations\nclass Migration(migrations.Migration):\n initial=True\n dependencies=[]\n operations=[]\n"
    )
    item = {
        "app_label": "removed_notes",
        "package_name": "removed_notes",
        "path": str(archive),
        "migrations_module": "archive_removed_notes.migrations",
    }
    state = DeploymentInventory(1, {}, (), (), (item,))
    monkeypatch.syspath_prepend(str(tmp_path))
    configs, modules = migration_archive_configs(state)
    registry = Apps(configs)
    config = registry.get_app_config("removed_notes")
    assert config.models_module is None
    assert list(registry.get_models()) == []
    from django.db.migrations.loader import MigrationLoader

    with override_settings(INSTALLED_APPS=configs, MIGRATION_MODULES=modules):
        loader = MigrationLoader(None)
    assert ("removed_notes", "0001_initial") in loader.graph.nodes
    (archive / "apps.py").write_text("raise RuntimeError('business hooks must not load')")
    with pytest.raises(ImproperlyConfigured, match="Unsafe"):
        migration_archive_configs(state)


def test_maintenance_stops_all_application_requests_before_session_or_db(tmp_path):
    marker = tmp_path / "maintenance"
    marker.touch()
    called = []
    state = DeploymentInventory(0, {}, (), (), ())
    with override_settings(SKELETON_MAINTENANCE_MARKER=str(marker), SKELETON_DEPLOYMENT_STATE=state):
        middleware = MaintenanceMiddleware(lambda request: called.append(request) or HttpResponse("active"))
        response = middleware(RequestFactory().post("/platform/updates/plan/"))
        assert response.status_code == 503
        assert response["Cache-Control"] == "no-store"
        assert response["Retry-After"] == "60"
        assert response["Content-Type"].startswith("text/html")  # The shared maintenance answer (#446).
        response = middleware(RequestFactory().get("/api/v1/me/"))
        assert response.status_code == 503
        assert json.loads(response.content)["code"] == "maintenance"
        assert called == []
        response = middleware(RequestFactory().get("/health/release/"))
        assert response.status_code == 200
        assert json.loads(response.content)["generation"] == 0
        assert called == []
        marker.unlink()
        assert middleware(RequestFactory().get("/profile/")).status_code == 200
        assert len(called) == 1


def test_release_confirmation_refuses_unmatched_build_and_requires_safe_methods():
    state = DeploymentInventory(9, {"version": "0.1.0", "digest": "a" * 64}, (), (), ())
    with override_settings(SKELETON_DEPLOYMENT_STATE=state):
        response = release_response(
            RequestFactory().get("/health/release/"), ({"version": "0.1.0", "origin": "installed"}, False)
        )
        assert response.status_code == 503
        assert json.loads(response.content)["status"] == "release_mismatch"
        assert release_response(RequestFactory().post("/health/release/")).status_code == 405
        response = release_response(
            RequestFactory().head("/health/release/"), ({"version": "0.1.0", "origin": "installed"}, True)
        )
        assert response.status_code == 200
        assert response.content == b""


@pytest.mark.parametrize("mismatch", ["version", "path"])
def test_local_release_inventory_cannot_disagree_with_loaded_app(mismatch, tmp_path):
    from importlib import import_module

    from examples.notes.apps import NotesConfig
    from skeleton.system.app_registry import AppManifest
    from skeleton.system.packages import PackageError, load_manifest

    config = NotesConfig("examples.notes", import_module("examples.notes"))
    source = Path(config.path) / "manifest.json"
    declared = load_manifest(source)
    entry = {"manifest": declared, "state": "project-local", "path": config.path}
    if mismatch == "version":
        entry["manifest"] = {**declared, "version": "9.9.9"}
    else:
        entry["path"] = str(tmp_path / "different-app")
    inventory = DeploymentInventory(0, {}, (entry,), (), ())
    with override_settings(SKELETON_DEPLOYMENT_STATE=inventory):
        with pytest.raises(PackageError):
            AppManifest.from_json(source, app_config=config)


def _inventory_with(tmp_path, apps):
    data = {"generation": 1, "core": {}, "apps": apps, "retained_schema_paths": [], "migration_archives": []}
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(data))
    return path


def _entry(manifest_value):
    package = manifest_value["package_name"]
    return {"manifest": manifest_value, "digest": "a" * 64, "state": "installed", "path": f"applications/{package}"}


def test_inventory_lists_apps_dependency_first_and_rejects_broken_graphs(tmp_path):
    base, consumer = manifest("base_notes", "base_notes"), manifest("consumer_notes", "consumer_notes")
    consumer["dependencies"] = {"base_notes": ">=0.1.0"}
    state = load_deployment_inventory(_inventory_with(tmp_path, [_entry(consumer), _entry(base)]))
    assert state.installed_apps == (base["app_config"], consumer["app_config"])
    with pytest.raises(ImproperlyConfigured):
        load_deployment_inventory(_inventory_with(tmp_path, [_entry(consumer)]))
    consumer["dependencies"] = {"base_notes": ">=2.0.0"}
    with pytest.raises(ImproperlyConfigured):
        load_deployment_inventory(_inventory_with(tmp_path, [_entry(consumer), _entry(base)]))


def _calendar_consumer():
    consumer = manifest("billing_notes", "billing_notes")
    consumer["dependencies"] = {"org.skeleton.calendar": ">=0.0.0,<1.0.0"}  # Any 0.x calendar, 0.0.0 unreleased.
    return consumer


def test_inventory_app_may_depend_on_installed_first_party_app(tmp_path):
    """Regression (#254): the startup accepts a dependency on an installed first-party app."""
    consumer = _calendar_consumer()
    state = load_deployment_inventory(_inventory_with(tmp_path, [_entry(consumer)]), bundled_apps=("calendar",))
    assert state.installed_apps == (consumer["app_config"],)


def test_inventory_app_depending_on_a_library_installs_it_without_opt_in(tmp_path):
    """#793: the calendar is a first-party library, provided by the wheel to the app that needs it."""
    path = _inventory_with(tmp_path, [_entry(_calendar_consumer())])
    state = load_deployment_inventory(path)
    assert state.required_libraries == ("calendar",) and state.retained_libraries == ()
    with pytest.raises(ImproperlyConfigured, match="'inexistente'"):
        load_deployment_inventory(path, bundled_apps=("inexistente",))


def test_inventory_retained_libraries_are_validated(tmp_path):
    import json

    for retained, valid in (([], True), (["ledger"], True), (["calendar"], False), (["unknown"], False)):
        path = _inventory_with(tmp_path, [_entry(_calendar_consumer())])
        data = json.loads(path.read_text(encoding="utf-8"))
        data["retained_libraries"] = retained
        path.write_text(json.dumps(data), encoding="utf-8")
        if valid:
            assert load_deployment_inventory(path).retained_libraries == tuple(retained)
        else:  # A required library is never retained; only names of the fixed map.
            with pytest.raises(ImproperlyConfigured, match="Invalid private deployment inventory"):
                load_deployment_inventory(path)


def test_worker_confirmation_checks_actual_loaded_core_bytes(monkeypatch, tmp_path):
    from skeleton.deployment import DeploymentInventory, confirm_core

    core_file = tmp_path / "skeleton" / "deployment.py"
    core_file.parent.mkdir(parents=True)
    payload = b"# core module\n"
    core_file.write_bytes(payload)
    files = {"skeleton/deployment.py": {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}}
    state = DeploymentInventory(5, {"version": "0.1.0", "digest": "a" * 64, "files": files}, (), (), ())
    monkeypatch.setattr("skeleton.versioning.core_version", lambda: {"version": "0.1.0", "origin": "installed"})
    assert confirm_core(state, root=tmp_path)[1] is True
    # Extra .py file dropped under skeleton/ is detected as divergence (#892).
    extra = tmp_path / "skeleton" / "injected.py"
    extra.write_bytes(b"x = 1\n")
    assert confirm_core(state, root=tmp_path)[1] is False
    extra.unlink()
    assert confirm_core(state, root=tmp_path)[1] is True
    files["skeleton/deployment.py"]["sha256"] = "0" * 64
    assert confirm_core(state, root=tmp_path)[1] is False
    files["skeleton/deployment.py"]["sha256"] = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("skeleton.versioning.core_version", lambda: {"version": "0.1.0", "origin": "source"})
    assert confirm_core(state, root=tmp_path)[1] is False


def test_inventory_reads_the_suites_and_their_members(tmp_path, subtests):
    """#1140: a dependency on an installed suite resolves; each member names its suite and back."""
    member, consumer = manifest("acme_notes", "acme_notes"), manifest("acme_user", "acme_user")
    member["suite"] = "com.example.acme"
    member["compatibility"]["skeleton"] = ">=0.21.0,<1.0.0"
    consumer["dependencies"] = {"com.example.acme": ">=1.0.0"}
    record = {
        "version": "1.0.0",
        "digest": "b" * 64,
        "publisher": "fixture-publisher",
        "members": {"required": [member["app_id"]], "optional": []},
        "origin": "installed",
        # What the core shows and configures (#1149).
        "name": "Acme",
        "description": "Gestão Acme.",
        "documentation_root": "docs",
        "configuration": [{"name": "region", "type": "str", "default": "sul"}],
        "icon": '<path d="M4 4h16"/>',
    }

    def write(suites, *, marked=True):
        path = _inventory_with(
            tmp_path, [{**_entry(member), **({"suite_id": "com.example.acme"} if marked else {})}, _entry(consumer)]
        )
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, "suites": suites}))
        return path

    state = load_deployment_inventory(write({"com.example.acme": record}))
    assert state.suites["com.example.acme"]["version"] == "1.0.0"
    cases = {
        "no suite for the dependency": ({}, False),
        "member without its mark": ({"com.example.acme": record}, False),
        "suite out of range": ({"com.example.acme": {**record, "version": "0.9.0"}}, True),
        "unknown field": ({"com.example.acme": {**record, "extra": 1}}, True),
        "member list differs": ({"com.example.acme": {**record, "members": {"required": [], "optional": []}}}, True),
        "description too long": ({"com.example.acme": {**record, "description": "x" * 4097}}, True),
        "configuration not a list": ({"com.example.acme": {**record, "configuration": {"region": "sul"}}}, True),
        "icon not text": ({"com.example.acme": {**record, "icon": 1}}, True),
    }
    for name, (suites, marked) in cases.items():
        with subtests.test(name), pytest.raises(ImproperlyConfigured):
            load_deployment_inventory(write(suites, marked=marked))
