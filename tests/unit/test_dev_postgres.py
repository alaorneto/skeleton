"""Where ``tools/dev_postgres.py`` keeps the disposable server of a checkout (#756), without a server."""

import os
from pathlib import Path

from tools import dev_postgres


def test_data_stays_in_the_checkout_by_default(tmp_path):
    assert dev_postgres.data_dir({}, root=tmp_path) == tmp_path / "var" / "dev-postgres"
    assert dev_postgres.data_dir({dev_postgres.DATA_ENV: ""}, root=tmp_path) == tmp_path / "var" / "dev-postgres"


def test_a_shared_directory_gives_each_checkout_a_server_of_its_own(tmp_path):
    environment = {dev_postgres.DATA_ENV: str(tmp_path / "shared")}
    one = dev_postgres.data_dir(environment, root=tmp_path / "work" / "skeleton")
    other = dev_postgres.data_dir(environment, root=tmp_path / "worktrees" / "skeleton")
    assert one.parent == other.parent == tmp_path / "shared"
    assert one != other, "Two checkouts with the same folder name never share a server."
    assert one.name.startswith("skeleton-") and other.name.startswith("skeleton-")
    assert one == dev_postgres.data_dir(environment, root=tmp_path / "work" / "skeleton"), "Stable between runs."


def test_the_module_resolves_its_directory_once_from_the_environment():
    assert dev_postgres.DATA == dev_postgres.data_dir()
    assert dev_postgres.STATE == dev_postgres.DATA / "state.json"
    assert isinstance(dev_postgres.DATA, Path)


STATE = {"host": "/tmp/pg", "port": 5433, "bin": "/opt/pg/bin"}


def test_start_applies_the_bootstrap_to_every_database_not_only_the_new_ones(tmp_path):
    """A worker database created before the schema skeleton_deploy gains it on the next start (#1215)."""
    databases = ["local_skeleton_test", *dev_postgres.worker_databases(2)]
    script = tmp_path / "bootstrap.sql"
    commands = dev_postgres.bootstrap_commands(STATE, databases, script)
    assert len(commands) == len(databases)
    for database, command in zip(databases, commands, strict=True):
        assert command[0] == str(Path("/opt/pg/bin") / ("psql.exe" if os.name == "nt" else "psql"))
        assert command[command.index("-d") + 1] == database
        assert command[command.index("-f") + 1] == str(script)
        assert command[command.index("-c") + 1] == f"GRANT CREATE ON DATABASE {database} TO skeleton_owner"
        assert ["-v", "ON_ERROR_STOP=1"] == command[command.index("-v") : command.index("-v") + 2]
        assert command[command.index("-U") + 1] == "postgres"


def test_the_bootstrap_script_ends_with_the_local_passwords():
    script = dev_postgres.bootstrap_script("CREATE SCHEMA IF NOT EXISTS skeleton;\n")
    assert script == (
        "CREATE SCHEMA IF NOT EXISTS skeleton;\n"
        "ALTER ROLE skeleton_owner PASSWORD 'local-owner';\n"
        "ALTER ROLE skeleton_runtime PASSWORD 'local-runtime';\n"
    )


def test_provision_runs_one_command_per_database_without_notices(tmp_path, monkeypatch):
    bootstrap = tmp_path / "source.sql"
    bootstrap.write_text("SELECT 1;\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(dev_postgres.subprocess, "run", lambda command, **kwargs: calls.append((command, kwargs)))
    dev_postgres.provision(STATE, ["a_test", "b_test"], bootstrap, data=tmp_path)
    assert [command[command.index("-d") + 1] for command, _ in calls] == ["a_test", "b_test"]
    assert all(kwargs["check"] for _, kwargs in calls), "A failing bootstrap stops the start."
    assert all(kwargs["env"]["PGOPTIONS"] == "-c client_min_messages=warning" for _, kwargs in calls)
    assert (tmp_path / "bootstrap.sql").read_text(encoding="utf-8").startswith("SELECT 1;\n")


def test_start_keeps_the_worker_databases_of_an_earlier_wider_start(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(dev_postgres, "DATA", data)
    monkeypatch.setattr(dev_postgres, "STATE", data / "state.json")
    data.mkdir()
    (data / "state.json").write_text('{"workers": 3}', encoding="utf-8")
    seen = {}

    class Result:
        stdout = '{"host": "h", "port": 1, "bin": "/b", "pgdata": "/p", "created": []}\n'

    def uv(code, *arguments):
        seen["server"] = arguments
        return Result()

    monkeypatch.setattr(dev_postgres, "_uv", uv)
    monkeypatch.setattr(dev_postgres, "provision", lambda state, databases, bootstrap: seen.update(databases=databases))
    state = dev_postgres.start(1)
    expected = ["local_skeleton_test", *dev_postgres.worker_databases(3)]
    assert seen["databases"] == expected
    assert list(seen["server"][3:]) == expected
    assert state["workers"] == 3


def test_the_bootstrap_stays_idempotent_so_start_can_apply_it_again():
    """start applies deploy/postgres/bootstrap.sql to databases that already have it (#1215).

    Every CREATE is guarded and nothing removes or writes data: a statement outside these forms
    has to be made repeatable before it enters the script.
    """
    import re

    sql = (dev_postgres.ROOT / "deploy" / "postgres" / "bootstrap.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    # CREATE ON ... is the privilege of GRANT and REVOKE, not a statement.
    for statement in re.findall(r"\bCREATE\s+(?!ON\b)\w+(?:\s+\w+){0,3}", code, flags=re.IGNORECASE):
        kind = statement.split()[1].upper()
        if kind == "ROLE":
            continue  # Checked below: each one sits behind IF NOT EXISTS on pg_roles.
        assert "IF NOT EXISTS" in statement.upper(), statement
    for role in re.findall(r"CREATE ROLE (\w+)", code):
        assert f"IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') THEN\n        CREATE ROLE {role}" in code
    forbidden = re.findall(r"\b(DROP|TRUNCATE|DELETE|INSERT|UPDATE)\b", code, flags=re.IGNORECASE)
    assert not forbidden, forbidden


def test_a_socket_directory_goes_in_the_query_where_every_reader_finds_it():
    """On POSIX the server listens only on a socket; django-environ does not decode a host part (#1215)."""
    import environ
    from psycopg.conninfo import conninfo_to_dict

    from skeleton.testing.database import worker_database_url

    socket = "/home/dev/pg/skeleton-0123/pgdata"
    url = dev_postgres._dsn("skeleton_runtime", {"host": socket, "port": 5433})
    assert url == f"postgres://skeleton_runtime:local-runtime@/local_skeleton_test?host={socket}&port=5433"
    config = environ.Env.db_url_config(url)
    assert (config["NAME"], config["HOST"], config["OPTIONS"]) == (
        "local_skeleton_test",
        "",
        {"host": socket, "port": 5433},
    )
    worker = conninfo_to_dict(worker_database_url(url, "gw1"))
    assert (worker["dbname"], worker["host"], worker["port"]) == ("local_gw1_skeleton_test", socket, "5433")


def test_a_tcp_host_stays_in_the_host_part():
    url = dev_postgres._dsn("skeleton_owner", {"host": "127.0.0.1", "port": 5433})
    assert url == "postgres://skeleton_owner:local-owner@127.0.0.1:5433/local_skeleton_test"
