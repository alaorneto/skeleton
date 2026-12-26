"""``runtime.requirements``: what an app needs from the instance, in the manifest and in the verdict (#1546)."""

import json

import pytest
from cryptography.fernet import Fernet

from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.packaging.manifest import INSTANCE_REQUIREMENTS_CORE_MINIMUM
from skeleton_protocol.requirements import APP_KEYRING, declared, evaluate, setting_state, unmet
from tests.unit.test_packages import signed_app  # noqa: F401

KEYRING = {"setting": APP_KEYRING, "reason": "Cifra o token de cada conta."}
SECRETS = [
    {"name": "client_secret", "label": "Segredo do cliente", "scope": "instance"},
    {"name": "api_token", "label": "Token da organização"},
]


def manifest(name="acme_provider", **runtime):
    value = manifest_template(app_id=f"org.test.{name}", app_label=name, package_name=name, publisher="test-publisher")
    value["runtime"].update(runtime)
    return json.loads(canonical_json(value))


def test_the_three_kinds_are_accepted():
    entries = [
        KEYRING,
        {"setting": "EMAIL_URL", "level": "recommended", "reason": "Envia os lembretes por email."},
        {"environment": "ACME_LAB_REGION", "reason": "Região do laboratório."},
        {"secret": "client_secret", "reason": "Autentica a plataforma no provedor."},
    ]
    accepted = validate_manifest(manifest(secret_fields=SECRETS, requirements=entries))
    assert accepted["runtime"]["requirements"] == entries


@pytest.mark.parametrize(
    "entries",
    [
        [],
        "APP_SECRET_ENCRYPTION_KEYS",
        [{"reason": "Sem dizer o quê."}],
        [{**KEYRING, "environment": "ACME_LAB_REGION"}],  # Two kinds.
        [{**KEYRING, "value": "x"}],  # A manifest never carries a value.
        [KEYRING, KEYRING],
        [{"setting": APP_KEYRING}],  # Without the reason the operator has nothing to go by.
        [{**KEYRING, "reason": "a\nb"}],
        [{**KEYRING, "reason": "x" * 301}],
        [{**KEYRING, "level": "optional"}],
        [{"setting": "NOT_IN_THE_CATALOG", "reason": "x"}],
        [{"environment": "EMAIL_URL", "reason": "x"}],  # It is a setting.
        [{"environment": "DJANGO_SETTINGS_MODULE", "reason": "x"}],
        [{"environment": "PATH", "reason": "x"}],
        [{"environment": "LD_PRELOAD", "reason": "x"}],
        [{"environment": "PYTHONPATH", "reason": "x"}],
        [{"environment": "MIGRATION_DATABASE_URL", "reason": "x"}],
        [{"environment": "ACME_API_TOKEN", "reason": "x"}],  # A credential is a secret, never a variable.
        [{"environment": "acme_region", "reason": "x"}],
        [{"secret": "api_token", "reason": "x"}],  # Of each organization: nobody fills it for the instance.
        [{"secret": "unknown", "reason": "x"}],
        [{"environment": f"ACME_VALUE_{number}", "reason": "x"} for number in range(17)],
    ],
)
def test_anything_else_is_refused(entries):
    with pytest.raises(PackageError):
        validate_manifest(manifest(secret_fields=SECRETS, requirements=entries))


def test_the_built_package_asks_for_the_core_that_reads_it(signed_app, tmp_path):  # noqa: F811
    from skeleton.system.packages import build_package, validate_package
    from skeleton.versioning import version_satisfies

    value = json.loads(signed_app["manifest"].read_text(encoding="utf-8"))
    value["runtime"]["requirements"] = [KEYRING]
    signed_app["manifest"].write_bytes(canonical_json(value))
    package = build_package(signed_app["root"], signed_app["manifest"], tmp_path / "a.skapp", signed_app["private"])
    published = validate_package(package, signed_app["trust"]).manifest["compatibility"]["skeleton"]
    assert version_satisfies(INSTANCE_REQUIREMENTS_CORE_MINIMUM, published)
    assert not version_satisfies("0.45.1", published)


def verdict(*manifests, variables=None, **settings):
    return evaluate(manifests, settings.get, (variables or {}).get)


def test_storing_a_credential_implies_the_keyring_even_in_an_old_package():
    for runtime in ({"secret_fields": SECRETS[1:]}, {"inbound_webhooks": [{"code": "status", "label": "Status"}]}):
        (row,) = verdict(manifest(**runtime))
        assert (row["setting"], row["level"], row["state"]) == (APP_KEYRING, "required", "missing")
    assert declared(manifest()) == [] and verdict(manifest()) == []
    # Saying it is only recommended does not change what the keyring is for.
    weak = manifest(secret_fields=SECRETS[1:], requirements=[{**KEYRING, "level": "recommended"}])
    assert [entry["level"] for entry in declared(weak)] == ["required"]


def test_the_verdict_joins_the_apps_and_never_carries_a_value():
    key = Fernet.generate_key().decode()
    first = manifest("acme_first", requirements=[{**KEYRING, "level": "recommended", "reason": "Primeira."}])
    second = manifest("acme_second", requirements=[{**KEYRING, "reason": "Segunda."}])
    (row,) = verdict(first, second, **{APP_KEYRING: key})
    assert row["state"] == "met" and [app["app_id"] for app in row["apps"]] == [
        "org.test.acme_first",
        "org.test.acme_second",
    ]
    assert (row["level"], row["reason"]) == ("required", "Segunda.")  # The strictest one speaks.
    assert key not in json.dumps(row)
    (row,) = verdict(second, **{APP_KEYRING: "private-but-not-a-key"})
    assert row["state"] == "invalid" and "private-but" not in json.dumps(row)


def test_each_kind_is_judged_by_what_it_is():
    app = manifest(
        secret_fields=SECRETS,
        requirements=[
            {"setting": "SKELETON_BILLING_ENABLED", "reason": "Cobra pelo núcleo."},
            {"environment": "ACME_LAB_REGION", "reason": "Região."},
            {"secret": "client_secret", "reason": "Provedor."},
        ],
    )
    rows = {row["setting"]: row["state"] for row in verdict(app, SKELETON_BILLING_ENABLED="false")}
    assert rows == {
        APP_KEYRING: "missing",
        "SKELETON_BILLING_ENABLED": "missing",  # A switch that is off is not what the app asked for.
        "ACME_LAB_REGION": "missing",
        "client_secret": "pending",  # Only writable once the app is there: never a reason to refuse.
    }
    rows = verdict(app, SKELETON_BILLING_ENABLED="true", variables={"ACME_LAB_REGION": "sul"})
    assert [row["setting"] for row in unmet(rows)] == [APP_KEYRING]


def test_only_a_setting_nobody_fills_by_itself_can_be_required():
    """One with a value of the core or of the profile would read as missing while it works (#1546)."""
    import re
    from pathlib import Path

    from skeleton_protocol.instance.schema import BY_ENV
    from skeleton_protocol.requirements import SETTINGS

    assert SETTINGS <= set(BY_ENV)
    for name in ("SKELETON_REQUIRE_ADMIN_MFA", "SKELETON_DEFAULT_TIMEZONE", "SKELETON_FILES_BACKEND"):
        with pytest.raises(PackageError):
            validate_manifest(manifest(requirements=[{"setting": name, "reason": "x"}]))
        assert setting_state(name, None) == "unknown"
    source = Path(__file__).resolve().parents[2].joinpath("skeleton/conf/base.py").read_text(encoding="utf-8")
    for name in SETTINGS - {"EMAIL_URL"}:  # Without it production does not even start; elsewhere it is the console.
        assert re.search(rf'"{name}", default=(""|\[\]|False)\)', source), name


def test_what_a_later_core_adds_is_not_judged_here():
    app = manifest()
    app["runtime"]["requirements"] = [
        {"setting": "SETTING_OF_A_LATER_CORE", "reason": "x"},
        {"queue": "fast", "reason": "x"},
    ]
    (row,) = verdict(app)
    assert row["state"] == "unknown" and unmet([row]) == []


def test_the_registry_and_the_checks_read_the_same_declaration(monkeypatch, settings):
    from types import SimpleNamespace

    from skeleton.system.checks import app_integrations as checks

    def installed(value):
        from skeleton.system.app_registry import InstanceRequirement

        rows = tuple(InstanceRequirement(e["kind"], e["setting"], e["level"], e["reason"]) for e in declared(value))
        return SimpleNamespace(app_label=value["app_label"], canonical=value, requirements=rows)

    settings.APP_SECRET_ENCRYPTION_KEYS = []
    monkeypatch.delenv(APP_KEYRING, raising=False)
    monkeypatch.delenv("ACME_LAB_REGION", raising=False)
    region = {"environment": "ACME_LAB_REGION", "reason": "Região do laboratório."}
    email = {"setting": "SKELETON_ORGANIZATION_BASE_DOMAIN", "level": "recommended", "reason": "x"}
    monkeypatch.setattr(checks, "_apps", lambda: [installed(manifest(requirements=[KEYRING, region, email]))])
    problems = checks.instance_requirement_checks()
    assert [item.id for item in problems] == ["skeleton.W081"] * 2
    assert any("ACME_LAB_REGION" in item.msg and "Região do laboratório." in item.msg for item in problems)
    assert not any(item.is_serious() for item in problems)  # An older agent would undo an operation for it.
    monkeypatch.setenv("ACME_LAB_REGION", "sul")
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]  # From the project's own module.
    assert checks.instance_requirement_checks() == []
    settings.APP_SECRET_ENCRYPTION_KEYS = []
    monkeypatch.setenv(APP_KEYRING, Fernet.generate_key().decode())
    assert checks.instance_requirement_checks() == []

    field = SimpleNamespace(name="provider_token")
    model = SimpleNamespace(_meta=SimpleNamespace(app_label="acme_provider", label="acme_provider.Account"))
    monkeypatch.setattr("skeleton.common.crypto.encrypted_fields", lambda setting: [(model, field)])
    assert checks.undeclared_keyring_checks() == []
    monkeypatch.setattr(checks, "_apps", lambda: [installed(manifest(requirements=[region]))])
    assert [item.id for item in checks.undeclared_keyring_checks()] == ["skeleton.W080"]
