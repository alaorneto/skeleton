"""What another server must reach (#1528-#1530): the database, Redis and the attachments.

``*_problem`` reads an address and says what keeps other nodes from using it; ``check_*`` connects
from this node. Every answer is a closed code: never an address, a password or the server's message.
The agent has no Redis or S3 client, so those two are a few bytes of the protocol over a socket.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .storage import AgentError

TIMEOUT_S = 10.0
DATABASE_TLS = frozenset({"require", "verify-ca", "verify-full"})
CA_NAME = "ca.crt"  # Beside the instance store, at the same path on every node.


def reachable_host(host: str | None) -> bool:
    """Whether another server could resolve ``host``: not loopback, not a name inside one Docker network."""
    if not host:
        return False
    name = host.strip("[]").rstrip(".").lower()
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return "." in name and name not in ("host.docker.internal", "gateway.docker.internal")
    return not (address.is_loopback or address.is_unspecified or address.is_link_local)


def _portable_ca(path: str | None, ca_path: Path) -> bool:
    return not path or path == "system" or path == ca_path.as_posix()


def database_problem(url: str | None, ca_path: Path) -> str | None:
    """Why other nodes cannot use this ``DATABASE_URL``, or None."""
    if not url:
        return "database_missing"
    try:
        parts = urlsplit(url)
        options = {name: values[-1] for name, values in parse_qs(parts.query).items()}
        hosts = [item.rsplit(":", 1)[0] for item in parts.netloc.rsplit("@", 1)[-1].split(",")]
    except ValueError:
        return "database_missing"
    if options.get("host") or not all(reachable_host(host) for host in hosts):
        return "database_local"
    if options.get("sslmode") not in DATABASE_TLS:
        return "database_without_tls"
    return None if _portable_ca(options.get("sslrootcert"), ca_path) else "database_ca_path"


def _cache_options(url: str) -> dict[str, str]:
    return {name.lower(): values[-1] for name, values in parse_qs(urlsplit(url).query).items()}


def cache_problem(url: str | None, ca_path: Path) -> str | None:
    """Why other nodes cannot use this ``CACHE_URL``, or None."""
    if not url:
        return "cache_missing"
    try:
        parts = urlsplit(url)
        host = parts.hostname
        options = _cache_options(url)
    except ValueError:
        return "cache_missing"
    if not parts.scheme.startswith("redis"):
        return "cache_not_redis"
    if not reachable_host(host):
        return "cache_local"
    if parts.scheme != "rediss":
        return "cache_without_tls"
    return None if _portable_ca(options.get("ssl_ca_certs"), ca_path) else "cache_ca_path"


def check_database(url: str, *, code: str = "instance_database_unreachable") -> None:
    import psycopg

    try:
        with psycopg.connect(url, connect_timeout=int(TIMEOUT_S), autocommit=True) as connection:
            connection.execute("SELECT 1").fetchone()
    except (psycopg.Error, ValueError, OSError):
        raise AgentError(code, 409) from None


def _command(*parts: str) -> bytes:
    encoded = [part.encode("utf-8") for part in parts]
    return b"*%d\r\n" % len(encoded) + b"".join(b"$%d\r\n%s\r\n" % (len(part), part) for part in encoded)


def check_cache(url: str, *, code: str = "instance_cache_unreachable") -> None:
    """``AUTH`` and ``PING`` over the connection the application would open; other cache kinds pass."""
    try:
        parts = urlsplit(url)
        if not parts.scheme.startswith("redis"):
            return
        options = _cache_options(url)
        with socket.create_connection((parts.hostname or "", parts.port or 6379), timeout=TIMEOUT_S) as raw:
            stream: socket.socket = raw
            if parts.scheme == "rediss":
                context = ssl.create_default_context(cafile=options.get("ssl_ca_certs") or None)
                stream = context.wrap_socket(raw, server_hostname=parts.hostname)
            with stream, stream.makefile("rb") as answers:
                if parts.password:
                    user = [unquote(parts.username)] if parts.username else []
                    stream.sendall(_command("AUTH", *user, unquote(parts.password)))
                    if not answers.readline(512).startswith(b"+OK"):
                        raise AgentError(code, 409)
                stream.sendall(_command("PING"))
                if not answers.readline(512).startswith(b"+PONG"):
                    raise AgentError(code, 409)
    except (OSError, ValueError):  # Also ssl.SSLError and a bad port.
        raise AgentError(code, 409) from None


def files_problem(backend: str | None, shared: str | None) -> str | None:
    """Attachments another node could not read: a local disk nobody declared shared."""
    if (backend or "local") == "s3":
        return None
    return None if (shared or "").strip().lower() in ("true", "on", "ok", "y", "yes", "1") else "files_local"


def check_s3(endpoint: str | None, region: str | None, *, code: str = "node_join_files_unreachable") -> None:
    """The endpoint of the attachments answers HTTPS from here; the credentials are the other nodes'."""
    address = endpoint or f"https://s3.{region or 'us-east-1'}.amazonaws.com"
    try:
        parts = urlsplit(address)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        with socket.create_connection((parts.hostname or "", port), timeout=TIMEOUT_S) as raw:
            if parts.scheme == "https":
                with ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname):
                    pass
    except (OSError, ValueError):
        raise AgentError(code, 409) from None
