"""Deploy artifacts apply the hardening the project expects (#318); no Docker, systemd or database."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APPLICATION_SERVICES = ("agent", "web", "worker", "scheduler")
UNITS = ROOT / "deploy" / "systemd"


def compose_blocks(name="compose.yaml"):
    """Top-level blocks and service blocks of a compose file, read as text (PyYAML is not in the locks)."""
    text = (ROOT / name).read_text(encoding="utf-8")
    top = dict(re.findall(r"^(\S[^:\n]*):[^\n]*\n((?:[ #][^\n]*\n|\n)*)", text, re.MULTILINE))
    services = dict(re.findall(r"^  (\w[\w-]*):\n((?:    [^\n]*\n|\s*#[^\n]*\n)*)", top["services"], re.MULTILINE))
    return top, services


# The Coolify sandbox (#369) runs the same services; the agent migrates in both (#654).
COMPOSE_FILES = [
    ("compose.yaml", APPLICATION_SERVICES),
    ("compose.sandbox.yaml", APPLICATION_SERVICES),
]


@pytest.mark.parametrize(("name", "application"), COMPOSE_FILES)
def test_compose_application_services_are_hardened(name, application):
    top, services = compose_blocks(name)
    anchor = top["x-hardened"]
    assert "  read_only: true\n" in anchor
    assert re.search(r"  tmpfs:\n    - /tmp:size=\d+m,mode=1777\n", anchor)
    assert '  cap_drop: ["ALL"]\n' in anchor
    assert '  security_opt: ["no-new-privileges:true"]\n' in anchor
    for service in application:
        assert services[service].startswith("    <<: *hardened\n"), (name, service)
        for key in ("read_only", "cap_drop", "security_opt", "tmpfs"):
            assert f"    {key}:" not in services[service], (name, service, key)  # No override of the anchor.
    assert set(application) < set(services)
    if "postgres" in services:  # Only the sandbox brings its own database (#685).
        assert "<<: *hardened" not in services["postgres"]


def test_redis_password_is_not_in_rendered_command():
    _, services = compose_blocks("compose.sandbox.yaml")
    redis = services["redis"]
    command = next(line for line in redis.splitlines() if line.startswith("    command:"))
    assert "${REDIS_PASSWORD" not in command
    assert '\\"$$REDIS_PASSWORD\\"' in command  # Expanded by the container shell, not by Compose.
    assert "exec docker-entrypoint.sh redis-server" in command  # The image still drops to the redis user.
    assert "REDIS_PASSWORD: ${REDIS_PASSWORD:?" in redis


def test_data_server_redis_uses_tls_and_config_file_without_cli_password():
    _, services = compose_blocks("deploy/data-server/compose.yaml")
    redis = services["redis"]
    assert "--requirepass" not in redis
    assert "redis-entrypoint.sh" in redis
    assert "DATA_TLS_DIR" in redis
    assert "--tls" in redis
    entrypoint = (ROOT / "deploy" / "data-server" / "redis-entrypoint.sh").read_text(encoding="utf-8")
    assert "port 0" in entrypoint
    assert "tls-port 6379" in entrypoint
    assert "tls-cert-file /run/redis/server.crt" in entrypoint
    assert "tls-key-file /run/redis/server.key" in entrypoint
    assert "chmod 0600 /run/redis/server.key /run/redis/redis.conf" in entrypoint
    assert "exec docker-entrypoint.sh redis-server /run/redis/redis.conf" in entrypoint
    assert "--requirepass" not in entrypoint


def test_data_server_postgres_validates_cidr_and_pgbouncer_uses_scram_verifier():
    entrypoint = (ROOT / "deploy" / "data-server" / "postgres-entrypoint.sh").read_text(encoding="utf-8")
    assert "SKELETON_RUNTIME_DB_PASSWORD" not in entrypoint  # No plaintext password written to userlist.
    match = re.search(r"grep -Eq '([^']+)'", entrypoint)
    assert match is not None
    cidr_re = re.compile(match.group(1))
    assert cidr_re.fullmatch("10.0.0.0/8")
    assert cidr_re.fullmatch("192.168.1.0/24")
    assert cidr_re.fullmatch("fd00::/48")
    assert not cidr_re.fullmatch("10.0.0.0/8 trust")
    assert not cidr_re.fullmatch("10.0.0.0/8\nhost all all 0.0.0.0/0 trust")

    sync = (ROOT / "deploy" / "data-server" / "sync-pgbouncer-userlist.sh").read_text(encoding="utf-8")
    assert "pg_authid" in sync and "SCRAM-SHA-256" in sync and "chmod 0600" in sync


def test_cache_config_accepts_rediss_and_ssl_ca_certs(monkeypatch):
    import environ

    from skeleton.conf.base import cache_config

    monkeypatch.setenv("CACHE_URL", "rediss://:secret@redis.internal:6379/0")
    monkeypatch.setenv("SKELETON_CACHE_SSL_CA_CERTS", "/etc/ssl/data-ca.crt")
    cfg = cache_config(environ.Env())
    assert cfg["LOCATION"] == "rediss://:secret@redis.internal:6379/0"
    assert cfg["OPTIONS"]["ssl_ca_certs"] == "/etc/ssl/data-ca.crt"


def test_examples_are_optional_in_the_image():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG INCLUDE_EXAMPLES=true" in dockerfile
    assert re.search(r'if \[ "\$INCLUDE_EXAMPLES" != "true" \]; then rm -rf \./examples', dockerfile)


def unit(name):
    return (UNITS / name).read_text(encoding="utf-8").splitlines()


def test_systemd_units_exist_and_restrict_privileges():
    names = ("skeleton-web.service", "skeleton-worker.service", "skeleton-scheduler.service", "skeleton-agent.service")
    assert sorted(path.name for path in UNITS.glob("*.service")) == sorted(names)
    for name in names[:3]:
        lines = unit(name)
        for directive in (
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "PrivateTmp=yes",
            "PrivateDevices=yes",
            "ProtectKernelTunables=yes",
            "ProtectControlGroups=yes",
            "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        ):
            assert directive in lines, (name, directive)
        writable = next(line for line in lines if line.startswith("ReadWritePaths="))
        assert all(path.startswith("-/") for path in writable.removeprefix("ReadWritePaths=").split()), writable
    agent = unit("skeleton-agent.service")
    assert "ProtectHome=yes" in agent and "PrivateTmp=yes" in agent
    for directive in ("NoNewPrivileges=", "ProtectSystem=", "PrivateDevices=", "ProtectKernelTunables="):
        assert not any(line.startswith(directive) for line in agent), directive
    assert "sudo does not work under NoNewPrivileges=yes" in "\n".join(agent)  # The exception is explained.
    assert {"KillSignal=SIGTERM", "KillMode=mixed", "TimeoutStopSec=1800"} <= set(agent)  # Kept from #280.
    for name in names:
        lines = set(unit(name))
        assert "Restart=on-failure" in lines, name
        assert any(line.startswith("RestartSec=") for line in lines), name


def test_deploy_images_are_pinned_by_sha256_digest():
    pin_re = re.compile(r"@sha256:[0-9a-f]{64}\b")
    for rel in ("deploy/coolify/postgres.Dockerfile",):
        text = (ROOT / rel).read_text(encoding="utf-8")
        from_lines = [line.strip() for line in text.splitlines() if line.strip().startswith("FROM ")]
        assert from_lines and all(pin_re.search(line) for line in from_lines), (rel, from_lines)
    for rel in ("deploy/data-server/compose.yaml",):
        text = (ROOT / rel).read_text(encoding="utf-8")
        image_lines = [line.strip() for line in text.splitlines() if line.strip().startswith("image:")]
        assert image_lines and all(pin_re.search(line) for line in image_lines), (rel, image_lines)


def test_deployment_doc_references_unit_files():
    doc = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
    assert "skeleton-web.service" in doc and "skeleton-agent.service" in doc and "deploy/systemd/" in doc
    assert "# skeleton-web.service" not in doc and "# skeleton-agent.service" not in doc


def test_bootstrap_bounds_only_the_runtime_role():
    sql = (ROOT / "deploy" / "postgres" / "bootstrap.sql").read_text(encoding="utf-8")
    assert "REVOKE CONNECT, TEMP ON DATABASE" in sql
    assert "GRANT CONNECT ON DATABASE" in sql
    assert "ALTER ROLE skeleton_owner SET search_path TO skeleton, public, pg_temp;" in sql
    assert "ALTER ROLE skeleton_runtime SET search_path TO skeleton, public, pg_temp;" in sql
    assert "ALTER ROLE skeleton_agent SET search_path TO skeleton_deploy, pg_temp;" in sql
    assert "ALTER ROLE skeleton_runtime SET lock_timeout = '10s';" in sql
    assert "ALTER ROLE skeleton_runtime SET idle_in_transaction_session_timeout = '60s';" in sql
    assert "ALTER ROLE skeleton_agent SET lock_timeout = '10s';" in sql
    assert "ALTER ROLE skeleton_agent SET idle_in_transaction_session_timeout = '60s';" in sql
    assert "statement_timeout" not in sql
    assert not re.search(r"ALTER ROLE skeleton_owner SET (lock|idle)", sql)
