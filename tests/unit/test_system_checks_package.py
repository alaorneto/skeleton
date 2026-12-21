"""skeleton.system.checks is a package, and every name the core or derived projects import stays there (#252)."""

import importlib

import pytest

PUBLIC = (
    "check_deployed_schema",
    "frozen_operations",
    "_frozen_operations",
    "record_contract_checks",
    "service_api_checks",
    "import_boundary_checks",
    "extension_consistency_checks",
    "undeclared_migration_dependencies",
    "undeclared_relations",
    "stored_secret_key_checks",
    "stored_secrets_without_keys",
    "encrypted_secret_checks",
    "postgresql_only_checks",
    # Kept for derived projects.
    "expected_policies",
    "shared_cache_checks",
    "KEYRINGS",
    "POSTGRESQL_ENGINE",
    "_canonical",
    "_sql_tokens",
    "_trigger_tokens",
    "_expected_sql",
    "_check_lifecycle",
    "_boundary_providers",
)


@pytest.mark.parametrize("name", PUBLIC)
def test_public_names_stay_importable(name):
    checks = importlib.import_module("skeleton.system.checks")
    assert hasattr(checks, name), name


def test_frozen_operations_keeps_its_old_name():
    from skeleton.system.checks import _expected_sql, _frozen_operations, expected_sql, frozen_operations

    assert frozen_operations is _frozen_operations and expected_sql is _expected_sql


def test_core_inventory_resolves_to_the_registered_specs_and_rejects_duplicates(monkeypatch):
    from django.apps import apps

    from skeleton.system import core_specs, registry

    tables = core_specs.declarations()
    assert len({table.key for table in tables}) == len(tables)
    for table in tables:
        assert table.resolve(apps) == registry.get_spec(table.key)
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setattr(core_specs, "declarations", lambda: (tables[0], tables[0]))
    with pytest.raises(ValueError, match="Duplicate table specification"):
        registry.register_core_specs()


def test_incomplete_contract_preserves_diagnostic_order_and_severity(monkeypatch):
    from types import SimpleNamespace

    from django.core.checks import Error, Warning
    from django.core.exceptions import ValidationError

    from skeleton.system.checks import contract
    from skeleton.system.models import RecentAccess

    def invalid(manifest):
        raise ValidationError("invalid")

    manifest = SimpleNamespace(app_label="example")
    monkeypatch.setattr(contract, "all_apps", lambda: (manifest,))
    monkeypatch.setattr(contract, "all_specs", lambda: ())
    monkeypatch.setattr(contract, "dependency_problems", lambda: ["dependency"])
    monkeypatch.setattr(contract, "validate_documentation", invalid)
    monkeypatch.setattr(contract, "validate_presentation", invalid)
    monkeypatch.setattr(contract, "navigation_configuration_warnings", lambda app: ["navigation"])
    monkeypatch.setattr(
        contract, "settings", SimpleNamespace(MIDDLEWARE=[], DATABASES={"default": {"ATOMIC_REQUESTS": True}})
    )
    issues = contract.record_contract_checks(apps_registry=SimpleNamespace(get_models=lambda: [RecentAccess]))
    assert [(issue.id, type(issue), issue.obj, bool(issue.hint)) for issue in issues] == [
        ("skeleton.E002", Error, None, True),
        ("skeleton.E011", Error, None, False),
        ("skeleton.E012", Error, None, False),
        ("skeleton.E013", Error, None, False),
        ("skeleton.W059", Warning, None, True),
        ("skeleton.E009", Error, None, True),
        ("skeleton.E010", Error, None, True),
    ]
    assert "AppConfig.ready()" in issues[0].hint
    assert "runtime.administration.screens" in issues[4].hint
    assert "TenantContextMiddleware" in issues[5].hint
    assert "ATOMIC_REQUESTS" in issues[6].hint


def test_the_package_replaces_the_module():
    from pathlib import Path

    import skeleton.system.checks as checks

    root = Path(checks.__file__).parent
    assert Path(checks.__file__).name == "__init__.py" and not (root.parent / "checks.py").exists()
    assert {path.stem for path in root.glob("*.py")} >= {
        "contract",
        "environment",
        "service_api",
        "extensions",
        "frozen",
        "sqltext",
        "schema",
        "encryption",
    }
