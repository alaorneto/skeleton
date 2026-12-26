"""Actual isolated release execution, cutover, backups and fixed operator hooks."""

import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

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
    log_internal_error,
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


def _files(root: Path) -> Iterator[Path]:
    if root.is_file():
        yield root
    elif root.is_dir():
        yield from (path for path in root.rglob("*") if path.is_file() and not path.is_symlink())


class Backend:
    # The command running now and the runs cancelled, so a preparation can be stopped (#1234). One
    # lock for every backend: a subclass of a test that skips __init__ still has them.
    _child: "subprocess.Popen[bytes] | None" = None
    _child_lock = threading.Lock()
    log_directory: Path | None = None

    def __init__(self, config: "Config", store: "Store") -> None:
        self.config = config
        self.store = store
        self.log_directory = None

    @property
    def _cancelled(self) -> set[str]:
        return self.__dict__.setdefault("_cancelled_runs", set())

    def cancel(self, run_id: str) -> bool:
        """Stop the command ``run_id`` (a plan's preparation) runs and every one after it.

        True when that run is in progress here; a run that already ended leaves nothing behind.
        """
        with self._child_lock:
            if self.log_directory is None or self.log_directory.name != run_id:
                return False
            self._cancelled.add(run_id)
            running = self._child
            if running is not None and running.poll() is None:
                running.kill()
            return True

    def cancelled(self, run_id: str) -> bool:
        with self._child_lock:
            return run_id in self._cancelled

    def _execute(self, arguments: list[str], *, stdout: Any, stderr: Any, env: dict[str, str], cwd: Any) -> bytes:
        """``subprocess.run(check=True)`` that a cancellation can stop; stdout when it is a pipe."""
        run_id = self.log_directory.name if self.log_directory is not None else None
        if run_id is not None and self.cancelled(run_id):
            raise AgentError("preparation_cancelled", 409)
        with subprocess.Popen(
            arguments, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr
        ) as process:
            with self._child_lock:
                self._child = process
                # A cancel() between the check above and this point found no child to kill (#1272).
                if run_id is not None and run_id in self._cancelled:
                    process.kill()
            try:
                output, _ = process.communicate(timeout=self.config.get("command_timeout", 1800))
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            finally:
                with self._child_lock:
                    self._child = None
        if run_id is not None and self.cancelled(run_id):
            raise AgentError("preparation_cancelled", 409)
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, arguments)
        return output or b""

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
            with self._child_lock:
                self._cancelled.discard(directory.name)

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
            self._execute(
                [str(argument) for argument in arguments],
                env=env or self.operator_env(),
                cwd=cwd,
                stdout=subprocess.DEVNULL if descriptor is None else descriptor,
                stderr=subprocess.DEVNULL if descriptor is None else subprocess.STDOUT,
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
            output = self._execute(
                [str(argument) for argument in arguments],
                env=env or self.operator_env(),
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if descriptor is None else descriptor,
            )
            if len(output) > 16 * 1024 * 1024:
                raise AgentError("command_output_too_large", 409)
            return output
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

    # restore_sql rewrites the session parameters pg_dump writes up to this major (#989): a newer
    # client may write one it does not know, which the server of the restore would refuse.
    KNOWN_CLIENT_MAJOR = 18
    BACKUP_SPACE_MARGIN = 1.1  # The custom format is compressed; the tables' size is an upper bound.
    # What a restore locks in its one transaction, counted from the catalog (#1542). A lock lives until
    # the commit, on every object and not only on the relations. ``DROP ... CASCADE`` takes the tables,
    # indexes and sequences, each TOAST table and its index, the constraints, defaults, policies,
    # triggers (four of the system per foreign key), routines and types; the dump then takes the new
    # relations, keys, routines and types. Measured on the schema of the core (836 relations): 5,959
    # locks held at the end, 6,069 by this count. Twice the relations would say 1,672.
    DATABASE_QUERY = """
WITH rel AS (
    SELECT oid, relkind, reltoastrelid FROM pg_class WHERE relnamespace = to_regnamespace('skeleton')
), counted AS (
    SELECT (SELECT count(*) FROM rel) AS relations,
        (SELECT 2 * count(*) FROM rel WHERE reltoastrelid <> 0) AS toast,
        (SELECT count(*) FROM pg_constraint WHERE connamespace = to_regnamespace('skeleton')) AS constraints,
        (SELECT count(*) FROM pg_constraint
            WHERE connamespace = to_regnamespace('skeleton') AND contype IN ('p', 'u', 'f', 'x')) AS keys,
        (SELECT count(*) FROM pg_attrdef JOIN rel ON rel.oid = adrelid)
        + (SELECT count(*) FROM pg_policy JOIN rel ON rel.oid = polrelid)
        + (SELECT count(*) FROM pg_trigger JOIN rel ON rel.oid = tgrelid) AS attached,
        (SELECT count(*) FROM pg_proc WHERE pronamespace = to_regnamespace('skeleton'))
        + (SELECT count(*) FROM pg_type WHERE typnamespace = to_regnamespace('skeleton')) AS named
)
SELECT current_setting('server_version_num'),
    (SELECT coalesce(sum(pg_table_size(oid)), 0) FROM rel WHERE relkind IN ('r', 'm', 'p')),
    relations,
    current_setting('max_locks_per_transaction'),
    current_setting('max_connections')::int + current_setting('max_prepared_transactions')::int
    + coalesce(current_setting('autovacuum_worker_slots', true), current_setting('autovacuum_max_workers'))::int
    + 1 + current_setting('max_worker_processes')::int + current_setting('max_wal_senders')::int,
    relations + toast + constraints + attached + named,
    relations + toast + keys + named
FROM counted
"""
    # What each relation the plan adds costs the DROP when the schema has nothing to compare with.
    LOCKS_PER_RELATION = 5
    CATALOG_LOCKS = 32  # The catalogs both halves read, once each.

    def restore_locks(self, relations: int, drop: int, create: int, added: int) -> int:
        """The locks a rollback needs after the migrations: it drops their schema, then recreates today's.

        A table of the plan is assumed to carry as many constraints, triggers and policies as the
        ones already there, and never fewer than :data:`LOCKS_PER_RELATION`.
        """
        per_relation = max(self.LOCKS_PER_RELATION, -(-drop // relations) if relations else 0)
        return drop + create + added * per_relation + self.CATALOG_LOCKS

    def client_major(self) -> int:
        """The major version of this image's ``pg_dump``, from ``pg_dump --version``."""
        import re

        output = self.capture(
            [self.config.get("pg_dump", "/usr/bin/pg_dump"), "--version"], code="database_check_failed"
        )
        match = re.search(rb"\(PostgreSQL\) (\d+)", output)
        if match is None:
            raise AgentError("database_check_failed", 409)
        return int(match.group(1))

    def database_checks(self, release: StrPath, added_relations: int = 0, *, restores: bool = True) -> JSON:
        """What would make the backup, the migrations or the restore fail, found before any maintenance (#1007).

        The preview puts the result in the plan and refuses with the reason; the execution runs it
        again before the maintenance. Refusals: a ``pg_dump`` older than the server
        (``backup_client_older_than_server``), too little free space in ``storage_root`` for the
        backup (``insufficient_backup_space``), a lock table too small for the restore in one
        transaction (``restore_lock_capacity``) and a ``pg_dump --schema-only`` with the owner that
        fails (``backup_rehearsal_failed``: connection, privileges or versions). A client newer than
        the restore knows is a warning. Never prints a value of the configuration.

        ``added_relations`` is what the plan's migrations add to the schema (``probe``): the restore
        that takes a failed operation back drops the schema they left, not today's (#1542). A rolling
        operation never restores (``restores`` False): the short lock table is then only a warning.
        """
        env = self.pg_environment(release)
        output = self.capture(
            [self.config.get("psql", "/usr/bin/psql"), "-X", "-At", "-F", " ", "-c", self.DATABASE_QUERY],
            env=env,
            code="database_check_failed",
        )
        try:
            values = [int(part) for part in output.decode().split()]
            server_num, table_bytes, relations, per_transaction, sessions, drop, create = values
        except ValueError:
            raise AgentError("database_check_failed", 409) from None
        server_major = server_num // 10000
        warnings = []
        if self.backup_mode() != "external":
            client = self.client_major()
            if client < server_major:
                raise AgentError("backup_client_older_than_server", 409)
            if client > self.KNOWN_CLIENT_MAJOR:
                warnings.append("backup_client_newer_than_known")
        else:
            client = None
        # The restore drops and creates every object of the schema in one transaction (#989, #1542).
        capacity = per_transaction * sessions
        locks_needed = self.restore_locks(relations, drop, create, added_relations)
        # An external backup is restored by its own tool, never by this transaction (#683).
        if self.backup_mode() != "external" and locks_needed > capacity:
            suggested = per_transaction
            while suggested * sessions < locks_needed:
                suggested *= 2
            detail = {
                "code": "restore_lock_capacity",
                "setting": "max_locks_per_transaction",
                "required": str(locks_needed),
                "found": str(capacity),
                "suggested": str(suggested),
            }
            if restores:
                raise AgentError("restore_lock_capacity", 409, details=[detail])
            warnings.append("restore_lock_capacity")
        resources = sum(
            path.stat().st_size for source in self.config.get("recovery_paths", []) for path in _files(Path(source))
        )
        needed = (
            int(table_bytes * self.BACKUP_SPACE_MARGIN) + resources if self.backup_mode() != "external" else resources
        )
        free = shutil.disk_usage(self.store.root).free
        if free < needed:
            raise AgentError("insufficient_backup_space", 409)
        if self.backup_mode() != "external":
            self.run(
                [
                    self.config.get("pg_dump", "/usr/bin/pg_dump"),
                    "--schema-only",
                    "--schema=skeleton",
                    "--file",
                    os.devnull,
                ],
                env=env,
                code="backup_rehearsal_failed",
            )
        return {
            "server_major": server_major,
            "client_major": client,
            "table_bytes": table_bytes,
            "backup_bytes_needed": needed,
            "backup_bytes_free": free,
            "relations": relations,
            "lock_capacity": capacity,
            "locks_needed": locks_needed,
            "warnings": warnings,
        }

    def open_sessions(self, release: StrPath) -> int | None:
        """Sessions of the runtime role still open in the database after the drain (#1007).

        Informative only: None when it cannot be read, and it never fails the operation. psql does
        not interpolate variables in ``-c``, so the role name, checked to be a plain identifier, goes
        in as a literal.
        """
        import re

        try:
            runtime = unquote(urlsplit(self.config.environment("runtime", release)["DATABASE_URL"]).username or "")
        except (KeyError, AgentError):
            return None
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", runtime):
            return None
        query = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"
        query += f" AND usename = '{runtime}'"  # noqa: S608 - a checked identifier, never quoted text
        try:
            output = self.capture(
                [self.config.get("psql", "/usr/bin/psql"), "-X", "-At", "-c", query],
                env=self.pg_environment(release),
                code="open_sessions_unread",
            )
            return int(output.decode().strip() or 0)
        except (AgentError, ValueError):
            return None

    REHEARSAL_KEYS = ("REHEARSAL_DATABASE_URL", "REHEARSAL_RUNTIME_DATABASE_URL")

    def rehearsal_urls(self) -> dict[str, str] | None:
        """The sibling database of the rehearsal (#1010), from ``rehearsal_env_file``; None when off."""
        if not self.config.get("rehearsal_env_file"):
            return None
        values = read_environment(self.config["rehearsal_env_file"])
        if any(not values.get(key) for key in self.REHEARSAL_KEYS):
            raise AgentError("invalid_rehearsal_configuration", 409)
        owner, runtime = (values[key] for key in self.REHEARSAL_KEYS)
        production = urlsplit(self.config.environment("migration", self.store.root)["MIGRATION_DATABASE_URL"])
        if any(
            urlsplit(url).path == production.path and urlsplit(url).netloc == production.netloc
            for url in (owner, runtime)
        ):
            raise AgentError("rehearsal_database_is_production", 409)  # Never the production database.
        return {"owner": owner, "runtime": runtime}

    def rehearse(self, release: StrPath, source: StrPath, *, atomic: bool) -> JSON:
        """The pending migrations of ``release`` over a copy of the production data (#1010).

        ``pg_dump`` of the production schema (no lock on writes), restored into the sibling database
        by the same path as a real restore, then the release's migrate (``migrate_atomic`` when the plan
        runs in one transaction) and ``check_skeleton_schema`` with the runtime role, both pointed at
        the sibling only. The sibling schema is emptied at the end, passed or failed. Returns
        ``{"state": "passed", "duration_s", "dump_bytes"}`` or raises the code of the step that failed.
        """
        import time

        from .restore_sql import EMPTY_SCHEMA

        urls = self.rehearsal_urls()
        if urls is None:
            raise AgentError("rehearsal_not_configured", 409)
        owner = self.pg_environment_for(urls["owner"])
        probe = self.store.root / "probe"
        probe.mkdir(exist_ok=True, mode=0o700)
        dump = probe / f"rehearsal-{uuid4().hex}.dump"
        release = Path(release)
        started = time.monotonic()
        try:
            self.run(
                [
                    self.config.get("pg_dump", "/usr/bin/pg_dump"),
                    "--format=custom",
                    "--schema=skeleton",
                    "--file",
                    dump,
                ],
                env=self.pg_environment(source),
                code="rehearsal_dump_failed",
            )
            size = dump.stat().st_size
            self.restore_dump(dump, owner, code="rehearsal_restore_failed")
            migrate = ["migrate_atomic", "--noinput"] if atomic else ["migrate", "--noinput"]
            sibling = {"MIGRATION_DATABASE_URL": urls["owner"], "DATABASE_URL": urls["runtime"]}
            self.run(
                [release / ".venv/bin/python", "manage.py", *migrate],
                env={**self.config.environment("migration", release), **sibling},
                cwd=release,
                code="rehearsal_migration_failed",
            )
            runtime = {**self.config.environment("runtime", release), "DATABASE_URL": urls["runtime"]}
            self.run(
                [release / ".venv/bin/python", "manage.py", "check_skeleton_schema"],
                env=runtime,
                cwd=release,
                code="rehearsal_schema_failed",
            )
            return {"state": "passed", "duration_s": round(time.monotonic() - started, 1), "dump_bytes": size}
        finally:
            dump.unlink(missing_ok=True)
            try:
                # Always empty: a copy of personal data never stays in the sibling (#1010).
                self.run(
                    [
                        self.config.get("psql", "/usr/bin/psql"),
                        "--no-psqlrc",
                        "--set",
                        "ON_ERROR_STOP=1",
                        "-c",
                        EMPTY_SCHEMA,
                    ],
                    env=owner,
                    code="rehearsal_cleanup_failed",
                )
            except AgentError as error:
                log_internal_error(error)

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

    # The lifecycle of the application services (#932): always the control volume of #651, never a
    # command line from the configuration. The same error codes as the former fixed hooks.
    SERVICES = {
        "drain": ("stop", ("web",)),
        "stop": ("stop", ("web",)),
        "restart": ("restart", ("web",)),
        "worker_stop": ("stop", ("worker", "scheduler")),
        "worker_restart": ("restart", ("worker", "scheduler")),
    }

    def hook(self, name: str, release: StrPath, operation: str | None = None) -> None:
        from .control import ControlError, request_and_wait

        action, services = self.SERVICES[name]
        control = self.config["service_control"]
        try:
            request_and_wait(
                Path(control["control_root"]),
                Path(control["state_root"]),
                list(services),
                action,
                timeout=float(control.get("timeout", self.config.get("command_timeout", 1800))),
                release=str(release) if action == "restart" else "",
                operation=str(operation or ""),
            )
        except ControlError:
            raise AgentError(f"{name}_failed") from None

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
        return self._script(release, "probe.py", "migration", code="migration_graph_failed")

    def _script(self, release: StrPath, script: str, profile: str, *arguments: str, code: str) -> Any:
        """The JSON a script of the agent writes when it runs in ``release``."""
        path = self.store.root / f"probe-{uuid4()}.json"
        try:
            # Keep sys.path rooted in the release, not beside the agent's config.py.
            runner = "import runpy,sys; script=sys.argv.pop(1); runpy.run_path(script, run_name='__main__')"
            self.python(release, ["-c", runner, Path(__file__).with_name(script), path, *arguments], profile, code=code)
            return load_json(path)
        finally:
            path.unlink(missing_ok=True)

    CHECK_TEXT = 600  # What the screen shows of the message of a check.

    def configured_settings(self, release: StrPath, names: Sequence[str]) -> set[str]:
        """Which of ``names`` have a value in the settings of ``release``, whoever gave it (#1546)."""
        result = self._script(release, "configuration_probe.py", "runtime", *names, code="configuration_check_failed")
        return set(result["configured"]) & set(names)

    def configuration_checks(self, release: StrPath) -> None:
        """What ``check --deploy`` will refuse after the migrations, refused before the maintenance (#1545).

        Same release, same runtime profile and same checks, so nothing is refused here that the
        operation would accept. The reasons go in the details, one for each error, without any secret.
        """
        from .oplogs import RedactionUnavailable, redact, secret_values

        result = self._script(release, "configuration_probe.py", "runtime", code="configuration_check_failed")
        if not result["errors"]:
            return
        details = []
        for error in result["errors"]:
            detail = {"code": "configuration_error", "component": error["id"] or "check"}
            try:
                secrets = secret_values(self)
                detail.update(
                    {key: redact(error[key], secrets)[: self.CHECK_TEXT] for key in ("message", "hint") if error[key]}
                )
            except RedactionUnavailable:
                pass  # The identifier alone: docs/checks.md explains it.
            details.append(detail)
        raise AgentError("configuration_checks_failed", 409, details=details)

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

    def stop_workers(self, release: StrPath, operation: str) -> None:
        """Stop the job workers and schedulers (#40): SIGTERM lets the current job finish."""
        self.hook("worker_stop", release, operation)

    def start_workers(self, release: StrPath, operation: str) -> None:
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
        if self.config.get("backup_env_file"):
            value = read_environment(self.config["backup_env_file"])["MIGRATION_DATABASE_URL"]
        else:
            value = self.config.environment("migration", release)["MIGRATION_DATABASE_URL"]
        return self.pg_environment_for(value)

    def pg_environment_for(self, value: str) -> dict[str, str]:
        """``PG*`` variables of a PostgreSQL URL, for pg_dump, pg_restore and psql."""
        result = self.operator_env()
        url = urlsplit(value)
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
        # Every byte read, not only the index (#1007): a truncated or unreadable dump stops the
        # operation before any migration.
        self.run(
            [self.config.get("pg_restore", "/usr/bin/pg_restore"), "--file", os.devnull, database],
            code="backup_invalid",
        )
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
        self.restore_dump(database, self.pg_environment(release), code="restore_failed")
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

    def restore_dump(self, database: Path, env: dict[str, str], *, code: str) -> None:
        """A custom-format dump into the schema ``skeleton`` of ``env``'s database, in one transaction."""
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
                env=env,
                code=code,
            )
            descriptor = os.open(script, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                if hasattr(os, "fchmod"):
                    os.fchmod(output.fileno(), 0o600)
                if not dump_sql.is_file():
                    raise AgentError(code, 409)  # Never an emptied schema without the dump.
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
                env=env,
                code=code,
            )
        finally:
            dump_sql.unlink(missing_ok=True)
            script.unlink(missing_ok=True)


def backend_for(config: "Config", store: "Store") -> "Backend":
    """The only backend (#932): a virtualenv per release under ``releases_root`` in the agent container."""
    return Backend(config, store)
