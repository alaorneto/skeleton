"""First start of the agent (#652): configuration from the container variables and generation 0
installed from a signed release package, without adoption."""

import json
import os
import stat
from contextlib import nullcontext
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent.bootstrap import (  # noqa: E402
    BOOTSTRAP_PREFIX,
    container_config,
    install_initial,
    write_container_config,
    write_node_env,
)
from deployment_agent.service import DeploymentService  # noqa: E402
from deployment_agent.storage import AgentError, Store  # noqa: E402
from tests.unit.release_helpers import PUBLISHER, core_package, lock_for, make_wheel, private_key  # noqa: E402
from tests.unit.test_agent_release_package import LINUX, TARGET  # noqa: E402

pytestmark = pytest.mark.posix

RUNTIME = "postgres://skeleton_runtime:runtime-secret@db:5432/skeleton"
OWNER = "postgres://skeleton_owner:owner-secret@db:5432/skeleton"


def environ(tmp_path, **changes):
    values = {
        "SKELETON_AGENT_PRIVATE": str(tmp_path / "agent" / "private"),
        "SKELETON_AGENT_STATE": str(tmp_path / "agent" / "state"),
        "SKELETON_RELEASES": str(tmp_path / "releases"),
        "SKELETON_CONTROL": str(tmp_path / "control"),
        "SKELETON_CONTROL_STATE": str(tmp_path / "control-state"),
        "SKELETON_AGENT_PROJECT": str(tmp_path / "project"),
        "SKELETON_RUNTIME_DATABASE_URL": RUNTIME,
        "SKELETON_MIGRATION_DATABASE_URL": OWNER,
        "SKELETON_AGENT_PUBLISHER": PUBLISHER,
        "SKELETON_AGENT_PUBLISHER_KEY": str(tmp_path / "publisher.pub.pem"),
        "SKELETON_BUNDLED_APPS": "calendar,ledger",
        "SKELETON_ENABLE_EXAMPLE_APP": "true",
        "SKELETON_INSTANCE_DB": "/instance/instance.sqlite3",
    }
    values.update(changes)
    return values


# --------------------------------------------------------------------------- configuration


def test_the_configuration_comes_from_the_variables(tmp_path):
    values, files = container_config(environ(tmp_path, SKELETON_AGENT_SOURCE="org/repo"))
    assert values["backend"] == "directory" and values["approved_publishers"] == {
        PUBLISHER: str(tmp_path / "publisher.pub.pem")
    }
    assert values["catalogue_sources"] == [{"id": "official", "github": "org/repo", "publisher": PUBLISHER}]
    assert "commands" not in values  # The lifecycle goes through service_control only (#932).
    assert set(values["service_control"]) == {"control_root", "state_root"}
    assert "MIGRATION_DATABASE_URL" not in files["runtime.env"] and "owner-secret" not in files["runtime.env"]
    assert "owner-secret" in files["migration.env"] and "runtime-secret" not in files["migration.env"]
    for name in ("runtime.env", "migration.env", "build.env"):
        assert "SKELETON_BUNDLED_APPS=calendar,ledger" in files[name]
    # Billing only at runtime, where its keyring lives; the build and migration checks would fail E037.
    with_billing = container_config(environ(tmp_path, SKELETON_BILLING_ENABLED="true"))[1]
    assert "SKELETON_BILLING_ENABLED=true" in with_billing["runtime.env"]
    assert "BILLING" not in with_billing["migration.env"] + with_billing["build.env"]
    assert "SKELETON_INSTANCE_DB=/instance/instance.sqlite3" in files["runtime.env"]


def test_the_retired_first_party_apps_reach_every_profile(tmp_path, subtests):
    """Without them the owner phases see the retired apps' tables as unclassified (#1522)."""
    for case, mode in (("standalone", ""), ("cluster, as compose.yaml", "cluster")):
        with subtests.test(case=case):
            changes = {"SKELETON_INSTANCE_MODE": mode, "SKELETON_BUNDLED_RETAINED": "support"}
            files = container_config(environ(tmp_path, **changes))[1]
            for name in ("runtime.env", "migration.env", "build.env"):
                assert "SKELETON_BUNDLED_RETAINED=support\n" in files[name], name
    with subtests.test(case="unset"):
        assert "RETAINED" not in "".join(container_config(environ(tmp_path))[1].values())


def test_the_official_publisher_is_the_default_and_a_fork_replaces_it(tmp_path, subtests):
    from deployment_agent.bootstrap import OFFICIAL_PUBLISHER, OFFICIAL_PUBLISHER_KEY, OFFICIAL_SOURCE

    defaults = environ(tmp_path)
    for name in ("SKELETON_AGENT_PUBLISHER", "SKELETON_AGENT_PUBLISHER_KEY"):
        del defaults[name]
    with subtests.test(case="official"):
        values, _files = container_config(defaults)
        assert values["approved_publishers"] == {OFFICIAL_PUBLISHER: OFFICIAL_PUBLISHER_KEY}
        assert values["catalogue_sources"] == [
            {"id": "official", "github": OFFICIAL_SOURCE, "publisher": OFFICIAL_PUBLISHER}
        ]
    with subtests.test(case="fork"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_SOURCE="fork/repo"))
        assert values["approved_publishers"] == {PUBLISHER: str(tmp_path / "publisher.pub.pem")}
        assert values["catalogue_sources"][0]["github"] == "fork/repo"
    with subtests.test(case="empty, as Compose passes an unset variable"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_SOURCE=""))
        assert values["catalogue_sources"][0]["github"] == OFFICIAL_SOURCE
    with subtests.test(case="no source"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_SOURCE="none"))
        assert "catalogue_sources" not in values


def test_missing_or_unsafe_variables_are_refused(tmp_path, subtests):
    for case, changes, code in (
        ("no owner", {"SKELETON_MIGRATION_DATABASE_URL": ""}, "missing_bootstrap_variable"),
        ("relative publisher key", {"SKELETON_AGENT_PUBLISHER_KEY": "keys/p.pem"}, "invalid_bootstrap_path"),
        ("relative path", {"SKELETON_RELEASES": "releases"}, "invalid_bootstrap_path"),
        ("shell in a value", {"SKELETON_BUNDLED_APPS": "calendar $(id)"}, "invalid_bootstrap_value"),
    ):
        with subtests.test(case=case):
            with pytest.raises(AgentError) as error:
                container_config(environ(tmp_path, **changes))
            assert error.value.code == code


def test_written_private_and_loadable_and_the_token_is_kept(tmp_path):
    from deployment_agent.config import Config

    (tmp_path / "publisher.pub.pem").write_text("key")
    variables = environ(tmp_path)
    path = write_container_config(variables)
    for name in ("agent.json", "runtime.env", "migration.env", "build.env"):
        assert stat.S_IMODE((path.parent / name).stat().st_mode) == 0o600
    token = (tmp_path / "control" / "agent.token").read_text()
    assert len(token) == 64 and stat.S_IMODE((tmp_path / "control" / "agent.token").stat().st_mode) == 0o640
    before = path.read_text()
    write_container_config(variables)  # The same variables: nothing changes (#1237 rewrites only changes).
    assert path.read_text() == before and (tmp_path / "control" / "agent.token").read_text() == token
    config = Config.load(path)
    assert config["service_control"]["control_root"] == str(tmp_path / "control" / "services")


def test_the_code_volume_becomes_agent_root_when_it_exists(tmp_path, subtests):
    code = tmp_path / "agent" / "code"
    with subtests.test(case="no volume mounted"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_CODE=str(code)))
        assert "agent_root" not in values
    code.mkdir(parents=True)
    with subtests.test(case="volume mounted"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_CODE=str(code)))
        assert values["agent_root"] == str(code)
    with subtests.test(case="empty, as Compose passes an unset variable: the default path"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_CODE=""))
        assert values.get("agent_root") == ("/agent/code" if Path("/agent/code").is_dir() else None)
    with subtests.test(case="switched off"):
        values, _files = container_config(environ(tmp_path, SKELETON_AGENT_CODE="none"))
        assert "agent_root" not in values
    with subtests.test(case="relative"):
        with pytest.raises(AgentError) as error:
            container_config(environ(tmp_path, SKELETON_AGENT_CODE="agent/code"))
        assert error.value.code == "invalid_bootstrap_path"


def test_an_existing_configuration_gains_agent_root_and_what_the_environment_changed(tmp_path):
    """Installations from before #772 gain agent_root; a changed variable reaches agent.json (#1237)."""
    from deployment_agent.config import Config

    (tmp_path / "publisher.pub.pem").write_text("key")
    code = tmp_path / "agent" / "code"
    variables = environ(tmp_path, SKELETON_AGENT_CODE=str(code))
    path = write_container_config(variables)  # Written before the volume existed: no agent_root.
    before = json.loads(path.read_text())
    assert "agent_root" not in before
    code.mkdir()
    write_container_config({**variables, "SKELETON_PUBLIC_HOST": "changed.example"})
    after = json.loads(path.read_text())
    assert after == {**before, "agent_root": str(code), "health_host": "changed.example"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert Config.load(path)["agent_root"] == str(code)
    # Never replaced once there, not even by another volume path.
    other = tmp_path / "other-code"
    other.mkdir()
    write_container_config({**variables, "SKELETON_AGENT_CODE": str(other)})
    assert json.loads(path.read_text())["agent_root"] == str(code)


def started(tmp_path, **changes):
    (tmp_path / "publisher.pub.pem").write_text("key")
    return write_container_config(environ(tmp_path, **changes))


def private(tmp_path, name):
    return tmp_path / "agent" / "private" / name


def test_a_new_password_reaches_the_environment_files_on_the_next_start(tmp_path, capsys):
    """Change the variable, restart the agent: the files follow, and the event names them only (#1237)."""
    from deployment_agent.config import Config

    path = started(tmp_path)
    capsys.readouterr()
    new_runtime = RUNTIME.replace("runtime-secret", "rotated-runtime-secret")
    write_container_config(environ(tmp_path, SKELETON_RUNTIME_DATABASE_URL=new_runtime))
    assert "rotated-runtime-secret" in private(tmp_path, "runtime.env").read_text()
    assert stat.S_IMODE(private(tmp_path, "runtime.env").stat().st_mode) == 0o600
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    [event] = [event for event in events if event["event"] == "agent.config_reconciled"]
    assert event["changed"] == ["runtime.env"] and event["kept"] == []
    assert "secret" not in json.dumps(events)
    record = json.loads(private(tmp_path, "config-reconcile.json").read_text())
    assert record["changed"] == ["runtime.env"] and "secret" not in json.dumps(record)
    Config.load(path)
    # Nothing changed: nothing is written and no event says so.
    write_container_config(environ(tmp_path, SKELETON_RUNTIME_DATABASE_URL=new_runtime))
    assert "agent.config_reconciled" not in capsys.readouterr().err


def test_a_key_edited_by_hand_is_kept(tmp_path):
    path = started(tmp_path, SKELETON_PUBLIC_HOST="first.example")
    values = json.loads(path.read_text())
    values["health_host"] = "by-hand.example"
    path.write_text(json.dumps(values))
    write_container_config(environ(tmp_path, SKELETON_PUBLIC_HOST="second.example"))
    assert json.loads(path.read_text())["health_host"] == "by-hand.example"
    record = json.loads(private(tmp_path, "config-reconcile.json").read_text())
    assert record["kept"] == ["health_host"]
    # A key the environment stops giving goes only when nobody changed it.
    write_container_config({key: value for key, value in environ(tmp_path).items()})
    assert json.loads(path.read_text())["health_host"] == "by-hand.example"


def test_a_key_the_environment_no_longer_gives_goes(tmp_path):
    path = started(tmp_path, SKELETON_PUBLIC_HOST="first.example")
    write_container_config(environ(tmp_path))
    assert "health_host" not in json.loads(path.read_text())


def test_a_configuration_from_before_the_origin_record_keeps_what_differs(tmp_path):
    path = started(tmp_path, SKELETON_PUBLIC_HOST="first.example")
    private(tmp_path, "config-origin.json").unlink()  # As an agent.json written before #1237.
    new_runtime = RUNTIME.replace("runtime-secret", "rotated-runtime-secret")
    write_container_config(
        environ(tmp_path, SKELETON_PUBLIC_HOST="second.example", SKELETON_RUNTIME_DATABASE_URL=new_runtime)
    )
    assert json.loads(path.read_text())["health_host"] == "first.example"  # Maybe edited by hand.
    assert "rotated-runtime-secret" in private(tmp_path, "runtime.env").read_text()  # Nobody writes these.


@pytest.mark.parametrize(
    "changes",
    [
        {"SKELETON_RUNTIME_DATABASE_URL": ""},
        {"SKELETON_RUNTIME_DATABASE_URL": "postgres://a:b c@db/x"},
        {"SKELETON_MIGRATION_DATABASE_URL": RUNTIME},  # The agent's own check refuses one credential for both.
    ],
)
def test_an_invalid_value_keeps_the_previous_configuration_and_the_agent_starts(tmp_path, changes):
    from deployment_agent.config import Config
    from deployment_agent.reconcile import last_reconcile

    path = started(tmp_path)
    before = {name: private(tmp_path, name).read_bytes() for name in ("agent.json", "runtime.env", "migration.env")}
    assert write_container_config(environ(tmp_path, **changes)) == path
    assert {name: private(tmp_path, name).read_bytes() for name in before} == before
    config = Config.load(path)
    shown = last_reconcile(config)
    assert shown["error"] and "secret" not in json.dumps(shown)
    if changes.get("SKELETON_RUNTIME_DATABASE_URL") == "":
        assert shown["variable"] == "SKELETON_RUNTIME_DATABASE_URL"


def test_the_first_start_still_refuses_an_invalid_value(tmp_path):
    (tmp_path / "publisher.pub.pem").write_text("key")
    with pytest.raises(AgentError):
        write_container_config(environ(tmp_path, SKELETON_RUNTIME_DATABASE_URL=""))


# --------------------------------------------------------------------------- the first installation


def signed_release(tmp_path, *, environment=LINUX, publisher=PUBLISHER):
    from skeleton.system.packages import build_release

    private = tmp_path / "keys" / f"{publisher}.pem"
    private.parent.mkdir(parents=True, exist_ok=True)
    if not private.exists():
        private_key(private)
    core = core_package(tmp_path / f"core-{publisher}", private, publisher=publisher)
    wheels = [
        make_wheel(tmp_path / "w", "Django", "6.1.3", files={"django/__init__.py": ""}),
        make_wheel(tmp_path / "w", "asgiref", "3.12.1"),
    ]
    lock = lock_for(tmp_path / f"lock-{publisher}.txt", wheels)
    target = {"id": "cp314-linux-x86_64", "environment": environment, "lock": lock, "wheels": wheels}
    return build_release(core, tmp_path / f"release-{publisher}.skapp", private, targets=[target])


class Backend:
    """A fake backend: records the management commands, never runs pip or Django."""

    def __init__(self, config, *, fail_on=None):
        self.config = config
        self.commands = []
        self.fail_on = fail_on

    def logging_to(self, operation_id):
        from deployment_agent.storage import identifier

        identifier(operation_id)  # The real backend refuses anything but a UUID (invalid_uuid).
        return nullcontext()

    def target_environment(self):
        return dict(TARGET)

    def prepare(self, release):
        (Path(release) / ".venv" / "bin").mkdir(parents=True)

    def manage(self, release, arguments, profile, *, code="management_command_failed"):
        self.commands.append(([str(argument) for argument in arguments][0], profile))
        if self.fail_on and arguments[0] == self.fail_on:
            raise AgentError(code, 409)

    def export_infrastructure(self, release, destination):
        Path(destination).write_text("{}")

    def cutover(self, release):
        active = Path(self.config["active_link"])
        active.symlink_to(release, target_is_directory=True)


def service_for(tmp_path, **backend):
    (tmp_path / "keys").mkdir(parents=True, exist_ok=True)
    _private, public = private_key(tmp_path / "keys" / f"{PUBLISHER}.pem")
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True, exist_ok=True)
    (project / "manage.py").write_text("")
    (tmp_path / "wheelhouse").mkdir(exist_ok=True)
    (tmp_path / "operator.lock").write_text("")
    service = DeploymentService.__new__(DeploymentService)
    service.store = Store(tmp_path / "journal")
    service.worker = None
    service._drift = None
    service.config = {
        "storage_root": str(service.store.root),
        "releases_root": str(tmp_path / "releases"),
        "active_link": str(tmp_path / "releases" / "current"),
        "project_root": str(project),
        "project_paths": ["manage.py", "config"],
        "requirements_lock": str(tmp_path / "operator.lock"),
        "wheelhouse": str(tmp_path / "wheelhouse"),
        "approved_publishers": {PUBLISHER: public},
        "max_upload_bytes": 64 * 1024 * 1024,
    }
    service.backend = Backend(service.config, **backend)
    return service


def test_install_from_a_signed_release_then_nothing_more(tmp_path):
    service = service_for(tmp_path)
    package = str(signed_release(tmp_path))
    result = install_initial(service, release_file=package)
    assert result["state"] == "installed" and result["generation"] == 0
    assert result["core"]["origin"] == "installed" and result["core"]["version"] == "0.6.0"
    state = service.state()
    active = Path(service.config["active_link"])
    assert active.is_symlink() and str(active.resolve()) == state["release"]
    assert state["inventory"]["core"]["digest"] == result["core"]["digest"]
    assert Path(state["release"]).name.startswith(BOOTSTRAP_PREFIX)
    assert service.backend.commands[:4] == [
        ("check", "build"),
        ("collectstatic", "build"),
        ("migrate", "migration"),
        ("sync_table_catalog", "migration"),
    ]
    assert ("check_skeleton_schema", "migration") in service.backend.commands
    assert ("sync_deployment_state", "migration") in service.backend.commands
    inventory_text = (Path(state["release"]) / "inventory.json").read_text()
    assert "owner-secret" not in inventory_text and "MIGRATION_DATABASE_URL" not in inventory_text
    count = len(service.backend.commands)
    again = install_initial(service, release_file=package)
    assert again == {"state": "installed", "generation": 0} and len(service.backend.commands) == count


def test_an_interrupted_first_start_leaves_no_active_pointer_and_starts_again(tmp_path):
    service = service_for(tmp_path, fail_on="migrate")
    package = str(signed_release(tmp_path))
    with pytest.raises(AgentError) as error:
        install_initial(service, release_file=package)
    assert error.value.code == "migration_failed"
    active = Path(service.config["active_link"])
    assert not active.exists() and not active.is_symlink()
    assert not (service.store.root / "active.json").exists()
    assert list((tmp_path / "releases").glob(f"{BOOTSTRAP_PREFIX}-*"))
    service.backend.fail_on = None
    assert install_initial(service, release_file=package)["state"] == "installed"
    left = [
        path
        for path in (tmp_path / "releases").glob(f"{BOOTSTRAP_PREFIX}-*")
        if path.is_dir() and not path.is_symlink()
    ]
    assert len(left) == 1  # The partial release was removed before the new one.


def test_crash_after_freeze_and_between_cutover_and_active_recovers_cleanly(tmp_path, monkeypatch):
    # Crash after freeze (0555 top dir) -> next bootstrap discards frozen partial dir and succeeds (#920).
    service = service_for(tmp_path / "after-freeze")
    package = str(signed_release(tmp_path / "after-freeze"))
    real_cutover = service.backend.cutover

    def fail_cutover(release):
        raise RuntimeError("boom after freeze")

    service.backend.cutover = fail_cutover
    with pytest.raises(RuntimeError, match="boom after freeze"):
        install_initial(service, release_file=package)
    service.backend.cutover = real_cutover
    assert install_initial(service, release_file=package)["state"] == "installed"

    # Crash between cutover and _write_active -> next bootstrap completes _write_active idempotently (#920).
    service2 = service_for(tmp_path / "after-cutover")
    package2 = str(signed_release(tmp_path / "after-cutover"))
    real_write_active = service2._write_active

    def fail_write_active(*args, **kwargs):
        raise RuntimeError("boom after cutover")

    monkeypatch.setattr(service2, "_write_active", fail_write_active)
    with pytest.raises(RuntimeError, match="boom after cutover"):
        install_initial(service2, release_file=package2)
    assert Path(service2.config["active_link"]).is_symlink()
    assert not (service2.store.root / "active.json").exists()
    monkeypatch.setattr(service2, "_write_active", real_write_active)
    recovered = install_initial(service2, release_file=package2)
    assert recovered["state"] == "installed" and recovered["generation"] == 0
    assert (service2.store.root / "active.json").exists()


def test_untrusted_or_unusable_packages_are_refused_before_any_migration(tmp_path, subtests):
    service = service_for(tmp_path)
    with subtests.test(case="publisher not approved"):
        with pytest.raises(AgentError) as error:
            install_initial(service, release_file=str(signed_release(tmp_path, publisher="other-publisher")))
        assert error.value.code == "package_verification_failed"
    with subtests.test(case="tampered package"):
        tampered = tmp_path / "tampered.skapp"
        data = bytearray(Path(signed_release(tmp_path)).read_bytes())
        data[len(data) // 2] ^= 0xFF
        tampered.write_bytes(bytes(data))
        with pytest.raises(AgentError):
            install_initial(service, release_file=str(tampered))
    with subtests.test(case="no target for this server"):
        arm = {**LINUX, "platform_machine": "aarch64"}
        other = service_for(tmp_path / "arm")
        with pytest.raises(AgentError) as error:
            install_initial(other, release_file=str(signed_release(tmp_path / "arm", environment=arm)))
        assert error.value.code == "release_target_unavailable"
    with subtests.test(case="a component package is not a release package"):
        private = tmp_path / "keys" / f"{PUBLISHER}.pem"
        core = core_package(tmp_path / "plain", private)
        with pytest.raises(AgentError) as error:
            install_initial(service, release_file=str(core))
        assert error.value.code == "release_package_required"
    assert ("migrate", "migration") not in service.backend.commands
    assert not Path(service.config["active_link"]).is_symlink()


def test_an_existing_active_pointer_is_never_overwritten(tmp_path):
    service = service_for(tmp_path)
    (tmp_path / "releases").mkdir()
    (tmp_path / "releases" / "current").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(AgentError) as error:
        install_initial(service, release_file=str(signed_release(tmp_path)))
    assert error.value.code == "initial_active_pointer_conflict"


def test_the_cli_offers_bootstrap():
    from deployment_agent.__main__ import build_parser

    options = build_parser().parse_args(["--config", "/x.json", "bootstrap", "--version", "0.6.0"])
    assert (options.command, options.version, options.release_file) == ("bootstrap", "0.6.0", None)
    assert json.dumps(os.environ.get("NOTHING", "")) == '""'


# --------------------------------------------------------------------------- cluster (#678, #685)


def test_a_candidate_node_gets_the_cluster_key_and_the_drain_marker(tmp_path):
    values, files = container_config(
        environ(
            tmp_path,
            SKELETON_NODE_ID="node-a",
            SKELETON_CLUSTER_URL="https://node-a.internal:9443",  # Of earlier versions (#938): ignored.
            SKELETON_CLUSTER_PREFERRED="true",
        )
    )
    # No address, certificate or secret: the agents talk through the bus in PostgreSQL (#938).
    assert values["cluster"] == {"node_id": "node-a", "role": "candidate", "preferred": True}
    assert values["drain_marker"] == str(tmp_path / "control" / "drain") and values["drain_grace"] == 20
    assert OWNER in files["migration.env"]


def test_a_node_installed_by_the_setup_becomes_the_first_node_of_a_cluster(tmp_path):
    """#1520: the next start on the same volumes takes the data server and the cluster from compose.yaml."""
    config_path = started(tmp_path)
    assert "cluster" not in json.loads(config_path.read_text())
    owner = OWNER.replace("@db:", "@data.example.test:")
    variables = environ(
        tmp_path,
        SKELETON_NODE_ID="node-one",
        SKELETON_CLUSTER_PREFERRED="true",
        SKELETON_INSTANCE_MODE="cluster",
        SKELETON_RUNTIME_DATABASE_URL=RUNTIME.replace("@db:", "@data.example.test:"),
        SKELETON_MIGRATION_DATABASE_URL=owner,
        DJANGO_SECRET_KEY="kept-from-the-setup",
    )
    del variables["SKELETON_INSTANCE_DB"]  # compose.yaml mounts no instance volume.
    assert write_container_config(variables) == config_path
    values = json.loads(config_path.read_text())
    assert values["cluster"] == {"node_id": "node-one", "role": "candidate", "preferred": True}
    assert values["drain_marker"]
    runtime = (config_path.parent / "runtime.env").read_text()
    assert "@data.example.test:" in runtime and "@db:" not in runtime
    assert "SKELETON_INSTANCE_MODE=cluster" in runtime and "SKELETON_INSTANCE_DB" not in runtime
    assert "DJANGO_SECRET_KEY=kept-from-the-setup" in runtime
    assert owner in (config_path.parent / "migration.env").read_text()


def test_a_node_with_the_shared_configuration_keeps_no_address_in_its_files(tmp_path):
    """#1528: the URL, the billing switch and the rest are in the node's copy; the apps go to the services."""
    variables = environ(tmp_path, SKELETON_NODE_ID="node-a")
    variables.update(
        SKELETON_INSTANCE_MODE="replicated",
        SKELETON_INSTANCE_DB="/instance/instance.sqlite3",
        SKELETON_INSTANCE_KEY_FILE="/instance/keys/master.key",
        SKELETON_BUNDLED_APPS="calendar,ledger",
        SKELETON_BILLING_ENABLED="true",
        SKELETON_CONTROL=str(tmp_path / "control"),
    )
    _, files = container_config(variables)
    for name in ("runtime.env", "migration.env", "build.env"):
        assert "SKELETON_INSTANCE_MODE=replicated\n" in files[name] and "SKELETON_BUNDLED_APPS=" in files[name], name
    assert "DATABASE_URL" not in files["runtime.env"] and "BILLING" not in files["runtime.env"]
    (tmp_path / "control").mkdir(exist_ok=True)
    write_node_env(variables)
    node = (tmp_path / "control" / "node.env").read_text()
    assert (
        "SKELETON_BUNDLED_APPS=calendar,ledger\n" in node
        and f"SKELETON_NODE_ID={variables['SKELETON_NODE_ID']}" in node
    )
    assert "BILLING" not in node and "URL" not in node
    write_node_env({**variables, "SKELETON_INSTANCE_MODE": "cluster"})
    assert not (tmp_path / "control" / "node.env").exists()
    for name in ("SKELETON_NODE_ID", "SKELETON_INSTANCE_DB"):
        with pytest.raises(AgentError) as refused:
            container_config({**variables, name: ""})
        assert refused.value.details == {"variable": name}


def test_a_follower_has_no_owner_and_coordinates_with_its_own_role(tmp_path):
    follower = {
        "SKELETON_NODE_ID": "node-b",
        "SKELETON_AGENT_ROLE": "follower",
        "SKELETON_COORDINATION_DATABASE_URL": "postgres://skeleton_agent:agent-secret@db:5432/skeleton",
    }
    with pytest.raises(AgentError, match="follower_has_owner"):
        container_config(environ(tmp_path, **follower))
    values, files = container_config(environ(tmp_path, **follower, SKELETON_MIGRATION_DATABASE_URL=""))
    assert "MIGRATION_DATABASE_URL" not in files["migration.env"]
    assert (
        files["coordination.env"]
        == "COORDINATION_DATABASE_URL=postgres://skeleton_agent:agent-secret@db:5432/skeleton\n"
    )
    assert values["cluster"]["coordination_env_file"].endswith("coordination.env")


def test_in_cluster_mode_the_profiles_carry_the_instance_configuration_quoted(tmp_path):
    from deployment_agent.config import read_environment

    secret = "a$b'c\"d " + "x" * 50
    _, files = container_config(
        environ(tmp_path, SKELETON_INSTANCE_MODE="cluster", DJANGO_SECRET_KEY=secret, DATABASE_URL=RUNTIME)
    )
    runtime = tmp_path / "runtime.env"
    runtime.write_text(files["runtime.env"])
    runtime.chmod(0o600)
    parsed = read_environment(runtime)
    assert parsed["DJANGO_SECRET_KEY"] == secret and parsed["SKELETON_INSTANCE_MODE"] == "cluster"
    assert files["runtime.env"].count("DATABASE_URL=") == 1  # The runtime URL of the agent's own variable.
    assert (
        "SKELETON_INSTANCE_MODE=cluster" in files["migration.env"] and "DJANGO_SECRET_KEY" not in files["migration.env"]
    )


def test_the_rehearsal_database_comes_from_both_variables_into_a_private_file(tmp_path, subtests):
    """#1010: the sibling database of the rehearsal, never in agent.json itself."""
    owner = "postgres://skeleton_owner:o@db:5432/skeleton_rehearsal"
    runtime = "postgres://skeleton_runtime:r@db:5432/skeleton_rehearsal"
    with subtests.test(case="not set"):
        values, files = container_config(environ(tmp_path))
        assert "rehearsal_env_file" not in values and "rehearsal.env" not in files
    with subtests.test(case="only one of the two"):
        values, files = container_config(environ(tmp_path, SKELETON_REHEARSAL_DATABASE_URL=owner))
        assert "rehearsal_env_file" not in values
    with subtests.test(case="both"):
        values, files = container_config(
            environ(tmp_path, SKELETON_REHEARSAL_DATABASE_URL=owner, SKELETON_REHEARSAL_RUNTIME_DATABASE_URL=runtime)
        )
        assert values["rehearsal_env_file"].endswith("rehearsal.env")
        assert f"REHEARSAL_DATABASE_URL={owner}" in files["rehearsal.env"]
        assert owner not in str(values)
