"""Actual isolated release execution, cutover, backups and fixed operator hooks."""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

from packaging.markers import default_environment

from .config import read_environment
from .restore_sql import write_script
from .storage import (
    AgentError,
    atomic_bytes,
    atomic_json,
    file_hash,
    identifier,
    inventory_files,
    load_json,
    now,
    private_file,
)
from .types import JSON, StrPath

if TYPE_CHECKING:
    from .config import Config
    from .storage import Store

# Each command of an operation keeps its last output bytes in a private log (#244).
MAX_COMMAND_LOG_BYTES = 256 * 1024


def host_lists(netloc: str) -> tuple[str, str]:
    """``PGHOST`` and ``PGPORT`` of a DSN with one or several hosts (failover, #676).

    ``user:pw@h1:5432,[::1]:5433`` gives ``("h1,::1", "5432,5433")``; a host without a port gets 5432.
    """
    hosts, ports = [], []
    for item in netloc.rsplit("@", 1)[-1].split(","):
        if item.startswith("["):
            host, _, rest = item[1:].partition("]")
            port = rest.removeprefix(":")
        else:
            host, _, port = item.partition(":")
        if not host or (port and not port.isdigit()):
            raise AgentError("invalid_database_host")
        hosts.append(unquote(host))
        ports.append(port or "5432")
    return ",".join(hosts), ",".join(ports)


class Backend:
    def __init__(self, config: "Config", store: "Store") -> None:
        self.config = config
        self.store = store
        self.log_directory: Path | None = None

    @contextmanager
    def logging_to(self, operation_id: str) -> Iterator[Path]:
        """Inside an operation, every command writes its output to ``logs/<operation>/NN-<code>.log``.

        The files may hold anything a command printed with the owner credential in its environment:
        0700 directory and 0600 files inside the agent's private storage, never the API or stderr.
        """
        directory = self.store.root / "logs" / identifier(operation_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        previous, self.log_directory = self.log_directory, directory
        try:
            yield directory
        finally:
            self.log_directory = previous

    def _open_log(self, code: str) -> tuple[Path, int] | tuple[None, None]:
        """A new private log file (O_EXCL: never follows a planted link), or None outside an operation."""
        if self.log_directory is None:
            return None, None
        number = sum(1 for _ in self.log_directory.glob("*.log")) + 1
        path = self.log_directory / f"{number:02d}-{code}.log"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return path, descriptor

    @staticmethod
    def _bound_log(path: Path, descriptor: int) -> None:
        """Keep the last MAX_COMMAND_LOG_BYTES of the output."""
        os.close(descriptor)
        size = path.stat().st_size
        if size > MAX_COMMAND_LOG_BYTES:
            with path.open("rb") as handle:
                handle.seek(size - MAX_COMMAND_LOG_BYTES)
                tail = handle.read()
            with path.open("r+b") as handle:
                handle.write(tail)
                handle.truncate()

    def run(
        self,
        arguments: Sequence[StrPath],
        *,
        env: dict[str, str] | None = None,
        cwd: StrPath | None = None,
        code: str = "command_failed",
    ) -> None:
        path, descriptor = self._open_log(code)
        try:
            subprocess.run(
                [str(argument) for argument in arguments],
                env=env or self.operator_env(),
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL if descriptor is None else descriptor,
                stderr=subprocess.DEVNULL if descriptor is None else subprocess.STDOUT,
                check=True,
                timeout=self.config.get("command_timeout", 1800),
            )
        except (OSError, subprocess.SubprocessError):
            error = AgentError(code, 409)
            error.log = path.name if path else None
            raise error from None
        finally:
            if path is not None and descriptor is not None:
                self._bound_log(path, descriptor)

    def capture(
        self,
        arguments: Sequence[StrPath],
        *,
        env: dict[str, str] | None = None,
        cwd: StrPath | None = None,
        code: str = "command_failed",
    ) -> bytes:
        # stdout is data, kept in memory; only stderr goes to the operation log.
        path, descriptor = self._open_log(code)
        try:
            result = subprocess.run(
                [str(argument) for argument in arguments],
                env=env or self.operator_env(),
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if descriptor is None else descriptor,
                check=True,
                timeout=self.config.get("command_timeout", 1800),
            )
            if len(result.stdout) > 16 * 1024 * 1024:
                raise AgentError("command_output_too_large", 409)
            return result.stdout
        except (OSError, subprocess.SubprocessError):
            error = AgentError(code, 409)
            error.log = path.name if path else None
            raise error from None
        finally:
            if path is not None and descriptor is not None:
                self._bound_log(path, descriptor)

    def preflight(self, release: StrPath) -> None:
        """Configuration problems that would otherwise surface after maintenance and drain (#246)."""
        for source in self.config.get("recovery_paths", []):
            source = Path(source)
            if not source.is_absolute() or source.is_symlink() or not source.exists():
                raise AgentError("invalid_recovery_path", 409)
            if source.is_dir() and any(path.is_symlink() for path in source.rglob("*")):
                raise AgentError("recovery_path_symlink", 409)
        for key, default in (
            ("pg_dump", "/usr/bin/pg_dump"),
            ("pg_restore", "/usr/bin/pg_restore"),
            ("psql", "/usr/bin/psql"),
        ):
            tool = Path(self.config.get(key, default))
            if not tool.is_file() or not os.access(tool, os.X_OK):
                raise AgentError("backup_tool_unavailable", 409)
        if self.config.get("smoke_token_file"):
            try:
                private_file(self.config["smoke_token_file"])
            except OSError:
                raise AgentError("insecure_private_file", 409) from None
        if self.backup_mode() == "external" and self.config["backup"].get("restore_point", True):
            # pg_create_restore_point needs a superuser or a GRANT from the database administrator (#683).
            allowed = self.capture(
                [
                    self.config.get("psql", "/usr/bin/psql"),
                    "-X",
                    "-At",
                    "-c",
                    "SELECT has_function_privilege(current_user, 'pg_create_restore_point(text)', 'EXECUTE')",
                ],
                env=self.pg_environment(release),
                code="restore_point_check_failed",
            )
            if allowed.strip() != b"t":
                raise AgentError("restore_point_not_permitted", 409)

    def backup_mode(self) -> str:
        """``pg_dump`` (default) or ``external``: continuous backup (PITR) of the operator (#683)."""
        return str((self.config.get("backup") or {}).get("mode", "pg_dump"))

    def target_environment(self) -> Any:
        script = "import json,os,platform,sys; print(json.dumps(dict(implementation_name=sys.implementation.name,implementation_version=platform.python_version(),os_name=os.name,platform_machine=platform.machine(),platform_release=platform.release(),platform_system=platform.system(),platform_version=platform.version(),python_full_version=platform.python_version(),platform_python_implementation=platform.python_implementation(),python_version='.'.join(map(str,sys.version_info[:2])),sys_platform=sys.platform)))"
        return json.loads(
            self.capture([self.config.get("python", sys.executable), "-c", script], code="target_python_unavailable")
        )

    def operator_env(self) -> dict[str, str]:
        return {
            "PATH": self.config.get("operator_path", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "HOME": self.config["storage_root"],
        }

    def hook(self, name: str, release: StrPath, operation: str | None = None) -> None:
        replacements = {
            "{release}": str(release),
            "{active}": self.config["active_link"],
            "{operation}": str(operation or ""),
        }
        arguments = self.config["commands"][name]
        for old, new in replacements.items():
            arguments = [argument.replace(old, new) for argument in arguments]
        self.run(arguments, code=f"{name}_failed")

    def prepare(self, release: Path) -> None:
        self.run([self.config.get("python", sys.executable), "-m", "venv", release / ".venv"], code="venv_failed")
        self.run(
            [
                release / ".venv/bin/python",
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-index",
                "--only-binary=:all:",
                "--find-links",
                release / "wheels",
                "--require-hashes",
                "-r",
                release / "requirements.lock",
            ],
            code="dependencies_failed",
        )
        self.run([release / ".venv/bin/python", "-m", "pip", "check"], code="dependency_conflict")

    def python(
        self, release: StrPath, arguments: Sequence[StrPath], profile: str, *, code: str = "release_command_failed"
    ) -> None:
        self.run(
            [Path(release) / ".venv/bin/python", *arguments],
            env=self.config.environment(profile, release),
            cwd=release,
            code=code,
        )

    def manage(
        self, release: StrPath, arguments: Sequence[StrPath], profile: str, *, code: str = "management_command_failed"
    ) -> None:
        self.python(release, ["manage.py", *arguments], profile, code=code)

    def probe(self, release: StrPath) -> Any:
        path = self.store.root / f"probe-{uuid4()}.json"
        try:
            # Keep sys.path rooted in the release, not beside the agent's config.py.
            runner = "import runpy,sys; script=sys.argv.pop(1); runpy.run_path(script, run_name='__main__')"
            self.python(
                release,
                ["-c", runner, Path(__file__).with_name("probe.py"), path],
                "migration",
                code="migration_graph_failed",
            )
            return load_json(path)
        finally:
            path.unlink(missing_ok=True)

    def export_schema(self, release: StrPath, app_label: str, destination: StrPath, profile: str = "runtime") -> None:
        temporary = self.store.root / "probe" / f"schema-{uuid4()}.json"
        temporary.parent.mkdir(exist_ok=True, mode=0o700)
        try:
            self.manage(
                release,
                ["export_record_schema", "--app-label", app_label, "--output", temporary],
                profile,
                code="schema_export_failed",
            )
            atomic_bytes(destination, temporary.read_bytes(), 0o644)
        finally:
            temporary.unlink(missing_ok=True)

    def export_infrastructure(self, release: StrPath, destination: StrPath) -> None:
        temporary = self.store.root / "probe" / f"infrastructure-{uuid4()}.json"
        temporary.parent.mkdir(exist_ok=True, mode=0o700)
        try:
            self.manage(
                release,
                ["export_infrastructure_inventory", "--output", temporary],
                "migration",
                code="infrastructure_export_failed",
            )
            atomic_bytes(destination, temporary.read_bytes(), 0o644)
        finally:
            temporary.unlink(missing_ok=True)

    def active(self) -> Path:
        path = Path(self.config["active_link"])
        if not path.is_symlink():
            raise AgentError("active_release_missing", 409)
        return path.resolve(strict=True)

    def cutover(self, release: StrPath) -> None:
        active = Path(self.config["active_link"])
        temporary = active.with_name(f".{active.name}.{uuid4()}")
        temporary.symlink_to(release, target_is_directory=True)
        os.replace(temporary, active)
        descriptor = os.open(active.parent, os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def has_worker_hooks(self) -> bool:
        commands = self.config["commands"]
        return "worker_stop" in commands and "worker_restart" in commands

    def stop_workers(self, release: StrPath, operation: str) -> None:
        """Stop the job workers and schedulers (#40): SIGTERM lets the current job finish."""
        if self.has_worker_hooks():
            self.hook("worker_stop", release, operation)

    def start_workers(self, release: StrPath, operation: str) -> None:
        if self.has_worker_hooks():
            self.hook("worker_restart", release, operation)

    def start(self, release: StrPath, operation: str) -> None:
        self.hook("restart", release, operation)
        self.start_workers(release, operation)

    def drain(self, release: StrPath, operation: str) -> None:
        self.hook("drain", release, operation)
        self.stop_workers(release, operation)

    def stop(self, release: StrPath, operation: str) -> None:
        self.hook("stop", release, operation)
        self.stop_workers(release, operation)

    def pg_environment(self, release: StrPath) -> dict[str, str]:
        result = self.operator_env()
        if self.config.get("backup_env_file"):
            url = urlsplit(read_environment(self.config["backup_env_file"])["MIGRATION_DATABASE_URL"])
        else:
            url = urlsplit(self.config.environment("migration", release)["MIGRATION_DATABASE_URL"])
        hosts, ports = host_lists(url.netloc)
        result.update(
            {
                "PGHOST": hosts,
                "PGPORT": ports,
                "PGDATABASE": unquote(url.path.lstrip("/")),
                "PGUSER": unquote(url.username or ""),
                "PGPASSWORD": unquote(url.password or ""),
            }
        )
        allowed = {
            "sslmode": "PGSSLMODE",
            "sslrootcert": "PGSSLROOTCERT",
            "sslcert": "PGSSLCERT",
            "sslkey": "PGSSLKEY",
            "options": "PGOPTIONS",
            "target_session_attrs": "PGTARGETSESSIONATTRS",
        }
        for key, values in parse_qs(url.query).items():
            if key not in allowed or len(values) != 1:
                raise AgentError("unsupported_backup_database_option")
            result[allowed[key]] = values[0]
        return result

    def backup(self, release: StrPath, operation: str) -> str:
        root = self.store.root / "backups" / operation
        if root.exists():
            # Preserve a partial snapshot left by a crash instead of merging or deleting it.
            root = root.with_name(f"{operation}-{uuid4()}")
        root.mkdir(mode=0o700, exist_ok=False)
        url = urlsplit(self.config.environment("migration", release)["MIGRATION_DATABASE_URL"])
        if url.scheme not in ("postgres", "postgresql"):
            raise AgentError("unsupported_database")  # The data layer is PostgreSQL only (#144).
        if self.backup_mode() == "external":
            return self._external_backup(root, release, operation)
        database = root / "database.dump"
        self.run(
            [
                self.config.get("pg_dump", "/usr/bin/pg_dump"),
                "--format=custom",
                "--schema=skeleton",
                "--file",
                database,
            ],
            env=self.pg_environment(release),
            code="backup_failed",
        )
        self.run([self.config.get("pg_restore", "/usr/bin/pg_restore"), "--list", database], code="backup_invalid")
        if not database.is_file() or database.stat().st_size == 0:
            raise AgentError("backup_invalid", 409)
        resources = self._snapshot_resources(root)
        metadata = {
            "id": operation,
            "database": str(database),
            "database_sha256": file_hash(database),
            "database_kind": url.scheme,
            "resources": resources,
            "previous_release": str(release),
        }
        return self._seal_backup(root, metadata)

    def _external_backup(self, root: Path, release: StrPath, operation: str) -> str:
        """No dump: a named restore point in the WAL, recorded with its LSN, and the resources (#683)."""
        point, lsn = "", ""
        if self.config["backup"].get("restore_point", True):
            name = f"skeleton-{operation}"
            output = self.capture(
                [
                    self.config.get("psql", "/usr/bin/psql"),
                    "-X",
                    "-At",
                    "-c",
                    f"SELECT pg_create_restore_point('{name}'), pg_current_wal_lsn()",
                ],
                env=self.pg_environment(release),
                code="restore_point_failed",
            )
            point, _, lsn = output.decode().strip().partition("|")
            point = name if point else ""
        metadata = {
            "id": operation,
            "kind": "external",
            "restore_point": point,
            "lsn": lsn,
            "created_at": now(),
            "resources": self._snapshot_resources(root),
            "previous_release": str(release),
        }
        return self._seal_backup(root, metadata)

    def _seal_backup(self, root: Path, metadata: JSON) -> str:
        atomic_json(root / "backup.json", metadata)
        for path in root.rglob("*"):
            os.chmod(path, 0o700 if path.is_dir() else 0o600)
        return str(root / "backup.json")

    def _snapshot_resources(self, root: Path) -> list[JSON]:
        resources = []
        for index, source in enumerate(self.config.get("recovery_paths", [])):
            source = Path(source)
            if not source.is_absolute() or source.is_symlink() or not source.exists():
                raise AgentError("invalid_recovery_path", 409)
            target = root / "resources" / str(index)
            target.parent.mkdir(exist_ok=True, mode=0o700)
            if source.is_dir():
                if any(path.is_symlink() for path in source.rglob("*")):
                    raise AgentError("recovery_path_symlink", 409)
                shutil.copytree(source, target)
                hashes = inventory_files(target)
            else:
                shutil.copy2(source, target)
                hashes = {".": {"sha256": file_hash(target)}}
            resources.append(
                {"path": str(source), "snapshot": str(target), "directory": source.is_dir(), "files": hashes}
            )
        return resources

    def restore(self, backup: StrPath, release: StrPath) -> None:
        metadata = load_json(backup)
        if metadata.get("kind") == "external":
            # The database comes back through the operator's PITR, never here (#683).
            raise AgentError(
                "external_restore_required",
                409,
                [
                    {
                        "code": "restore_point",
                        "component": metadata.get("restore_point") or "none",
                        "found": metadata.get("lsn") or "unknown",
                        "required": metadata.get("created_at") or "unknown",
                    }
                ],
            )
        database = Path(metadata["database"])
        if file_hash(database) != metadata["database_sha256"]:
            raise AgentError("backup_hash_conflict", 409)
        for resource in metadata["resources"]:
            target = Path(resource["snapshot"])
            hashes = inventory_files(target) if resource["directory"] else {".": {"sha256": file_hash(target)}}
            if hashes != resource["files"]:
                raise AgentError("backup_hash_conflict", 409)
        if metadata["database_kind"] not in ("postgres", "postgresql"):
            raise AgentError("unsupported_database", 409)  # Only pg_dump snapshots are restorable.
        # Combine schema reset and restore in ONE PostgreSQL transaction so an interrupted
        # restore rolls back completely instead of leaving an empty schema (#920). The schema is
        # emptied, never recreated, and the dump's settings fit the server (restore_sql, #989).
        probe = self.store.root / "probe"
        probe.mkdir(exist_ok=True, mode=0o700)
        dump_sql = probe / f"restore-dump-{uuid4().hex}.sql"
        script = probe / f"restore-{uuid4().hex}.sql"
        try:
            self.run(
                [
                    self.config.get("pg_restore", "/usr/bin/pg_restore"),
                    "--no-owner",
                    "--file",
                    dump_sql,
                    database,
                ],
                env=self.pg_environment(release),
                code="restore_failed",
            )
            descriptor = os.open(script, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                if hasattr(os, "fchmod"):
                    os.fchmod(output.fileno(), 0o600)
                if not dump_sql.is_file():
                    raise AgentError("restore_failed", 409)  # Never an emptied schema without the dump.
                with dump_sql.open("rb") as source_sql:
                    write_script(source_sql, output)
            self.run(
                [
                    self.config.get("psql", "/usr/bin/psql"),
                    "--no-psqlrc",
                    "--single-transaction",
                    "--set",
                    "ON_ERROR_STOP=1",
                    "--file",
                    script,
                ],
                env=self.pg_environment(release),
                code="restore_failed",
            )
        finally:
            dump_sql.unlink(missing_ok=True)
            script.unlink(missing_ok=True)
        for resource in metadata["resources"]:
            source, target = Path(resource["snapshot"]), Path(resource["path"])
            if resource["directory"]:
                # Writes are drained; replace exact backed-up trees, not a merge that leaves new files.
                displaced = target.with_name(f".{target.name}.recovery-{uuid4()}")
                restored = target.with_name(f".{target.name}.restore-{uuid4()}")
                shutil.copytree(source, restored)
                if target.exists():
                    os.replace(target, displaced)
                os.replace(restored, target)
                # The displaced resource is durable recovery evidence, not silently deleted.
            else:
                atomic_bytes(target, source.read_bytes(), source.stat().st_mode & 0o777)


class ComposeBackend(Backend):
    def preflight(self, release: StrPath) -> None:
        super().preflight(release)
        docker = Path(self.config.get("docker", "/usr/bin/docker"))
        if not docker.is_file() or not os.access(docker, os.X_OK):
            raise AgentError("docker_unavailable", 409)

    def image(self, release: StrPath) -> str:
        return f"{self.config['compose'].get('image_repository', 'skeleton-managed')}:{Path(release).name}"

    def base_arguments(self) -> list[StrPath]:
        compose = self.config["compose"]
        return [
            self.config.get("docker", "/usr/bin/docker"),
            "compose",
            "--project-name",
            compose["project"],
            "--env-file",
            compose["env_file"],
            "--file",
            compose["file"],
        ]

    @contextmanager
    def composed(self, release: StrPath, profile: str = "runtime") -> Iterator[list[StrPath]]:
        """Compose arguments with a private override that exists only while the command runs (#245).

        The override holds the whole environment of the profile, the owner credential included for
        ``migration``: it is written 0600 under a unique name and removed afterwards, even on failure.
        """
        path = self.override(release, profile)
        try:
            yield [*self.base_arguments(), "--file", path]
        finally:
            Path(path).unlink(missing_ok=True)

    def remove_stale_overrides(self) -> int:
        """Overrides left by a run that ended abruptly; the daemon removes them when it starts."""
        removed = 0
        for path in self.store.root.glob("compose-*.json"):
            if path.is_file() and not path.is_symlink():
                path.unlink(missing_ok=True)
                removed += 1
        return removed

    def override(self, release: StrPath, profile: str) -> Path:
        compose = self.config["compose"]
        release = Path(release)
        path = self.store.root / f"compose-{release.name}-{profile}-{uuid4()}.json"
        env: dict[str, Any] = self.config.environment("runtime" if profile == "export" else profile, release)
        service = compose["migrator_service"] if profile == "migration" else compose["web_service"]
        # Compose merges environment mappings. Explicitly unset every inherited key
        # before applying the selected private profile, including env_file entries.
        rendered = json.loads(
            self.capture([*self.base_arguments(), "config", "--format", "json"], code="compose_configuration_failed")
        )
        inherited = rendered["services"][service].get("environment", {})
        env = {**{key: None for key in inherited}, **env}
        env["PATH"] = "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin"
        volumes = [{"type": "bind", "source": str(release), "target": str(release), "read_only": profile != "build"}]
        marker_parent = str(Path(self.config["maintenance_marker"]).parent)
        volumes.append({"type": "bind", "source": marker_parent, "target": marker_parent, "read_only": True})
        if profile in ("migration", "export"):
            probe = self.store.root / "probe"
            probe.mkdir(exist_ok=True, mode=0o700)
            volumes.append({"type": "bind", "source": str(probe), "target": str(probe), "read_only": False})
        if profile == "migration":
            operations = self.store.root / "operations"
            volumes.append({"type": "bind", "source": str(operations), "target": str(operations), "read_only": True})
        specification = {
            "image": self.image(release),
            "working_dir": str(release),
            "environment": env,
            "volumes": volumes,
            "read_only": profile != "build",
            "user": str(compose.get("runtime_uid", 10001)),
        }
        if profile in ("migration", "export", "build"):
            specification["entrypoint"] = []
            specification["user"] = str(compose.get("migration_uid", os.getuid()))
        services = {service: specification}
        if profile == "runtime":
            # Workers run the web image and environment of the same release; their command stays.
            for worker in self.worker_services():
                services[worker] = dict(specification)
        atomic_json(path, {"services": services})
        return path

    def worker_services(self) -> list[str]:
        return list(self.config["compose"].get("worker_services", []))

    def build_image(self, release: StrPath) -> None:
        self.run(
            [
                self.config.get("docker", "/usr/bin/docker"),
                "build",
                "--network=none",
                "--build-arg",
                f"RELEASE_BASE={self.config['compose']['base_image']}",
                "--file",
                self.config["compose"]["dockerfile"],
                "--tag",
                self.image(release),
                release,
            ],
            code="image_build_failed",
        )

    def prepare(self, release: Path) -> None:
        # Preview executes the same environment that will run the final Compose migrator/web.
        self.build_image(release)
        actual = json.loads(
            self.capture(
                [
                    self.config.get("docker", "/usr/bin/docker"),
                    "run",
                    "--rm",
                    "--network=none",
                    "--entrypoint",
                    "/opt/venv/bin/python",
                    self.image(release),
                    "-c",
                    "import json; from packaging.markers import default_environment; print(json.dumps(default_environment()))",
                ],
                code="image_environment_failed",
            )
        )
        expected = self.target_environment()
        if any(
            actual[key] != expected[key]
            for key in ("python_full_version", "platform_machine", "implementation_name", "sys_platform")
        ):
            raise AgentError("image_target_environment_mismatch", 409)

    def python(
        self, release: StrPath, arguments: Sequence[StrPath], profile: str, *, code: str = "release_command_failed"
    ) -> None:
        compose = self.config["compose"]
        service = compose["migrator_service"] if profile == "migration" else compose["web_service"]
        # No secrets on argv. The private generated override contains profile-specific environment.
        with self.composed(release, profile) as base:
            self.run(
                [*base, "run", "--rm", "--no-deps", "--entrypoint", "/opt/venv/bin/python", service, *arguments],
                code=code,
            )

    def probe(self, release: StrPath) -> Any:
        temporary = self.store.root / "probe"
        temporary.mkdir(exist_ok=True, mode=0o700)
        script = temporary / "probe.py"
        atomic_bytes(script, Path(__file__).with_name("probe.py").read_bytes())
        path = temporary / f"{uuid4()}.json"
        try:
            self.python(release, [script, path], "migration", code="migration_graph_failed")
            return load_json(path)
        finally:
            path.unlink(missing_ok=True)

    def target_environment(self) -> Any:
        supplied = self.config["compose"].get("target_environment")
        if not isinstance(supplied, dict) or not all(
            key in supplied for key in ("python_full_version", "python_version", "platform_machine", "sys_platform")
        ):
            raise AgentError("compose_target_environment_required")
        return {**default_environment(), **supplied}

    def export_schema(self, release: StrPath, app_label: str, destination: StrPath, profile: str = "export") -> None:
        return super().export_schema(release, app_label, destination, profile=profile)

    def start(self, release: StrPath, operation: str) -> None:
        with self.composed(release) as base:
            rendered = json.loads(
                self.capture([*base, "config", "--format", "json"], code="compose_configuration_failed")
            )
            for service in (self.config["compose"]["web_service"], *self.worker_services()):
                environment = rendered["services"][service].get("environment", {})
                if environment.get("MIGRATION_DATABASE_URL"):
                    raise AgentError("migration_secret_in_runtime", 409)
            self.run(
                [
                    *base,
                    "up",
                    "--detach",
                    "--no-deps",
                    "--no-build",
                    "--force-recreate",
                    self.config["compose"]["web_service"],
                ],
                code="compose_restart_failed",
            )
        self.hook("restart", release, operation)
        self.start_workers(release, operation)

    def stop_workers(self, release: StrPath, operation: str) -> None:
        if self.worker_services():
            with self.composed(release) as base:
                self.run([*base, "stop", *self.worker_services()], code="compose_worker_stop_failed")
        super().stop_workers(release, operation)

    def start_workers(self, release: StrPath, operation: str) -> None:
        if self.worker_services():
            with self.composed(release) as base:
                self.run(
                    [*base, "up", "--detach", "--no-deps", "--no-build", "--force-recreate", *self.worker_services()],
                    code="compose_worker_restart_failed",
                )
        super().start_workers(release, operation)

    def drain(self, release: StrPath, operation: str) -> None:
        self.hook("drain", release, operation)
        self.stop(release, operation)

    def stop(self, release: StrPath, operation: str) -> None:
        with self.composed(release) as base:
            self.run([*base, "stop", self.config["compose"]["web_service"]], code="compose_stop_failed")
        self.hook("stop", release, operation)
        self.stop_workers(release, operation)


def backend_for(config: "Config", store: "Store") -> "Backend":
    return ComposeBackend(config, store) if config["backend"] == "compose" else Backend(config, store)
