"""What this instance still needs before another node may join (#1529, ADR 0002).

``GET /nodes/preparation`` lists each item with a closed code, or none when it is right: how the instance
is configured, PostgreSQL and Redis at an address another server reaches with TLS, attachments every
node sees, agents that know the configuration by revision, and the password of ``skeleton_agent``.

The password is typed once on the Nós page. The agent tests it, builds the URL from its own owner URL and
keeps it in ``node-credential`` of ``storage_root`` (0600): it never comes back in an answer, a log or an
error. A follower's web may receive it too: the follower seals it to the primary's transport key first.
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from . import instance_config, probes
from .storage import AgentError, atomic_bytes, private_file
from .types import JSON

CREDENTIAL = "node-credential"
CREDENTIAL_CONTEXT = "node-credential"
MARKER = ".skeleton-instance"  # In the root of the attachments: the same file seen by two nodes proves the volume.
NODE_ROLE = "skeleton_agent"
MAX_PASSWORD_CHARS = 512
# Options of libpq that name something only this node has, or that belong to the owner alone.
_LOCAL_OPTIONS = frozenset({"sslcert", "sslkey", "sslpassword", "passfile", "service", "servicefile", "options"})


# --------------------------------------------------------------------------- the credential of the nodes


def stored_credential(service: Any) -> str | None:
    path = Path(service.store.root) / CREDENTIAL
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return private_file(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError, AgentError):
        return None


def credential_url(owner_url: str, password: str, ca_path: Path) -> str:
    """The owner's address with the nodes' role; its CA at the path every node has."""
    parts = urlsplit(owner_url)
    address = parts.netloc.rsplit("@", 1)[-1]
    options = []
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        if name in _LOCAL_OPTIONS:
            continue
        if name == "sslrootcert" and value != "system":
            value = ca_path.as_posix()
        options.append((name, value))
    return urlunsplit(
        ("postgresql", f"{NODE_ROLE}:{quote(password, safe='')}@{address}", parts.path, urlencode(options), "")
    )


def check_credential(url: str) -> None:
    """The role of the nodes: it opens the schema of the agents and is neither the owner nor a superuser."""
    import psycopg

    try:
        with psycopg.connect(url, connect_timeout=int(probes.TIMEOUT_S), autocommit=True) as connection:
            row = connection.execute(
                "SELECT current_user::text, r.rolsuper OR r.rolcreaterole OR r.rolbypassrls,"
                " has_schema_privilege('skeleton_deploy', 'USAGE'), has_schema_privilege('skeleton_deploy', 'CREATE')"
                " FROM pg_roles r WHERE r.rolname = current_user"
            ).fetchone()
    except (psycopg.Error, ValueError, OSError):
        raise AgentError("agent_role_refused", 409) from None  # Never the server's message: it names the address.
    if row is None or row[0] != NODE_ROLE or row[1] or not row[2] or row[3]:
        raise AgentError("agent_role_privileges", 409)


def _received_password(service: Any, value: Any) -> str:
    """As typed on this node's page, or sealed by a follower to the primary's transport key."""
    if isinstance(value, dict) and set(value) == {"sealed"}:
        from .sealing import unseal
        from .source_tokens import transport_private

        try:
            value = unseal(
                transport_private(service.store.root, create=False), value["sealed"], CREDENTIAL_CONTEXT
            ).decode("utf-8")
        except (AgentError, UnicodeError):
            raise AgentError("token_transport_failed", 409) from None
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_PASSWORD_CHARS
        or any(character in value for character in "\n\r\x00")
    ):
        raise AgentError("agent_role_refused", 409)
    return value


def set_credential(service: Any, body: JSON) -> JSON:
    """``POST /nodes/credential``: test the password of ``skeleton_agent`` and keep it, write-only."""
    if set(body) != {"password", "actor_id"}:
        raise AgentError("unknown_fields")
    copy = instance_config._copy(service)
    coordinator = service.coordinator
    coordinator.assert_primary()
    url = credential_url(coordinator.settings.database_url, _received_password(service, body["password"]), copy.ca_path)
    problem = probes.database_problem(url, copy.ca_path)
    if problem is not None:
        raise AgentError(problem, 409)
    check_credential(url)
    if coordinator.query_one("SELECT 1 FROM skeleton_deploy.node_join WHERE state = 'approved' LIMIT 1"):
        raise AgentError("node_join_running", 409)  # Its package already has the old password.
    atomic_bytes(Path(service.store.root) / CREDENTIAL, url.encode("utf-8"), 0o600)
    from .joins import share_credential

    share_credential(service, url)
    instance_config._event("agent.node_credential_stored", service, actor_id=str(body["actor_id"])[:64])
    return {"state": "stored"}


# --------------------------------------------------------------------------- the attachments


def files_root(config: Any) -> Path:
    return Path(instance_config.runtime_values(config).get("SKELETON_FILES_ROOT") or "/files")


def write_marker(config: Any) -> str | None:
    """The marker of the shared volume, created once; None when this agent cannot write there."""
    path = files_root(config) / MARKER
    try:
        if not path.is_file():
            atomic_bytes(path, secrets.token_hex(16).encode("ascii"), 0o644)
        return path.read_text(encoding="ascii").strip() or None
    except (OSError, UnicodeError, AgentError):
        return None


def read_marker(root: Path) -> str | None:
    try:
        return (root / MARKER).read_text(encoding="ascii").strip() or None
    except (OSError, UnicodeError):
        return None


# --------------------------------------------------------------------------- the list


def applied_values(service: Any) -> dict[str, str]:
    """The configuration the nodes run with now, decrypted: only for this process, never for an answer."""
    copy, coordinator = instance_config._copy(service), service.coordinator
    state = instance_config.pointers(coordinator)
    if state is None:
        raise AgentError("instance_not_ready", 503)
    return copy.plain(instance_config._revision(coordinator, state["applied"])[0])


def _single_values(config: Any) -> dict[str, str]:
    """On one node (``standalone``): what the setup stored, as far as this agent reads it."""
    runtime = instance_config.runtime_values(config)
    database, key = runtime.get("SKELETON_INSTANCE_DB"), runtime.get("SKELETON_INSTANCE_KEY_FILE")
    values: dict[str, str] = {}
    if database and key and Path(database).is_file():
        copy = instance_config.LocalCopy(Path(database), Path(key))
        try:
            values = copy.plain(copy.store.settings())
        except AgentError:
            values = {}
    return values


def _agents_ready(service: Any) -> bool:
    return all(node["config_revision"] is not None for node in service.coordinator.nodes() if node["alive"])


def preparation(service: Any) -> JSON:
    """``GET /nodes/preparation``: ``{ready, checks: [{name, code}]}``; a null code is an item in order."""
    config = service.config
    copy = instance_config.local_copy(config)
    if copy is None:
        if (instance_config.runtime_values(config).get("SKELETON_INSTANCE_MODE") or "").strip().lower() == "cluster":
            raise AgentError("instance_not_replicated", 409)  # Its configuration is a file on every node.
        values, ca_path, mode = _single_values(config), Path("/instance") / probes.CA_NAME, "node_mode_single"
    else:
        values, ca_path, mode = applied_values(service), copy.ca_path, None
    files = probes.files_problem(values.get("files_backend"), values.get("files_shared"))
    if copy is not None and files is None and values.get("files_backend") != "s3" and write_marker(config) is None:
        files = "files_unwritable"
    checks: list[tuple[str, str | None]] = [
        ("mode", mode),
        ("database", probes.database_problem(values.get("database_url"), ca_path)),
        ("cache", probes.cache_problem(values.get("cache_url"), ca_path)),
        ("files", files),
    ]
    if copy is not None:
        state = instance_config.pointers(service.coordinator)
        checks += [
            ("agents", None if _agents_ready(service) else "node_agents_old"),
            ("key", "instance_key_rotating" if state is not None and state["rotation"] else None),
            ("credential", None if stored_credential(service) else "node_credential_missing"),
        ]
    return {
        "ready": all(code is None for _, code in checks),
        "checks": [{"name": name, "code": code} for name, code in checks],
    }
