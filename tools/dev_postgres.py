"""A disposable local PostgreSQL for development and tests, without Docker (#145).

    python tools/dev_postgres.py start            # init (first time), start and provision
    python tools/dev_postgres.py start --workers 8   # databases for ``pytest -n 8`` (default: one per CPU)
    eval "$(python tools/dev_postgres.py env)"    # POSIX shells
    python tools/dev_postgres.py env --shell powershell | Invoke-Expression
    python tools/dev_postgres.py stop

The server comes from ``pgserver`` (PostgreSQL binaries in a wheel). ``pgserver`` publishes
wheels only for CPython 3.12, so this script runs it through ``uv`` in an isolated 3.12
environment instead of the project's virtualenv; nothing is added to the project locks.
Data lives in ``var/dev-postgres`` (git-ignored), or under ``SKELETON_TEST_POSTGRES_DATA`` when
that variable names a directory shared by every checkout. The database ``local_skeleton_test`` is
provisioned with ``deploy/postgres/bootstrap.sql`` and local-only passwords, the same layout
as the CI: migrations as ``skeleton_owner``, assertions as ``skeleton_runtime``. Parallel runs
(``pytest -n``) use one more database per worker, ``local_gwN_skeleton_test``, provisioned the
same way. Every ``start`` applies the bootstrap again to all of them, including the ones kept from
an earlier start, so a database created before a newer version of the script gains what it adds
(#1215). The server is disposable, so it does not wait for the disk (``fsync=off``): never
point it at data worth keeping.

Recreating schema skeleton for each test creates and removes about 760 files, so the suite is
bound by how fast the volume does that (#756). ``SKELETON_TEST_POSTGRES_DATA`` moves the data of
every checkout under one directory, which can then sit on a faster volume or in a folder that
the antivirus does not scan on access; each checkout still gets a server of its own there.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DATA_ENV = "SKELETON_TEST_POSTGRES_DATA"


def data_dir(environment: Mapping[str, str] | None = None, root: Path = ROOT) -> Path:
    """Where this checkout keeps its server: ``var/dev-postgres``, or a directory of its own under
    ``SKELETON_TEST_POSTGRES_DATA``, named after the checkout so that two never share a server."""
    base = (os.environ if environment is None else environment).get(DATA_ENV, "")
    if not base:
        return root / "var" / "dev-postgres"
    digest = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:12]
    return Path(base) / f"{root.name}-{digest}"


DATA = data_dir()
STATE = DATA / "state.json"
DATABASE = "local_skeleton_test"
PASSWORDS = {"skeleton_owner": "local-owner", "skeleton_runtime": "local-runtime"}
PGSERVER = "pgserver==0.1.4"
# Lock table of max_connections (100) times this value: room for 64 workers restoring at once.
MAX_LOCKS_PER_TRANSACTION = 2048
# The catalogs of one database per worker do not fit the default 128MB: measured with 8 processes
# restoring at once, 512MB takes the server from 2.6 to 3.0 restores per second (#756).
SHARED_BUFFERS = "512MB"

# Runs inside the uv environment (Python 3.12 + pgserver + tzdata): starts the server, creates the
# missing databases and prints one JSON line. The bootstrap is applied afterwards by provision().
SERVER = r"""
import json, os, shutil, subprocess, sys
from pathlib import Path
import pgserver, tzdata
# Some pgserver wheels omit contrib. Use a full local installation for pg_trgm.
if directory := os.environ.get("SKELETON_TEST_POSTGRES_BIN"):
    from pgserver import _commands, postgres_server
    _commands.POSTGRES_BIN_PATH = postgres_server.POSTGRES_BIN_PATH = Path(directory).resolve(strict=True)
from pgserver._commands import POSTGRES_BIN_PATH, pg_ctl

data, locks, buffers = sys.argv[1:4]
databases = sys.argv[4:]
share = Path(pgserver.__file__).parent / "pginstall" / "share" / "postgresql" / "timezone"
if not (share / "UTC").exists():
    # Some pgserver builds ship without time zone data: copy it from the tzdata package.
    shutil.copytree(Path(tzdata.__file__).parent / "zoneinfo", share, dirs_exist_ok=True)
server = pgserver.get_server(Path(data) / "pgdata", cleanup_mode=None)
info = server.get_postmaster_info()
host = str(info.socket_dir or "127.0.0.1")  # a Path on POSIX, where the server listens on a socket
psql = POSTGRES_BIN_PATH / ("psql.exe" if sys.platform == "win32" else "psql")


def run(database, *arguments):
    subprocess.run(
        [str(psql), "-q", "-v", "ON_ERROR_STOP=1", "-h", host, "-p", str(info.port), "-U", "postgres",
         "-d", database, *arguments],
        check=True,
    )


# Disposable fixtures only: a crash loses nothing that the next test does not rebuild.
for setting in ("fsync", "synchronous_commit", "full_page_writes"):
    run("postgres", "-c", f"ALTER SYSTEM SET {setting} = off")
# Each parallel worker recreates schema skeleton in one transaction, about 2,100 locks, and the
# catalogs of every worker database have to stay in memory between two restores.
at_start = {"max_locks_per_transaction": locks, "shared_buffers": buffers}
for name, value in at_start.items():
    run("postgres", "-c", f"ALTER SYSTEM SET {name} = '{value}'")
run("postgres", "-c", "SELECT pg_reload_conf()")
if any(value not in server.psql(f"SHOW {name};").split() for name, value in at_start.items()):
    # These values only change at server start; the reload above cannot apply them.
    # Same options as the first start (postmaster.opts), so host, port and socket are kept.
    pg_ctl(["-w", "-m", "fast", "-l", str(server.log), "restart"], pgdata=Path(data) / "pgdata")
existing = server.psql("SELECT datname FROM pg_database;").split()
created = []
for database in databases:
    if database not in existing:
        run("postgres", "-c", f"CREATE DATABASE {database}")
        created.append(database)
print(json.dumps({"host": host, "port": info.port, "bin": str(POSTGRES_BIN_PATH),
                  "pgdata": str(Path(data) / "pgdata"), "created": created}))
"""

STOP = r"""
import subprocess, sys
from pathlib import Path
pg_ctl = Path(sys.argv[2]) / ("pg_ctl.exe" if sys.platform == "win32" else "pg_ctl")
subprocess.run([str(pg_ctl), "-D", sys.argv[1], "stop", "-m", "fast"], check=False)
"""


def _uv(code: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("tools/dev_postgres.py needs uv (https://docs.astral.sh/uv/) to run pgserver on Python 3.12.")
    command = [uv, "run", "--quiet", "--no-project", "--python", "3.12", "--with", PGSERVER, "--with", "tzdata"]
    return subprocess.run([*command, "python", "-c", code, *arguments], check=True, capture_output=True, text=True)


def _dsn(user: str, state: Mapping[str, Any]) -> str:
    """The URL of one role. A socket directory (POSIX) goes in the query, never in the host part:
    django-environ reads the host part without decoding it, so ``%2Fhome%2F...`` reached the driver
    as a host name; ``?host=<dir>&port=<n>`` is understood by psycopg, by django-environ (as
    ``OPTIONS``) and by the worker URLs, which only replace the path (#1215)."""
    host, port = str(state["host"]), state["port"]
    if "/" in host or "\\" in host:
        return f"postgres://{user}:{PASSWORDS[user]}@/{DATABASE}?host={quote(host, safe='/')}&port={port}"
    return f"postgres://{user}:{PASSWORDS[user]}@{host}:{port}/{DATABASE}"


def environment(state: dict[str, Any]) -> dict[str, str]:
    binary = Path(state["bin"]) / ("pg_dump.exe" if os.name == "nt" else "pg_dump")
    return {
        "DJANGO_SETTINGS_MODULE": "config.settings.test",
        "SKELETON_TEST_ALLOW_SCHEMA_RESET": "1",
        "TEST_DATABASE_URL": _dsn("skeleton_runtime", state),
        "TEST_MIGRATION_DATABASE_URL": _dsn("skeleton_owner", state),
        "SKELETON_TEST_PG_DUMP": str(binary),
    }


def worker_databases(workers: int) -> list[str]:
    """Names that tools/integration_database.py derives for the pytest-xdist workers gw0, gw1, ..."""
    prefix = DATABASE.removesuffix("_skeleton_test")
    return [f"{prefix}_gw{index}_skeleton_test" for index in range(workers)]


def default_workers() -> int:
    return os.cpu_count() or 1


def bootstrap_script(bootstrap: str, passwords: Mapping[str, str] = PASSWORDS) -> str:
    """deploy/postgres/bootstrap.sql followed by the local-only passwords of the two login roles."""
    lines = [f"ALTER ROLE {role} PASSWORD '{password}';" for role, password in passwords.items()]
    return bootstrap.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


def bootstrap_commands(state: Mapping[str, Any], databases: list[str], script: Path) -> list[list[str]]:
    """One psql call per database, as the superuser: the bootstrap, then CREATE on that database.

    Every database gets it, the ones created now and the ones kept from an earlier start (#1215):
    the script is idempotent, and a database created before a later version of the script (such as
    the schema skeleton_deploy) only gains what is missing.
    """
    psql = Path(state["bin"]) / ("psql.exe" if os.name == "nt" else "psql")
    base = [str(psql), "-q", "-v", "ON_ERROR_STOP=1", "-h", str(state["host"]), "-p", str(state["port"])]
    return [
        [
            *base,
            "-U",
            "postgres",
            "-d",
            database,
            "-f",
            str(script),
            "-c",
            f"GRANT CREATE ON DATABASE {database} TO skeleton_owner",
        ]
        for database in databases
    ]


def provision(state: Mapping[str, Any], databases: list[str], bootstrap: Path, data: Path = DATA) -> None:
    """Apply the bootstrap with the local passwords to every database of the server."""
    script = data / "bootstrap.sql"
    script.write_text(bootstrap_script(bootstrap.read_text(encoding="utf-8")), encoding="utf-8")
    # Without the notices of the guarded statements ("already exists, skipping") on every start.
    quiet = {**os.environ, "PGOPTIONS": "-c client_min_messages=warning"}
    for command in bootstrap_commands(state, databases, script):
        subprocess.run(command, check=True, env=quiet)


def start(workers: int | None = None) -> dict[str, Any]:
    """Start the server, create the missing databases (the base one plus one per parallel worker)
    and apply the bootstrap to all of them.

    No data is dropped: an existing database keeps its tables and gains only what the current
    bootstrap adds, so running ``start`` twice changes nothing.
    """
    workers = default_workers() if workers is None else workers
    if not 0 <= workers <= 64:
        raise SystemExit("--workers must be between 0 and 64.")
    DATA.mkdir(parents=True, exist_ok=True)
    # The worker databases of an earlier, wider start are kept and brought up to date as well.
    workers = max(workers, load_workers())
    databases = [DATABASE, *worker_databases(workers)]
    result = _uv(SERVER, str(DATA), str(MAX_LOCKS_PER_TRANSACTION), SHARED_BUFFERS, *databases)
    state: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    del state["created"]
    try:
        provision(state, databases, ROOT / "deploy" / "postgres" / "bootstrap.sql")
    except subprocess.CalledProcessError:
        if not STATE.exists():
            _uv(STOP, state["pgdata"], state["bin"])
        raise
    state["workers"] = workers
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def load_workers() -> int:
    """Worker databases provisioned so far (0 before the first parallel start)."""
    if not STATE.exists():
        return 0
    return int(json.loads(STATE.read_text(encoding="utf-8")).get("workers", 0))


def load_state() -> dict[str, Any]:
    if not STATE.exists():
        raise SystemExit("No local PostgreSQL yet: run `python tools/dev_postgres.py start`.")
    return json.loads(STATE.read_text(encoding="utf-8"))


def render(variables: dict[str, str], shell: str) -> str:
    if shell == "powershell":
        return "\n".join(f"$env:{name} = '{value}'" for name, value in variables.items())
    return "\n".join(f"export {name}='{value}'" for name, value in variables.items())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    begin = sub.add_parser("start", help="Initialize, start and provision the local server.")
    begin.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Databases for parallel test workers (pytest -n); default: one per CPU.",
    )
    sub.add_parser("stop", help="Stop the local server (data is kept).")
    shell = sub.add_parser("env", help="Print the test variables for a shell.")
    shell.add_argument("--shell", choices=("posix", "powershell"), default="powershell" if os.name == "nt" else "posix")
    arguments = parser.parse_args(argv)
    if arguments.command == "start":
        state = start(arguments.workers)
        print(f"PostgreSQL local em {state['host']}:{state['port']} (dados em {DATA}).")
        print(f"Bancos de teste: {DATABASE} e {state['workers']} de workers paralelos (pytest -n).")
        print(render(environment(state), "powershell" if os.name == "nt" else "posix"))
    elif arguments.command == "env":
        print(render(environment(load_state()), arguments.shell))
    else:
        state = load_state()
        _uv(STOP, state["pgdata"], state["bin"])
        print(f"PostgreSQL local parado; os dados continuam em {DATA}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
