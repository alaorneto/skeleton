"""The agent looks at what the apps need from the instance before it starts anything (#1545, #1546)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from cryptography.fernet import Fernet  # noqa: E402

from deployment_agent import planning, requirements  # noqa: E402
from deployment_agent.backends import Backend  # noqa: E402
from deployment_agent.config import Config  # noqa: E402
from deployment_agent.storage import AgentError, Store, atomic_json  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation, write_private  # noqa: E402

pytestmark = pytest.mark.posix
ROOT = Path(__file__).resolve().parents[2]
KEYRING = "APP_SECRET_ENCRYPTION_KEYS"


def app(name="provider", **runtime):
    return {"kind": "app", "app_id": f"org.test.{name}", "name": name.title(), "version": "1.0.0", "runtime": runtime}


SECRETS = [{"name": "client_secret", "label": "Segredo", "scope": "instance"}]
WITH_SECRET = app(secret_fields=SECRETS, requirements=[{"secret": "client_secret", "reason": "Provedor."}])


def entry(manifest, state="installed"):
    return {"manifest": manifest, "state": state}


@pytest.fixture
def instance(tmp_path, monkeypatch, settings):
    """A setup-configured instance: the runtime profile of the agent has only the paths of the store."""
    from skeleton.instance.writer import write_setting

    monkeypatch.delenv(KEYRING, raising=False)
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "keys" / "master.key"))
    runtime = write_private(
        tmp_path / "runtime.env",
        f"SKELETON_INSTANCE_DB={tmp_path / 'instance.sqlite3'}\n"
        f"SKELETON_INSTANCE_KEY_FILE={tmp_path / 'keys' / 'master.key'}\n",
    )
    write_setting(settings.BASE_DIR, "default_from_email", "a@example.test", source="test")
    return SimpleNamespace(
        config={"runtime_env_file": runtime},
        write=lambda key, value: write_setting(settings.BASE_DIR, key, value, source="test"),
    )


def states(config, *manifests):
    return {row["setting"]: row["state"] for row in requirements.evaluate(config, manifests)}


def test_the_instance_is_read_as_the_web_will_read_it(instance, monkeypatch):
    assert states(instance.config, WITH_SECRET) == {KEYRING: "missing", "client_secret": "pending"}
    instance.write("app_secret_encryption_keys", Fernet.generate_key().decode())
    assert states(instance.config, WITH_SECRET)[KEYRING] == "met"  # Nothing had to restart.
    region = app(requirements=[{"environment": "ACME_LAB_REGION", "reason": "Região."}])
    monkeypatch.delenv("ACME_LAB_REGION", raising=False)
    assert states(instance.config, region) == {"ACME_LAB_REGION": "missing"}
    monkeypatch.setenv("ACME_LAB_REGION", "sul")
    assert states(instance.config, region) == {"ACME_LAB_REGION": "met"}


def test_an_instance_whose_apps_ask_nothing_is_not_even_read():
    assert requirements.evaluate({"runtime_env_file": "/missing/runtime.env"}, [app()]) == []


def test_only_what_the_plan_leaves_installed_is_asked():
    inventory = {"apps": [entry(app("old")), entry(app("gone")), entry(app("kept"), "schema_retained")]}
    new = {**app("old"), "version": "2.0.0"}
    left = requirements.target(inventory, [new, {"kind": "core", "version": "9"}], ["org.test.gone"])
    assert [(item["app_id"], item["version"]) for item in left] == [("org.test.old", "2.0.0")]


def refused(call, *args, **kwargs):
    with pytest.raises(AgentError) as raised:
        call(*args, **kwargs)
    return raised.value


@pytest.fixture
def preview(tmp_path, instance, monkeypatch):
    """The quick checks of a preview over a package set, without the package store."""

    def check(action, *manifests, app_ids=(), installed=(), configured=None):
        service = bare_service(
            tmp_path, inventory={"generation": 0, "core": {"version": "0.45.0"}, "apps": [entry(m) for m in installed]}
        )
        service.config.update(instance.config)
        if configured is not None:
            service.backend.configured_settings = lambda release, names: configured(None, release, names)
        packages = {str(index) * 64: SimpleNamespace(manifest=manifest) for index, manifest in enumerate(manifests)}
        monkeypatch.setattr(planning, "verified", lambda store, config, digest: packages[digest])
        monkeypatch.setattr(planning, "check_plan_dependencies", lambda *args, **kwargs: None)
        return planning.check_preview(service, action, list(packages), list(app_ids))

    return check


def test_the_preview_refuses_an_installation_the_instance_is_not_ready_for(preview, instance):
    error = refused(preview, "install", WITH_SECRET)
    assert error.code == "instance_requirements_unmet"
    (detail,) = error.details  # The secret can only be filled later: it is not a reason to refuse.
    assert detail["code"] == "requirement_setting_missing"
    assert (detail["setting"], detail["component"], detail["level"]) == (KEYRING, "Provider", "required")
    instance.write("app_secret_encryption_keys", Fernet.generate_key().decode())
    preview("install", WITH_SECRET)


def test_a_value_the_project_gives_itself_is_not_missing(preview, instance, monkeypatch):
    """The agent never reads the settings module of a project: the active release answers for it."""
    asked = []

    def answer(value):
        def configured(self, release, names):
            asked.append(list(names))
            if isinstance(value, AgentError):
                raise value
            return value

        return configured

    for value in ({KEYRING}, AgentError("configuration_check_failed", 409)):  # And no answer never refuses.
        preview("install", WITH_SECRET, configured=answer(value))
    assert asked == [[KEYRING]] * 2
    assert refused(preview, "install", WITH_SECRET, configured=answer(set())).code == "instance_requirements_unmet"
    instance.write("app_secret_encryption_keys", Fernet.generate_key().decode())
    preview("install", WITH_SECRET, configured=answer(set()))
    assert len(asked) == 3  # Nothing missing, nothing asked.


def test_a_removal_is_judged_by_the_apps_that_stay(preview):
    assert refused(preview, "uninstall", app_ids=["org.test.other"], installed=[WITH_SECRET, app("other")]).code == (
        "instance_requirements_unmet"
    )
    preview("uninstall", app_ids=["org.test.provider"], installed=[WITH_SECRET, app("other")])


def test_a_recommended_one_does_not_refuse(preview):
    preview("install", app(requirements=[{"setting": "EMAIL_URL", "level": "recommended", "reason": "Lembretes."}]))


def test_the_plan_tells_a_secret_only_when_it_is_new(instance):
    rows = requirements.evaluate(instance.config, [WITH_SECRET])
    assert [row["setting"] for row in requirements.plan_rows(rows, {"apps": []})] == ["client_secret", KEYRING]
    assert [row["setting"] for row in requirements.plan_rows(rows, {"apps": [entry(WITH_SECRET)]})] == [KEYRING]


def test_the_execution_asks_again_before_the_maintenance(tmp_path, instance):
    from deployment_agent.execution import execute as run
    from deployment_agent.storage import digest

    service = bare_service(tmp_path)
    service.config.update(instance.config)
    Path(service.config["releases_root"]).mkdir(parents=True, exist_ok=True)
    operation = journal_operation(service, tmp_path, state="queued")
    record = service.store.get("plans", operation["binding"]["plan_id"])
    record["inventory"]["apps"] = [entry(WITH_SECRET)]
    record["source_owned_digest"] = digest(service.state()["owned_files"])
    record["plan"] |= {"applied_migrations": [], "artifacts": []}
    service.store.put("plans", record["plan"]["id"], record)
    asked = []
    service.backend.configuration_checks = lambda release: asked.append(release)

    def attempt():
        service.store.put("operations", operation["id"], {**operation, "state": "queued", "events": []})
        run(service, operation["id"])
        result = service.store.get("operations", operation["id"])
        return result, [event["stage"] for event in result["events"]]

    result, stages = attempt()
    assert result["error"] == "instance_requirements_unmet" and "maintenance_entering" not in stages
    assert not Path(service.config["maintenance_marker"]).exists() and asked == []

    instance.write("app_secret_encryption_keys", Fernet.generate_key().decode())

    def check(release):
        raise AgentError("configuration_checks_failed", 409, details=[])

    service.backend.configuration_checks = check
    result, stages = attempt()
    assert result["error"] == "configuration_checks_failed" and "maintenance_entering" not in stages
    assert service.backend.drain.calls == []


def test_a_release_gets_the_variables_its_apps_declare_and_no_other(tmp_path, instance, monkeypatch):
    storage = tmp_path / "storage"
    storage.mkdir()
    values = {**instance.config, "storage_root": str(storage), "maintenance_marker": str(tmp_path / "marker")}
    values["migration_env_file"] = write_private(tmp_path / "migration.env", "MIGRATION_DATABASE_URL=postgres://o/x\n")
    release = tmp_path / "release"
    release.mkdir()
    region = app(requirements=[{"environment": "ACME_LAB_REGION", "reason": "Região."}])
    atomic_json(release / "inventory.json", {"apps": [entry(region)]}, 0o644)
    monkeypatch.setenv("ACME_LAB_REGION", "sul")
    monkeypatch.setenv("ACME_OTHER", "private")
    config = Config(values)
    assert config.environment("runtime", release)["ACME_LAB_REGION"] == "sul"
    assert "ACME_OTHER" not in config.environment("runtime", release)
    assert "ACME_LAB_REGION" not in config.environment("migration", release)


class RealRelease(Backend):
    """The scripts of the agent run by this interpreter over this checkout, with a production configuration."""

    def __init__(self, tmp_path, environment):
        store = Store(tmp_path / "store")
        super().__init__(
            {"runtime_env_file": write_private(tmp_path / "secrets.env", "SMTP_PASSWORD=hunter2-x\n")}, store
        )
        self.environment = environment

    def python(self, release, arguments, profile, *, code="release_command_failed"):
        assert profile == "runtime"
        result = subprocess.run(
            [sys.executable, *map(str, arguments)], cwd=ROOT, env=self.environment, capture_output=True, text=True
        )
        if result.returncode:
            print(result.stderr[-3000:])  # Only seen when the test fails.
            raise AgentError(code, 409)


@pytest.fixture
def production(tmp_path):
    from skeleton_protocol.instance.schema import BY_ENV

    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in BY_ENV and not name.startswith(("TEST_", "DJANGO_", "SKELETON_"))
    }
    return environment | {
        "DJANGO_SETTINGS_MODULE": "config.settings.production",
        "SKELETON_INSTANCE_DB": str(tmp_path / "absent.sqlite3"),
        "SKELETON_INSTANCE_KEY_FILE": str(tmp_path / "absent.key"),
        "SKELETON_PROJECT_ROOT": str(ROOT),
        "SKELETON_ENABLE_EXAMPLE_APP": "true",
        "DJANGO_SECRET_KEY": "a-long-secret-key-only-for-this-test-2026-abcdefghijklmnop",
        "DJANGO_ALLOWED_HOSTS": "app.example.test",
        # Nobody answers there: the checks before the approval never need the database.
        "DATABASE_URL": "postgres://runtime:pw@127.0.0.1:9/skeleton?sslmode=verify-full",
        "CACHE_URL": "rediscache://127.0.0.1:9/0",
        "EMAIL_URL": "smtp+tls://user:pw@mail.example.test:587",
        "DEFAULT_FROM_EMAIL": "app@example.test",
        "MFA_ENCRYPTION_KEYS": Fernet.generate_key().decode(),
        "SKELETON_PUBLIC_URL": "https://app.example.test",
        "PYTHONPATH": str(ROOT),
    }


def test_the_configuration_the_release_would_refuse_is_told_before(tmp_path, production):
    """The case of #1545: an app with secrets on an instance without the keyring, E066 after the migrations."""
    error = refused(RealRelease(tmp_path, production).configuration_checks, tmp_path)
    assert error.code == "configuration_checks_failed"
    found = {detail["component"]: detail for detail in error.details}
    assert "skeleton.E066" in found and all(detail["code"] == "configuration_error" for detail in error.details)
    assert "example_notes" in found["skeleton.E066"]["message"] and "Gerar chave" in found["skeleton.E066"]["hint"]
    ready = production | {KEYRING: Fernet.generate_key().decode()}
    try:
        RealRelease(tmp_path, ready).configuration_checks(tmp_path)
    except AgentError as other:
        assert "skeleton.E066" not in {detail["component"] for detail in other.details}


def test_the_reasons_of_a_check_never_carry_a_secret(tmp_path):
    backend = RealRelease(tmp_path, {})
    answer = {"errors": [{"id": "acme.E001", "message": "Senha hunter2-x recusada", "hint": ""}]}
    backend._script = lambda *args, **kwargs: answer
    (detail,) = refused(backend.configuration_checks, tmp_path).details
    assert "hunter2-x" not in json.dumps(detail) and detail["component"] == "acme.E001"
    backend._script = lambda *args, **kwargs: {"errors": []}
    assert backend.configuration_checks(tmp_path) is None


def test_a_message_cannot_carry_what_only_the_instance_store_holds(tmp_path, instance):
    """The setup keeps the secrets in the store of the instance: no file the redaction reads has them."""
    key = Fernet.generate_key().decode()
    instance.write("app_secret_encryption_keys", key)
    backend = RealRelease(tmp_path, {})
    backend.config = backend.config | instance.config
    message = "y" * 590 + f" {key} recusada"  # Across the cut of the screen: redacted first, cut after.
    backend._script = lambda *args, **kwargs: {"errors": [{"id": "acme.E001", "message": message, "hint": ""}]}
    (detail,) = refused(backend.configuration_checks, tmp_path).details
    assert key[:6] not in json.dumps(detail) and len(detail["message"]) <= 600


def test_the_release_says_which_settings_have_a_value(tmp_path, production):
    ready = RealRelease(tmp_path, production | {KEYRING: Fernet.generate_key().decode()})
    assert ready.configured_settings(tmp_path, [KEYRING, "SKELETON_BILLING_ENABLED"]) == {KEYRING}


def test_a_release_that_cannot_read_its_configuration_is_refused_too(tmp_path, production):
    broken = production | {"DJANGO_SETTINGS_MODULE": "config.settings.missing"}
    assert refused(RealRelease(tmp_path, broken).configuration_checks, uuid4()).code == "configuration_check_failed"


def test_only_errors_that_nobody_silenced_refuse(tmp_path, monkeypatch, settings):
    from django.core import checks

    from deployment_agent import configuration_probe

    settings.SILENCED_SYSTEM_CHECKS = ["acme.E002"]
    found = [
        checks.Error("Primeira\nlinha", hint="x" * 30_000, id="acme.E001"),
        checks.Error("Silenciado", id="acme.E002"),
        checks.Warning("Aviso", id="acme.W003"),
    ]
    monkeypatch.setattr(checks, "run_checks", lambda **options: found)
    monkeypatch.setattr(sys, "argv", ["probe", str(tmp_path / "out.json")])
    configuration_probe.main()
    (error,) = json.loads((tmp_path / "out.json").read_text())["errors"]
    assert error["id"] == "acme.E001" and error["message"] == "Primeira linha" and error["hint"] == ""
