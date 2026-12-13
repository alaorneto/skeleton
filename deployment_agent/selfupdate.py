"""The agent's version and its self-update from a signed package (#497, #1153).

A virtualenv cannot be moved and a process does not replace its running code, so an update builds
a new virtualenv beside the current one, tests it (``selfcheck``), swaps the ``current`` symlink
atomically and exits with ``RESTART_EXIT_CODE`` for the supervisor to start the new version::

    <agent_root>/
      current -> versions/0.6.0-1a2b3c4d5e6f      relative symlink
      state.json                                  {current, previous, version, release, switched_at}
      versions/<version>-<12 hex of the release digest>/
        venv/  wheels/  requirements.lock  READY

The agent comes from its own package (``kind: "agent"``, #1153): the agent wheel, which carries
the protocol library, and the hash-locked dependencies of each target; the core is not part of
the agent's environment. A release package that carries an agent wheel is still accepted, the
path of the last update before the agent's own packages. Only a package signed by an approved
publisher that also published the installed core (or one the operator lists in
``agent_publishers``) replaces the agent. Installation is offline and hash-locked; command output
never leaves the agent.
"""

import errno
import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from packaging.markers import default_environment
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from skeleton_protocol.agent_package import VerifiedAgent, read_agent_member, validate_agent_package
from skeleton_protocol.archive import extract_package, validate_package
from skeleton_protocol.contract import ENVELOPE
from skeleton_protocol.errors import PackageError
from skeleton_protocol.release import match_release_target, package_kind, read_release_member, validate_release

from .storage import AgentError, artifact_id, atomic_bytes, atomic_json, deployment_lock, file_hash, load_json, now
from .types import JSON, StrPath

if TYPE_CHECKING:
    from skeleton_protocol.release import VerifiedRelease

    from .config import Config
    from .service import DeploymentService

RESTART_EXIT_CODE = 75
# How long the primary waits for the other nodes to follow an agent update before its own (#689).
CLUSTER_WAIT_S = 900.0
CLUSTER_POLL_S = 5.0
DISTRIBUTION = "skeleton-deployment-agent"
Runner = Callable[..., Any]
# Why a build failed (#1236): a closed vocabulary in the ``cause`` detail, never the command's text.
BUILD_CAUSES = (
    "no_space",
    "no_compatible_wheel",
    "hash_mismatch",
    "missing_dependency",
    "venv_failed",
    "timeout",
    "command_failed",
)
# Signs in the tail of a failed step's own log, checked in order; the log itself never leaves redacted-less.
_LOG_SIGNS = (
    ("no_space", "No space left on device"),
    ("hash_mismatch", "DO NOT MATCH THE HASHES"),
    ("no_compatible_wheel", "No matching distribution found"),
    ("no_compatible_wheel", "is not a supported wheel on this platform"),
    ("no_compatible_wheel", "Could not find a version that satisfies"),
    ("missing_dependency", "ResolutionImpossible"),
    ("missing_dependency", "which is not installed"),
    ("missing_dependency", "has requirement"),
)
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SIGN_BYTES = 64 * 1024


def agent_version() -> str | None:
    """The installed agent distribution's version; None from a source checkout (no lock then)."""
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def agent_root(config: "Config | Mapping[str, Any]", root: StrPath | None = None) -> Path:
    value = root if root is not None else config.get("agent_root")
    if not value:
        raise AgentError("agent_self_update_unavailable", 409)
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        raise AgentError("agent_self_update_unavailable", 409)
    return path


def agent_of(verified: Any) -> JSON | None:
    """``{version, wheel, sha256}`` of the agent a package brings: its own package or a release's."""
    if isinstance(verified, VerifiedAgent):
        return {"version": verified.manifest["version"], **verified.manifest["agent"]}
    return verified.manifest.get("agent")


def _agent_version_of(verified: Any) -> str:
    agent = agent_of(verified)
    if not agent:
        raise AgentError("release_without_agent", 409)
    return str(agent["version"])


def _member(verified: Any, name: str) -> bytes:
    if isinstance(verified, VerifiedAgent):
        return read_agent_member(verified, name)
    return read_release_member(verified, name)


def check_release(config: "Config | Mapping[str, Any]", verified: Any, *, core_publisher: str | None) -> JSON:
    """The target of this interpreter in a package (agent or release) allowed to replace the agent."""
    agent = agent_of(verified)
    if not agent:
        raise AgentError("release_without_agent", 409)
    allowed = set(config.get("agent_publishers") or ())
    if core_publisher:
        allowed.add(core_publisher)
    if verified.manifest["publisher"] not in allowed:
        raise AgentError("agent_publisher_not_allowed", 403)
    current = agent_version()
    if current is not None:
        try:
            new, old = Version(agent["version"]), Version(current)
        except InvalidVersion:
            raise AgentError("package_verification_failed", 409) from None
        if new == old:
            raise AgentError("agent_already_current", 409)
        if new < old:
            raise AgentError("agent_downgrade_forbidden", 409)
    # The agent's own interpreter, not the backend's: the agent runs on the host even with Compose.
    target = match_release_target(verified.manifest, default_environment())
    if target is None:
        raise AgentError("agent_target_unavailable", 409)
    return target


def _environment(config: "Config | Mapping[str, Any]") -> dict[str, str]:
    return {
        "PATH": config.get("operator_path", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "HOME": str(config.get("storage_root", "/nonexistent")),
        "PYTHONNOUSERSITE": "1",
    }


def _run(
    run: Runner,
    config: "Config | Mapping[str, Any]",
    arguments: Sequence[StrPath],
    *,
    capture: bool = False,
    log: Path | None = None,
    code: str = "agent_build",
) -> bytes:
    """One fixed command; with ``log``, its output goes to ``<log>/NN-<code>.log`` (#1232), else nowhere.

    Captured output (``capture``) is data, kept in memory; then only stderr goes to the log.
    """
    from .oplogs import close_log, open_log

    path, descriptor = open_log(log, code) if log is not None else (None, None)
    sink: Any = subprocess.DEVNULL if descriptor is None else descriptor
    try:
        result = run(
            [str(argument) for argument in arguments],
            env=_environment(config),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else sink,
            stderr=sink if capture or descriptor is None else subprocess.STDOUT,
            check=True,
            timeout=config.get("command_timeout", 1800),
        )
    finally:
        if path is not None and descriptor is not None:
            close_log(path, descriptor)
    output = getattr(result, "stdout", b"") or b""
    return output if isinstance(output, bytes) else b""


def _core_wheel(config: "Config | Mapping[str, Any]", verified: "VerifiedRelease", wheels: Path) -> Path:
    """Verify the embedded core package and extract its wheels; the django-skeleton wheel."""
    with tempfile.TemporaryDirectory(prefix="skeleton-agent-core-", dir=wheels.parent) as temporary:
        package_path = Path(temporary) / "core.skapp"
        atomic_bytes(package_path, read_release_member(verified, verified.manifest["core"]["path"]))
        package = validate_package(package_path, config["approved_publishers"], contract=ENVELOPE)
        extract_package(package, None, wheels_destination=Path(temporary) / "wheels")
        for wheel in (Path(temporary) / "wheels").iterdir():
            shutil.move(str(wheel), wheels / wheel.name)
    names = [
        Path(item["wheel"]).name
        for item in verified.core_manifest["python_dependencies"]
        if canonicalize_name(item["name"]) == "django-skeleton"
    ]
    if len(names) != 1 or not (wheels / names[0]).is_file():
        raise AgentError("agent_build_failed", 409)
    return wheels / names[0]


def version_name(verified: Any) -> str:
    agent = agent_of(verified) or {}
    return f"{agent.get('version')}-{verified.digest[:12]}"


def _lock(config: "Config", verified: Any, target: JSON, wheels: Path, agent: JSON) -> str:
    """The hash lock of the new environment: the target's, the agent and, from a release, its core."""
    lock = _member(verified, target["lock"]).decode("utf-8").rstrip("\n")
    if not isinstance(verified, VerifiedAgent):
        core = _core_wheel(config, verified, wheels)
        core_version = next(
            item["version"]
            for item in verified.core_manifest["python_dependencies"]
            if canonicalize_name(item["name"]) == "django-skeleton"
        )
        lock += f"\ndjango-skeleton=={core_version} --hash=sha256:{file_hash(core)}"
    return lock + f"\n{DISTRIBUTION}=={agent['version']} --hash=sha256:{agent['sha256']}\n"


def build_version(config: "Config", verified: Any, target: JSON, *, root: Path, run: Runner = subprocess.run) -> Path:
    """Build and test ``versions/<name>``; a partial directory is always removed.

    The output of each command goes to ``logs/<build>/`` in the agent's storage (#1232); a failure
    is ``agent_build_failed`` with that run's id (``log_id``), read redacted on the screen.
    """
    agent = agent_of(verified)
    if not agent:
        raise AgentError("release_without_agent", 409)
    directory = root / "versions" / version_name(verified)
    if (directory / "READY").is_file():
        return directory
    if directory.exists():
        shutil.rmtree(directory)
    build = str(uuid4())
    log = Path(config["storage_root"]) / "logs" / build if config.get("storage_root") else None
    step = "agent_prepare"

    def failed(code: str = "agent_build_failed", cause: str = "command_failed") -> AgentError:
        detail: JSON = {"code": code, "cause": cause}
        if log is not None:
            detail["log_id"] = build
        return AgentError(code, 409, [detail])

    try:
        wheels = directory / "wheels"
        wheels.mkdir(parents=True, mode=0o755)
        for member in [*target["wheels"], agent["wheel"]]:
            atomic_bytes(wheels / Path(member).name, _member(verified, member), 0o644)
        lock = _lock(config, verified, target, wheels, agent)
        atomic_bytes(directory / "requirements.lock", lock.encode("utf-8"), 0o644)
        python = directory / "venv" / "bin" / "python"
        step = "agent_venv"
        _run(run, config, [sys.executable, "-m", "venv", directory / "venv"], log=log, code="agent_venv")
        step = "agent_install"
        _run(
            run,
            config,
            [
                python,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-index",
                "--only-binary=:all:",
                "--find-links",
                wheels,
                "--require-hashes",
                "-r",
                directory / "requirements.lock",
            ],
            log=log,
            code="agent_install",
        )
        step = "agent_check"
        _run(run, config, [python, "-m", "pip", "check"], log=log, code="agent_check")
        launcher = directory / "venv" / "bin" / "skeleton-deployment-agent"
        configuration = getattr(config, "path", None) or config.get("config_path")
        if not configuration:
            raise failed(cause="command_failed")
        step = "agent_selfcheck"
        selfcheck = [launcher, "--config", configuration, "selfcheck"]
        try:
            output = _run(run, config, selfcheck, capture=True, log=log, code="agent_selfcheck")
        except subprocess.CalledProcessError as error:
            # The new agent refused this node's state (#1236): its code, read from its JSON report.
            raise failed("agent_selfcheck_failed", _selfcheck_cause(error.output)) from None
        report = _report(output)
        if report.get("ok") is not True:
            raise failed("agent_selfcheck_failed", _selfcheck_cause(output))
        if report.get("version") != agent["version"]:
            raise failed("agent_selfcheck_failed", "version_mismatch")
        atomic_bytes(directory / "READY", b"", 0o644)
        return directory
    except Exception as error:
        shutil.rmtree(directory, ignore_errors=True)
        if isinstance(error, AgentError) and error.code not in ("agent_build_failed", "agent_selfcheck_failed"):
            raise
        if isinstance(error, AgentError) and error.details:
            raise error from None
        raise failed(cause=_build_cause(error, step, log)) from None  # The output stays in the log (#1232).


def _report(output: Any) -> JSON:
    try:
        value = json.loads(output) if isinstance(output, bytes | str) else None
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _selfcheck_cause(output: Any) -> str:
    """The code a new agent's ``selfcheck`` refused with; ``selfcheck_failed`` when it said none."""
    code = _report(output).get("error")
    return code if isinstance(code, str) and _IDENTIFIER.fullmatch(code) else "selfcheck_failed"


def _build_cause(error: BaseException, step: str, log: Path | None) -> str:
    """Why a build step failed (#1236), from the error and the signs in its own log; never its text."""
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "no_space"
    if isinstance(error, subprocess.TimeoutExpired):
        return "timeout"
    tail = ""
    if log is not None and step in ("agent_venv", "agent_install", "agent_check"):
        try:
            last = max(log.glob(f"*-{step}.log"), default=None)
            if last is not None and not last.is_symlink():
                with last.open("rb") as handle:
                    handle.seek(max(0, last.stat().st_size - SIGN_BYTES))
                    tail = handle.read().decode("utf-8", "replace")
        except OSError:
            tail = ""
    for cause, sign in _LOG_SIGNS:
        if sign in tail:
            return cause
    return {"agent_venv": "venv_failed", "agent_check": "missing_dependency"}.get(step, "command_failed")


def _state(root: Path) -> JSON:
    path = root / "state.json"
    return load_json(path) if path.exists() else {}


def switch(root: Path, directory: Path, *, release: str, version: str) -> JSON:
    """Point ``current`` at ``directory`` atomically and keep only current and previous versions."""
    current = root / "current"
    old = Path(os.readlink(current)).name if current.is_symlink() else None
    previous = old if old and old != directory.name else _state(root).get("previous")
    staged = root / "current.new"
    staged.unlink(missing_ok=True)
    os.symlink(f"versions/{directory.name}", staged)
    os.replace(staged, current)  # current never stops existing.
    state = {
        "current": directory.name,
        "previous": previous,
        "version": version,
        "release": release,
        "switched_at": now(),
    }
    atomic_json(root / "state.json", state, 0o644)
    _clear_boot_error(root)  # A new version: what the last one recorded no longer applies (#1236).
    for child in (root / "versions").iterdir():
        if child.name not in (directory.name, previous) and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
    return state


def _verified(config: "Config | Mapping[str, Any]", path: Path) -> Any:
    """An agent package (#1153) or a release package that carries the agent, verified."""
    try:
        if package_kind(path) == "agent":
            return validate_agent_package(path, config["approved_publishers"])
        return validate_release(path, config["approved_publishers"], contract=ENVELOPE)
    except PackageError:
        raise AgentError("package_verification_failed", 409) from None


def _core_publisher(service: "DeploymentService") -> str | None:
    try:
        publisher = (service.state()["inventory"].get("core") or {}).get("publisher")
    except AgentError:
        return None
    return publisher if isinstance(publisher, str) else None


def _refuse_accepted_digest(service: "DeploymentService", release_digest: str) -> None:
    """The agent never replaces itself from a release accepted with a divergent digest (#1139)."""
    from .digest_overrides import lookup

    if isinstance(release_digest, str) and lookup(service.store, release_digest) is not None:
        raise AgentError("agent_update_digest_not_indexed", 409)


def update(
    service: "DeploymentService", release_digest: str, *, actor_id: str | None = None, run: Runner = subprocess.run
) -> JSON:
    """``POST /agent/update``: build, test and switch to the agent of an uploaded release package."""
    _refuse_accepted_digest(service, release_digest)
    if getattr(service, "coordinator", None) is not None:
        return update_cluster(service, release_digest, actor_id=actor_id, run=run)
    root = agent_root(service.config)
    with deployment_lock(service.store.root):
        # A failed or interrupted operation never refuses it (#1231): the fixed agent must get in.
        service.ensure_agent_changeable()
        verified = _verified(service.config, service.store.path("uploads", artifact_id(release_digest)))
        target = check_release(service.config, verified, core_publisher=_core_publisher(service))
        directory = build_version(service.config, verified, target, root=root, run=run)
        version = _agent_version_of(verified)
        previous = agent_version()
        switch(root, directory, release=verified.digest, version=version)
        journal = service.store.root / "agent-updates"
        journal.mkdir(exist_ok=True, mode=0o700)
        atomic_json(
            journal / f"{uuid4()}.json",
            {
                "event": "agent_update",
                "from": previous,
                "to": version,
                "release": verified.digest,
                "actor_id": actor_id,
                "at": now(),
            },
        )
    return {"state": "restarting", "version": version}


def _journal(
    service: "DeploymentService", previous: str | None, version: str, release: str, actor_id: str | None
) -> None:
    journal = service.store.root / "agent-updates"
    journal.mkdir(exist_ok=True, mode=0o700)
    atomic_json(
        journal / f"{uuid4()}.json",
        {
            "event": "agent_update",
            "from": previous,
            "to": version,
            "release": release,
            "actor_id": actor_id,
            "at": now(),
        },
    )


def update_cluster(
    service: "DeploymentService", release_digest: str, *, actor_id: str | None = None, run: Runner = subprocess.run
) -> JSON:
    """The agent update of a cluster (#689): every other node first, the primary last.

    The primary checks the package as on one node, records the version every node follows and
    answers ``rolling``; in the background it waits for the other alive nodes to report it (at most
    ``CLUSTER_WAIT_S``), then updates itself and restarts. Each other node follows the target in its
    own loop (``follow_agent_target``).
    """
    import threading

    _refuse_accepted_digest(service, release_digest)
    root = agent_root(service.config)
    coordinator = service.coordinator
    if coordinator is None:
        raise AgentError("cluster_not_configured")
    with deployment_lock(service.store.root):
        if not coordinator.is_primary:
            raise AgentError("not_primary", 409)
        service.ensure_agent_changeable()  # Nothing in flight; a stuck maintenance never refuses it (#1231).
        path = service.store.path("uploads", artifact_id(release_digest))
        verified = _verified(service.config, path)
        target = check_release(service.config, verified, core_publisher=_core_publisher(service))
        version = _agent_version_of(verified)
        from .assembly import ensure_recorded

        # Every node fetches this package from where it came from, never from this node (#936).
        ensure_recorded(service, verified.digest, path)
        coordinator.set_agent_target(version, verified.digest)

    def finish() -> None:
        import time

        deadline = time.monotonic() + CLUSTER_WAIT_S
        converged = False
        while time.monotonic() < deadline:
            others = [
                node
                for node in coordinator.nodes()
                if node["alive"] and node["node_id"] != coordinator.settings.node_id
            ]
            if all(node["agent_version"] == version for node in others):
                converged = True
                break
            time.sleep(CLUSTER_POLL_S)
        if not converged:
            coordinator.problem = "agent_update_followers_timeout"
            return
        with deployment_lock(service.store.root, blocking=True):
            directory = build_version(service.config, verified, target, root=root, run=run)
            previous = agent_version()
            switch(root, directory, release=verified.digest, version=version)
            _journal(service, previous, version, verified.digest, actor_id)
        restart = getattr(service, "request_restart", None)
        if restart is not None:
            restart()

    threading.Thread(target=finish, daemon=False, name="deployment-agent-update").start()
    return {"state": "rolling", "version": version}


def follow_agent_target(service: "DeploymentService", *, run: Runner = subprocess.run) -> bool:
    """A node that is not the primary follows the cluster's agent version (#689); True when it switched.

    Without ``agent_root`` (containers: the agent comes from the image) nothing changes here and the
    status shows the difference. The node fetches the package itself from its origin on the bus
    (a release of a source, or a blob for a package sent by hand, #936) and checks it again here
    (SHA-256, signature, publisher of the installed core, no downgrade) before building.
    """
    coordinator = service.coordinator
    if coordinator is None:
        return False
    target = coordinator.agent_target()
    if target is None or target["version"] == agent_version():
        return False
    if not service.config.get("agent_root"):
        coordinator.problem = "agent_update_manual"
        return False
    root = agent_root(service.config)
    from .assembly import ensure_artifact

    ensure_artifact(service, target["release"])
    path = service.store.path("uploads", artifact_id(target["release"]))
    verified = _verified(service.config, path)
    if verified.digest != target["release"] or (agent_of(verified) or {}).get("version") != target["version"]:
        raise AgentError("package_verification_failed", 409)
    built = check_release(service.config, verified, core_publisher=_core_publisher(service))
    with deployment_lock(service.store.root, blocking=True):
        directory = build_version(service.config, verified, built, root=root, run=run)
        previous = agent_version()
        switch(root, directory, release=verified.digest, version=target["version"])
        _journal(service, previous, target["version"], verified.digest, None)
    restart = getattr(service, "request_restart", None)
    if restart is not None:
        restart()
    return True


def manual_update(config: "Config | Mapping[str, Any]", storage_root: StrPath) -> JSON:
    """How this agent is updated when it has no ``agent_root``: always from a new image (#775, #932)."""
    return {"layout": "container"}


def previous_version(config: "Config | Mapping[str, Any]") -> str | None:
    """The version ``agent-rollback`` would return to, or None when there is none ready (#1231)."""
    if not config.get("agent_root"):
        return None
    try:
        root = agent_root(config)
        name = _state(root).get("previous")
    except AgentError:
        return None
    if not name or not (root / "versions" / str(name) / "READY").is_file():
        return None
    return str(name).rsplit("-", 1)[0]


def rollback(config: "Config | Mapping[str, Any]", *, root: StrPath | None = None) -> JSON:
    """``agent-rollback``: point ``current`` back at the previous ready version (offline CLI)."""
    from contextlib import nullcontext

    directory_root = agent_root(config, root)
    storage_root = config.get("storage_root")
    lock = deployment_lock(storage_root, blocking=True) if storage_root else nullcontext()
    with lock:
        state = _state(directory_root)
        previous = state.get("previous")
        if not previous or not (directory_root / "versions" / str(previous) / "READY").is_file():
            raise AgentError("agent_rollback_unavailable", 409)
        current = directory_root / "current"
        staged = directory_root / "current.new"
        staged.unlink(missing_ok=True)
        os.symlink(f"versions/{previous}", staged)
        os.replace(staged, current)
        restored = {
            "current": previous,
            "previous": state.get("current"),
            "version": str(previous).rsplit("-", 1)[0],
            "release": None,
            "switched_at": now(),
        }
        atomic_json(directory_root / "state.json", restored, 0o644)
    # Offline only (#1008): through the daemon the agent restarts by itself and answers no step (#1005).
    return {**restored, "next_steps": ["restart the agent container: docker restart <agent container>"]}


def confirm_start(config: "Config | Mapping[str, Any]", *, prefix: StrPath | None = None) -> bool:
    """The control socket serves: this version started well, its count in ``boot.json`` goes back to 0.

    Only when this process runs from ``agent_root/versions/<name>`` (the container entrypoint counts
    those starts, #772); the image's agent leaves the count alone, so a version that never served is
    not tried again. Never raises: a failure here never stops the agent from serving.
    """
    from .entry import BOOT_FILE

    value = config.get("agent_root")
    if not value:
        return False
    try:
        root = Path(value)
        running = Path(prefix if prefix is not None else sys.prefix).resolve()
        versions = (root / "versions").resolve()
        if running.parent.parent != versions or running.name != "venv":
            return False
        atomic_json(root / BOOT_FILE, {"candidate": running.parent.name, "attempts": 0}, 0o644)
        _clear_boot_error(root, running.parent.name)
    except OSError:
        return False
    return True


def _clear_boot_error(root: Path, candidate: str | None = None) -> None:
    """Remove ``boot-error.json`` (of ``candidate`` only, when given): that version now serves."""
    from .entry import BOOT_ERROR_FILE, boot_error_value

    path = root / BOOT_ERROR_FILE
    if candidate is not None:
        try:
            current = boot_error_value(load_json(path))
        except (OSError, AgentError):
            current = None
        if current is not None and current["candidate"] != candidate:
            return
    path.unlink(missing_ok=True)


def record_start_failure(agent_root: StrPath | None, error: BaseException, *, prefix: StrPath | None = None) -> bool:
    """The volume's version this process runs failed to start (#1236): its error class and code.

    Only when this process runs from ``agent_root/versions/<name>/venv``; never the message, a path
    or a secret. Never raises.
    """
    from .entry import record_boot_error

    try:
        found = _running_version({"agent_root": str(agent_root)} if agent_root else {}, prefix)
        if found is None:
            return False
        root, name = found
        code = getattr(error, "code", None)
        return record_boot_error(
            root,
            candidate=name,
            reason="start_failed",
            version=agent_version() or "",
            error_class=type(error).__name__,
            code=code if isinstance(code, str) else "",
        )
    except Exception:  # noqa: BLE001 - the record never hides the start's own failure
        return False


def boot_error(config: "Config | Mapping[str, Any]") -> JSON | None:
    """Why the volume's version last did not stay up (#1236), in its closed shape; None when none."""
    from .entry import BOOT_ERROR_FILE, boot_error_value

    value = config.get("agent_root")
    if not value:
        return None
    path = Path(value) / BOOT_ERROR_FILE
    try:
        return boot_error_value(load_json(path)) if path.is_file() and not path.is_symlink() else None
    except (OSError, AgentError):
        return None


def _running_version(config: "Config | Mapping[str, Any]", prefix: StrPath | None) -> tuple[Path, str] | None:
    """``(agent_root, name)`` when this process runs from ``agent_root/versions/<name>/venv``."""
    value = config.get("agent_root")
    if not value:
        return None
    root = Path(value)
    running = Path(prefix if prefix is not None else sys.prefix).resolve()
    if running.parent.parent != (root / "versions").resolve() or running.name != "venv":
        return None
    return root, running.parent.name


def release_start(config: "Config | Mapping[str, Any]", *, prefix: StrPath | None = None) -> bool:
    """A start refused because another agent operates this node is not a failure of this version (#1002).

    The container entrypoint counted it before running the agent; this takes that count back, so
    three refusals never send the node to the image's agent. Never raises.
    """
    from .entry import BOOT_FILE

    try:
        found = _running_version(config, prefix)
        if found is None:
            return False
        root, name = found
        boot = load_json(root / BOOT_FILE)
        attempts = boot.get("attempts")
        if boot.get("candidate") != name or not isinstance(attempts, int) or attempts <= 0:
            return False
        atomic_json(root / BOOT_FILE, {"candidate": name, "attempts": attempts - 1}, 0o644)
    except (OSError, AgentError, ValueError):
        return False
    return True


def entry_fallback(config: "Config | Mapping[str, Any]", *, prefix: StrPath | None = None) -> str | None:
    """The volume's version the entrypoint gave up on, while this process is the image's agent (#1002).

    ``MAX_ATTEMPTS`` starts of the volume's current version never served: the node runs the image's
    agent (maybe older) until a new agent update or ``agent-rollback``. None when that is not so.
    """
    from .entry import BOOT_FILE, MAX_ATTEMPTS

    value = config.get("agent_root")
    if not value or _running_version(config, prefix) is not None:
        return None
    root = Path(value)
    try:
        boot = load_json(root / BOOT_FILE)
        current = _state(root).get("current")
    except (OSError, AgentError, ValueError):
        return None
    attempts = boot.get("attempts")
    if not isinstance(current, str) or boot.get("candidate") != current:
        return None
    return current if isinstance(attempts, int) and attempts >= MAX_ATTEMPTS else None


SELFCHECK_COLLECTIONS = (("operations", "selfcheck_journal_unreadable"), ("plans", "selfcheck_plans_unreadable"))


def selfcheck(config: "Config") -> JSON:
    """``selfcheck``: the new agent reads this node's state with its own code before the switch (#1236).

    It loads its configuration and modules, reads every operation and plan the running agent wrote
    and the active record, and opens a socket in a temporary directory. Writes nothing in the agent's
    storage. A file that is not JSON is skipped: any agent sets it aside (#1235); a JSON record this
    code cannot read refuses the new version before the switch.
    """
    from . import catalogue, environments, paths, planning, releases, rescue, server  # noqa: F401 - import check

    root = Path(config["storage_root"])
    if not root.is_dir():
        raise AgentError("storage_root_missing")
    for collection, code in SELFCHECK_COLLECTIONS:
        directory = root / collection
        if not directory.is_dir():
            continue
        for path in directory.glob("*.json"):
            if path.name.startswith(".") or path.is_symlink():
                continue
            try:
                value = load_json(path)
            except AgentError:
                continue  # Not JSON: set aside by any agent that lists it (#1235).
            if not isinstance(value, dict) or (
                collection == "operations" and not all(key in value for key in ("created_at", "state"))
            ):
                raise AgentError(code, 409)
    active = root / "active.json"
    if active.exists():
        try:
            state = load_json(active)
        except AgentError:
            raise AgentError("selfcheck_active_unreadable", 409) from None
        if not isinstance(state, dict) or not isinstance(state.get("inventory"), dict):
            raise AgentError("selfcheck_active_unreadable", 409)
    try:
        with tempfile.TemporaryDirectory(prefix="sk-selfcheck-") as scratch:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.bind(str(Path(scratch) / "s"))
                probe.listen(1)
    except OSError:
        raise AgentError("selfcheck_socket_failed", 409) from None
    return {"ok": True, "version": agent_version()}
