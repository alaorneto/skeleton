"""First start of the agent: install the core from a signed release package, without adoption (#652).

Adoption (``initialize``) compares a core the operator installed by hand with a signed package.
A container deployment has no such core: on its first start the agent installs a **published**
release itself. ``install_initial`` takes the release package from a local file or from a
catalogue source (the latest version, or the one pinned), verifies it against
``approved_publishers`` before anything is extracted, builds generation 0 from ``project_root``
(the project files of the image) and the package's core, lock and wheels, applies the migrations
and the table catalog with the owner, checks the schema, mirrors the inventory into the database
and only then switches the active pointer. Nothing is built from a checkout.

Before the setup the instance has no runtime configuration yet, so the schema check of this step
runs with the migration profile, as the setup's own migration does; the setup's schema step then
confirms it with the runtime role. An interrupted first start leaves no active pointer: the next
start removes the partial release and starts again (migrations are idempotent).

``container_config`` turns the bootstrap variables of the agent container into the agent's private
configuration (``agent.json``, the three environment files and the control token), written once.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version

from .entry import DEFAULT_ROOT
from .releases import (
    _core_from_package,
    _finalize,
    _install_core_wheels,
    copy_project,
    freeze,
    owned_snapshot,
    verified,
)
from .storage import AgentError, atomic_json, deployment_lock, file_hash
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

__all__ = ["BOOTSTRAP_PREFIX", "container_config", "install_initial", "write_container_config"]

BOOTSTRAP_PREFIX = "0-bootstrap"
# The official publisher and source (#656): a fork sets the three variables instead.
OFFICIAL_PUBLISHER = "skeleton"
OFFICIAL_PUBLISHER_KEY = "/opt/agent/publishers/skeleton.pub.pem"
OFFICIAL_SOURCE = "alaorneto/skeleton"
# The agent_code volume (#772): agent_root of the container, read the same way by deployment_agent.entry.
DEFAULT_AGENT_CODE = DEFAULT_ROOT
CORE = "django-skeleton"
# The switches that change INSTALLED_APPS go to every profile, so the build, the migrations and the
# runtime see the same apps. Billing only turns a feature on: its keyring (E037) exists only in the
# runtime configuration, so it goes only there; the build and migration checks would refuse it.
APP_VARIABLES = ("SKELETON_BUNDLED_APPS", "SKELETON_BUNDLED_RETAINED", "SKELETON_ENABLE_EXAMPLE_APP")
RUNTIME_VARIABLES = ("SKELETON_BILLING_ENABLED",)
FEATURE_VARIABLES = APP_VARIABLES + RUNTIME_VARIABLES


# --------------------------------------------------------------------------- configuration


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "")
    if not value or "\n" in value or "\x00" in value:
        raise AgentError("missing_bootstrap_variable", details={"variable": name})
    return value


def _env_line(name: str, value: str) -> str:
    if any(char in value for char in "\n\r\x00\"'\\ $`"):
        raise AgentError("invalid_bootstrap_value", details={"variable": name})
    return f"{name}={value}\n"


def _quoted_line(name: str, value: str) -> str:
    """A configuration value of any text (a secret key may hold ``$`` or quotes) for read_environment."""
    import shlex

    if any(char in value for char in "\n\r\x00"):
        raise AgentError("invalid_bootstrap_value", details={"variable": name})
    return f"{name}={shlex.quote(value)}\n"


def _instance_mode(environ: Mapping[str, str]) -> str:
    return (environ.get("SKELETON_INSTANCE_MODE") or "").strip().lower()


def _instance_lines(environ: Mapping[str, str]) -> str:
    """In cluster mode (#673) the instance configuration is the environment: the agent's profiles get it too."""
    if _instance_mode(environ) == "replicated":
        return _env_line("SKELETON_INSTANCE_MODE", "replicated")  # The values are in the node's copy (#1528).
    if _instance_mode(environ) != "cluster":
        return ""
    from skeleton_protocol.instance.schema import BY_ENV

    lines = _env_line("SKELETON_INSTANCE_MODE", "cluster")
    for name in sorted(BY_ENV):
        if environ.get(name):
            lines += _quoted_line(name, environ[name])
    return lines


def _cluster_values(environ: Mapping[str, str], private: Path, control: Path) -> tuple[JSON | None, dict[str, str]]:
    """The ``cluster`` key of agent.json (#678) from the container variables; None on one node.

    The agents talk through the bus in PostgreSQL (#933, #938): no address, certificate or secret.
    """
    node_id = environ.get("SKELETON_NODE_ID", "")
    if not node_id:
        return None, {}
    role = environ.get("SKELETON_AGENT_ROLE") or "candidate"
    cluster: JSON = {
        "node_id": node_id,
        "role": role,
        "preferred": (environ.get("SKELETON_CLUSTER_PREFERRED") or "").lower() in ("1", "true", "yes", "on"),
    }
    files = {}
    if role == "follower":
        cluster["coordination_env_file"] = str(private / "coordination.env")
        files["coordination.env"] = _env_line(
            "COORDINATION_DATABASE_URL", _required(environ, "SKELETON_COORDINATION_DATABASE_URL")
        )
    return cluster, files


def container_config(environ: Mapping[str, str]) -> tuple[JSON, dict[str, str]]:
    """``(agent.json values, {file name: content})`` of the agent container, from its variables.

    Directories (defaults are the paths of the Compose files): ``SKELETON_AGENT_PRIVATE``
    (``/agent/private``), ``SKELETON_AGENT_STATE`` (``/agent/state``), ``SKELETON_RELEASES``
    (``/releases``), ``SKELETON_CONTROL`` (``/control``), ``SKELETON_CONTROL_STATE``
    (``/control-state``) and ``SKELETON_AGENT_PROJECT`` (``/opt/project``). Required:
    ``SKELETON_RUNTIME_DATABASE_URL`` and ``SKELETON_MIGRATION_DATABASE_URL``; with
    ``SKELETON_INSTANCE_MODE=replicated`` (#1528) the runtime URL is in the node's copy of the
    configuration, and the node's name and the two instance paths are required. The publisher is the
    official one unless a fork sets it (#656): ``SKELETON_AGENT_PUBLISHER`` (``skeleton``),
    ``SKELETON_AGENT_PUBLISHER_KEY`` (the PEM versioned in ``deploy/release/publishers/``) and
    ``SKELETON_AGENT_SOURCE`` (``alaorneto/skeleton`` on GitHub, pinned to that publisher;
    ``none`` for no source). Optional:
    ``SKELETON_HEALTH_URL`` (``http://web:8000``), ``SKELETON_PUBLIC_HOST`` (the Host of the
    health checks), the instance paths and the feature switches (the app switches in every profile,
    billing only at runtime, where its keyring is). ``SKELETON_AGENT_CODE`` (``/agent/code``, the
    ``agent_code`` volume; ``none`` switches it off) becomes ``agent_root`` when the directory exists,
    so the agent updates itself there and ``deployment_agent.entry`` runs that version (#772).
    """
    private = Path(environ.get("SKELETON_AGENT_PRIVATE", "/agent/private"))
    state = Path(environ.get("SKELETON_AGENT_STATE", "/agent/state"))
    releases = Path(environ.get("SKELETON_RELEASES", "/releases"))
    control = Path(environ.get("SKELETON_CONTROL", "/control"))
    control_state = Path(environ.get("SKELETON_CONTROL_STATE", "/control-state"))
    project = Path(environ.get("SKELETON_AGENT_PROJECT", "/opt/project"))
    for path in (private, state, releases, control, control_state, project):
        if not path.is_absolute():
            raise AgentError("invalid_bootstrap_path")
    mode = _instance_mode(environ)
    replicated = mode == "replicated"
    if replicated:
        for name in ("SKELETON_NODE_ID", "SKELETON_INSTANCE_DB", "SKELETON_INSTANCE_KEY_FILE"):
            _required(environ, name)
    # Several nodes with one configuration (#1528): the address is in the node's copy, never here, or a
    # change made on the configuration page would leave the agent on the old one.
    runtime_url = "" if replicated else _required(environ, "SKELETON_RUNTIME_DATABASE_URL")
    follower = bool(environ.get("SKELETON_NODE_ID")) and environ.get("SKELETON_AGENT_ROLE") == "follower"
    if follower and environ.get("SKELETON_MIGRATION_DATABASE_URL"):
        raise AgentError("follower_has_owner")  # A follower never migrates (#678).
    owner_url = "" if follower else _required(environ, "SKELETON_MIGRATION_DATABASE_URL")
    publisher = environ.get("SKELETON_AGENT_PUBLISHER") or OFFICIAL_PUBLISHER
    publisher_key = environ.get("SKELETON_AGENT_PUBLISHER_KEY") or OFFICIAL_PUBLISHER_KEY
    for name, value in (("SKELETON_AGENT_PUBLISHER", publisher), ("SKELETON_AGENT_PUBLISHER_KEY", publisher_key)):
        _required({name: value}, name)
    if not Path(publisher_key).is_absolute():
        raise AgentError("invalid_bootstrap_path")
    apps = "".join(_env_line(name, environ[name]) for name in APP_VARIABLES if environ.get(name))
    runtime_only = "".join(_env_line(name, environ[name]) for name in RUNTIME_VARIABLES if environ.get(name))
    instance = "".join(
        _env_line(name, environ[name])
        for name in ("SKELETON_INSTANCE_DB", "SKELETON_INSTANCE_KEY_FILE")
        if environ.get(name)
    )
    cluster_mode = _instance_lines(environ)
    if replicated and environ.get("SKELETON_FILES_ROOT"):
        instance += _env_line("SKELETON_FILES_ROOT", environ["SKELETON_FILES_ROOT"])  # The marker's place (#1529).
    files = {
        "runtime.env": _env_line("DJANGO_SETTINGS_MODULE", "config.settings.production")
        + (_env_line("DATABASE_URL", runtime_url) if runtime_url else "")
        + instance
        + apps
        + ("" if replicated else runtime_only)
        + "".join(line for line in cluster_mode.splitlines(True) if not line.startswith("DATABASE_URL=")),
        "migration.env": _env_line("DJANGO_SETTINGS_MODULE", "config.settings.migrate")
        + (_env_line("MIGRATION_DATABASE_URL", owner_url) if owner_url else "")
        + apps
        + (_env_line("SKELETON_INSTANCE_MODE", mode) if cluster_mode else ""),
        "build.env": _env_line("DJANGO_SETTINGS_MODULE", "config.settings.build")
        + apps
        + (_env_line("SKELETON_INSTANCE_MODE", mode) if cluster_mode else ""),
    }
    project_paths = environ.get("SKELETON_AGENT_PROJECT_PATHS", "manage.py,config,applications,examples").split(",")
    health = environ.get("SKELETON_HEALTH_URL", "http://web:8000").rstrip("/")
    values: JSON = {
        "backend": "directory",
        "storage_root": str(state),
        "releases_root": str(releases),
        "project_root": str(project),
        "active_link": str(releases / "current"),
        "socket_path": str(control / "agent.sock"),
        "token_file": str(control / "agent.token"),
        "runtime_env_file": str(private / "runtime.env"),
        "migration_env_file": str(private / "migration.env"),
        "build_env_file": str(private / "build.env"),
        "requirements_lock": str(private / "project-requirements.lock"),
        "wheelhouse": str(private / "wheelhouse"),
        "maintenance_marker": str(control / "maintenance"),
        "project_paths": [item for item in project_paths if item],
        "approved_publishers": {publisher: publisher_key},
        "service_control": {"control_root": str(control / "services"), "state_root": str(control_state)},
        "health_urls": [f"{health}/health/live/", f"{health}/health/ready/"],
        "python": sys.executable,
        "pg_dump": environ.get("SKELETON_PG_DUMP", "/usr/bin/pg_dump"),
        "pg_restore": environ.get("SKELETON_PG_RESTORE", "/usr/bin/pg_restore"),
        "psql": environ.get("SKELETON_PSQL", "/usr/bin/psql"),
        "recovery_paths": [],
    }
    if environ.get("SKELETON_PUBLIC_HOST"):
        values["health_host"] = environ["SKELETON_PUBLIC_HOST"]
    rehearsal = [
        environ.get(name) or ""
        for name in ("SKELETON_REHEARSAL_DATABASE_URL", "SKELETON_REHEARSAL_RUNTIME_DATABASE_URL")
    ]
    if all(rehearsal):
        # The sibling database of the rehearsal before any maintenance (#1010), private like the owner.
        files["rehearsal.env"] = _env_line("REHEARSAL_DATABASE_URL", rehearsal[0]) + _env_line(
            "REHEARSAL_RUNTIME_DATABASE_URL", rehearsal[1]
        )
        values["rehearsal_env_file"] = str(private / "rehearsal.env")
    code = agent_code(environ)
    if code is not None:
        values["agent_root"] = str(code)
    cluster, cluster_files = _cluster_values(environ, private, control)
    if cluster is not None:
        values["cluster"] = cluster
        files.update(cluster_files)
        # The rolling update's marker (#682), read by the web through the control volume.
        values["drain_marker"] = str(control / "drain")
        values["drain_grace"] = int(environ.get("SKELETON_DRAIN_GRACE") or 20)
    source = environ.get("SKELETON_AGENT_SOURCE") or OFFICIAL_SOURCE  # Compose passes "" when unset.
    if source and source.lower() != "none":  # "none": no catalogue source, only SKELETON_AGENT_RELEASE_FILE.
        values["catalogue_sources"] = [{"id": "official", "github": source, "publisher": publisher}]
    return values, files


def agent_code(environ: Mapping[str, str]) -> Path | None:
    """The agent's code volume (``SKELETON_AGENT_CODE``) when it exists; None when off or absent (#772)."""
    value = environ.get("SKELETON_AGENT_CODE") or DEFAULT_AGENT_CODE  # Compose passes "" when unset.
    if value.lower() == "none":
        return None
    path = Path(value)
    if not path.is_absolute():
        raise AgentError("invalid_bootstrap_path")
    return path if path.is_dir() and not path.is_symlink() else None


def _add_agent_root(config_path: Path, agent_root: str | None) -> None:
    """An ``agent.json`` written before #772 gains ``agent_root`` only; nothing else ever changes."""
    import json

    from .fs import atomic_write

    if agent_root is None:
        return
    values = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(values, dict) or "agent_root" in values:
        return
    values["agent_root"] = agent_root
    atomic_write(config_path, json.dumps(values, indent=2, sort_keys=True), 0o600)


def control_token(path: Path) -> None:
    """The token of the control socket, made once: the web of this node reads it from the same volume."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, 0o640)
        os.write(descriptor, secrets.token_hex(32).encode("ascii"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_container_config(environ: Mapping[str, str]) -> Path:
    """Write the private configuration; on later starts, reconcile it with the variables (#1237).

    The first start writes everything; an invalid variable then stops it. Later starts rewrite only
    what came from the environment (``reconcile``) and keep what was edited by hand; an invalid
    variable keeps the previous configuration and is named in the inventory.
    """
    import json

    from . import reconcile
    from .fs import atomic_write

    existing = Path(environ.get("SKELETON_AGENT_PRIVATE", "/agent/private")) / "agent.json"
    try:
        values, files = container_config(environ)
    except AgentError as error:
        if not existing.is_file():
            raise
        reconcile.refused(existing.parent, error)
        return existing
    private = Path(values["runtime_env_file"]).parent
    config_path = private / "agent.json"
    for directory in (private, Path(values["storage_root"])):
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
    for directory in (Path(values["releases_root"]), Path(values["service_control"]["control_root"])):
        directory.mkdir(parents=True, exist_ok=True)
    control_token(Path(values["token_file"]))
    if config_path.exists():
        _add_agent_root(config_path, values.get("agent_root"))
        reconcile.reconcile(config_path, values, files)
        return config_path
    for name, content in files.items():
        atomic_write(private / name, content, 0o600)
    lock = Path(values["requirements_lock"])
    if not lock.exists():
        atomic_write(lock, "", 0o600)  # The publisher's lock covers the core; no project pins.
    Path(values["wheelhouse"]).mkdir(exist_ok=True)
    atomic_write(config_path, json.dumps(values, indent=2, sort_keys=True), 0o600)
    reconcile.written(config_path, values, files)
    return config_path


# What the launcher of each service reads from the control volume (#1528): the switches that decide the
# installed apps, and the node's name. The values are the agent's, so the Compose file of a node that
# joined through the screen (#1530) says none of them, and the configuration page can change the rest.
NODE_VARIABLES = (*APP_VARIABLES, "SKELETON_NODE_ID")
NODE_ENV = "node.env"


def write_node_env(environ: Mapping[str, str]) -> None:
    """``/control/node.env`` in ``replicated`` mode; removed in the others, where Compose says it all."""
    from .fs import atomic_write

    path = Path(environ.get("SKELETON_CONTROL", "/control")) / NODE_ENV
    if _instance_mode(environ) != "replicated":
        path.unlink(missing_ok=True)
        return
    lines = "".join(_env_line(name, environ[name]) for name in NODE_VARIABLES if environ.get(name) is not None)
    atomic_write(path, lines, 0o644)


# --------------------------------------------------------------------------- the first installation


def _latest_release(service: DeploymentService, version: str | None, source_id: str | None) -> tuple[str, str]:
    """``(version, source id)`` of the release to install: the pinned one, else the newest."""
    from .catalogue import cached_entries

    service.check_updates()
    candidates: list[tuple[Version, str, str]] = []
    for source in service.catalogue_sources():
        if source_id and source["id"] != source_id:
            continue
        for entry in cached_entries(service, source) or []:
            if entry.get("component_id") != CORE or entry.get("kind") != "core":
                continue
            try:
                parsed = Version(entry["version"])
            except (InvalidVersion, KeyError, TypeError):
                continue
            if version and entry["version"] != version:
                continue
            candidates.append((parsed, entry["version"], source["id"]))
    if not candidates:
        raise AgentError("initial_release_unavailable", 409)
    _parsed, chosen, chosen_source = max(candidates)
    return chosen, chosen_source


def _release_package(
    service: DeploymentService, *, release_file: str | None, version: str | None, source_id: str | None
) -> JSON:
    """The uploaded (verified) release package with a target for this server; else refused."""
    if release_file:
        result = service.upload(Path(release_file).read_bytes())
    else:
        chosen, source = _latest_release(service, version, source_id)
        result = service.fetch_release(CORE, chosen, source)
    if result.get("kind") != "release":
        raise AgentError("release_package_required", 409)
    if not result.get("target"):
        raise AgentError("release_target_unavailable", 409)
    if version and result["manifest"]["version"] != version:
        raise AgentError("initial_release_version_conflict", 409)
    return result


def _discard_partial(releases_root: Path) -> None:
    """A first start that stopped half-way left a staging release: never reused, always removed."""
    from .fs import make_writable_tree

    for path in releases_root.glob(f"{BOOTSTRAP_PREFIX}-*"):
        if path.is_dir() and not path.is_symlink():
            make_writable_tree(path)
            shutil.rmtree(path)


def _recover_initial_active(service: DeploymentService, active: Path, releases_root: Path) -> JSON | None:
    """Finish writing active.json if a prior bootstrap crashed between cutover and _write_active (#920)."""
    from .storage import load_json

    if not active.is_symlink():
        return None
    try:
        target = active.resolve(strict=True)
        resolved_root = releases_root.resolve(strict=True)
    except OSError:
        return None
    if target.parent != resolved_root or not target.name.startswith(f"{BOOTSTRAP_PREFIX}-") or not target.is_dir():
        return None
    inventory_path = target / "inventory.json"
    owned_path = target / "owned-files.json"
    if not inventory_path.is_file() or not owned_path.is_file():
        return None
    try:
        inventory = load_json(inventory_path)
        owned = load_json(owned_path)
    except AgentError:
        return None
    if inventory.get("generation") != 0 or owned_snapshot(target) != owned:
        return None
    service._write_active(target, inventory, owned)
    return {
        "state": "installed",
        "generation": inventory["generation"],
        "core": {key: inventory["core"][key] for key in ("version", "digest", "origin", "publisher")},
    }


def _build(service: DeploymentService, core_digest: str, release: Path) -> JSON:
    config, store, backend = service.config, service.store, service.backend
    release.mkdir(parents=True, exist_ok=False)
    copy_project(config, config["project_root"], release, managed_packages=set())
    core = _core_from_package(verified(store, config, core_digest).manifest, {}, core_digest)
    environment = backend.target_environment()
    _install_core_wheels(config, store, release, {}, core, {CORE})
    return _finalize(config, store, backend, release, {"generation": -1}, core, {}, [], environment, [], [], {})


def install_initial(
    service: DeploymentService,
    *,
    release_file: str | None = None,
    version: str | None = None,
    source_id: str | None = None,
) -> JSON:
    """Install generation 0 from a signed release package; with an active release, change nothing."""
    from uuid import uuid4

    with deployment_lock(service.store.root):
        if (service.store.root / "active.json").exists():
            return {"state": "installed", "generation": service.state()["inventory"]["generation"]}
        active = Path(service.config["active_link"])
        releases_root = Path(service.config["releases_root"])
        if active.exists() or active.is_symlink():
            recovered = _recover_initial_active(service, active, releases_root)
            if recovered is not None:
                return recovered
            raise AgentError("initial_active_pointer_conflict", 409)
        releases_root.mkdir(parents=True, exist_ok=True)
        _discard_partial(releases_root)
        package = _release_package(service, release_file=release_file, version=version, source_id=source_id)
        # The first start is an operation of its own: its command logs go under its id (a UUID).
        operation = uuid4()
        release = releases_root / f"{BOOTSTRAP_PREFIX}-{operation.hex}"
        backend = service.backend
        with backend.logging_to(str(operation)):
            inventory = _build(service, package["core"]["digest"], release)
            infrastructure = release / "infrastructure.json"
            backend.export_infrastructure(release, infrastructure)
            inventory["frozen_infrastructure"] = {"path": str(infrastructure), "sha256": file_hash(infrastructure)}
            atomic_json(release / "inventory.json", inventory, 0o644)
            backend.manage(release, ["migrate", "--noinput"], "migration", code="migration_failed")
            backend.manage(release, ["sync_table_catalog"], "migration", code="catalogue_sync_failed")
            backend.manage(release, ["check_skeleton_schema"], "migration", code="schema_check_failed")
            backend.manage(
                release,
                ["sync_deployment_state", "--inventory", release / "inventory.json"],
                "migration",
                code="state_sync_failed",
            )
            owned = owned_snapshot(release)
            atomic_json(release / "owned-files.json", owned, 0o644)
            freeze(release)
        backend.cutover(release)
        service._write_active(release, inventory, owned)
        return {
            "state": "installed",
            "generation": inventory["generation"],
            "core": {key: inventory["core"][key] for key in ("version", "digest", "origin", "publisher")},
            "release_package": package["digest"],
        }


def first_start_installs(service: DeploymentService, *, sleep: Any = None, timeout: float = 1800.0) -> bool:
    """Whether this node installs generation 0 (#678): always on a single node.

    In a cluster only the candidate that takes the primary's lock of a **new** cluster (no primary
    recorded yet) installs it; the coordinator keeps the lock for ``serve``. A node with a release,
    a follower, or a candidate of a cluster that already has a primary returns False: it joins the
    cluster's current release (#681) instead of building one of its own.
    """
    import time

    coordinator = getattr(service, "coordinator", None)
    if coordinator is None:
        return True
    if (service.store.root / "active.json").exists() or not coordinator.settings.candidate:
        return False
    coordinator.ensure_schema()
    wait = sleep or time.sleep
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if coordinator.primary() is not None:
            return coordinator.is_primary
        coordinator.heartbeat()
        if coordinator._may_try(None, time.monotonic()):
            coordinator._last_try = time.monotonic()
            if coordinator.try_acquire():
                return True
        wait(5)
    raise AgentError("cluster_first_start_timeout", 409)


def container_main(environ: Mapping[str, Any] | None = None) -> int:
    """Entrypoint of the agent container: configuration, first installation, then ``serve``."""
    environ = os.environ if environ is None else environ
    try:
        return _container_main(environ)
    except Exception as error:
        # A failed start of the volume's version is recorded for the screen (#1236): class and code only.
        from .entry import code_root
        from .selfupdate import record_start_failure
        from .server import REFUSED_CODES

        if getattr(error, "code", None) not in REFUSED_CODES:
            record_start_failure(code_root(environ), error)
        raise


def _container_main(environ: Mapping[str, Any]) -> int:
    import json

    from .config import Config
    from .server import refused_start, serve
    from .service import DeploymentService
    from .storage import hold_agent_lock

    config: Any = None
    try:
        if _instance_mode(environ) == "replicated":
            from . import node_entry
            from .instance_config import prepare_local

            if node_entry.pending(environ):
                return node_entry.serve_entry(environ)  # A new server: it first joins the instance (#1530).
            environ = node_entry.node_environment(environ)
            prepare_local(environ)  # Before the configuration loads: it reads the node's copy (#1528).
        config = Config.load(write_container_config(environ))
        write_node_env(environ)
        hold_agent_lock(config)  # Before the first installation too: one agent process per node (#1002).
        service = DeploymentService(config)
        if not first_start_installs(service):
            print(json.dumps({"event": "agent.bootstrap_skipped", "reason": "cluster"}), file=sys.stderr, flush=True)
            return serve(service)
        result = install_initial(
            service,
            release_file=environ.get("SKELETON_AGENT_RELEASE_FILE") or None,
            version=environ.get("SKELETON_CORE_VERSION") or None,
            source_id=None,
        )
        service.publish_cluster_release()  # In a cluster, what the other nodes join (#681).
        print(json.dumps({"event": "agent.bootstrap", **result}, sort_keys=True), file=sys.stderr, flush=True)
    except AgentError as error:
        refused = refused_start(config, error) if config is not None else None
        if refused is not None:
            return refused
        print(json.dumps({"event": "agent.bootstrap_failed", "error": error.code}), file=sys.stderr, flush=True)
        from .entry import code_root
        from .selfupdate import record_start_failure

        record_start_failure((config or {}).get("agent_root") or code_root(environ), error)
        return 1
    try:
        return serve(service)
    except AgentError as error:
        refused = refused_start(config, error)
        if refused is None:
            raise
        return refused


if __name__ == "__main__":
    raise SystemExit(container_main())
