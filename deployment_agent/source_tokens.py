"""The read token of each private GitHub source registered on the platform page (#1043).

The administrator types the token once, in a write-only field; the web hands it to the agent and
keeps nothing. The agent keeps it in ``source-tokens/<source id>`` in its private storage (0600,
written atomically under the deployment lock) and uses it only for that source: the requests to the
API host of the agent file, never the redirect of a download. Without a token of its own, a
private source uses ``github.token_file`` of the agent file, as before. The value never comes back:
not in a response, an error, a log, the journal, the history of the sources or the audit, which
record only that it changed, when and by whom.

**Cluster.** The token never travels in clear text over the bus (``skeleton_deploy``):

- a follower's web may register a source: before forwarding ``POST /sources/set``, the follower
  seals the token to the primary's X25519 public key (``skeleton_deploy.transport_key``), with an
  ephemeral key, HKDF-SHA256 and ChaCha20-Poly1305 bound to the source id; only the primary, which
  keeps the private key in ``storage_root`` (shared by the candidates), opens it;
- the packages of a private source registered on the page reach the other nodes as a blob of the
  bus, fetched by the primary with the source's token: the followers verify the SHA-256 and the
  signature themselves and never need the token.
"""

import base64
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .storage import AgentError, atomic_bytes, log_internal_error, private_file
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

TOKEN_DIR = "source-tokens"  # noqa: S105 - a directory name, never a token
TRANSPORT_KEY = "transport.key"
MAX_TOKEN_CHARS = 512
SEAL_INFO = b"skeleton-deploy-sealed-token-v1"
SEAL_AAD = b"skeleton-source-token:"


def valid_token(value: Any) -> str:
    """A token as GitHub issues them: printable ASCII without spaces; anything else is refused."""
    token = value.strip() if isinstance(value, str) else ""
    if (
        not token
        or len(token) > MAX_TOKEN_CHARS
        or not token.isascii()
        or not token.isprintable()
        or any(character.isspace() for character in token)
    ):
        raise AgentError("invalid_github_token")
    return token


def token_path(root: Any, source_id: str) -> Path:
    """The file of a source's token; ``source_id`` was already checked against ``SOURCE_ID``."""
    return Path(root) / TOKEN_DIR / source_id


def has_token(root: Any, source_id: str) -> bool:
    path = token_path(root, source_id)
    return path.is_file() and not path.is_symlink()


def write_token(root: Any, source_id: str, token: str) -> None:
    directory = Path(root) / TOKEN_DIR
    directory.mkdir(mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    atomic_bytes(token_path(root, source_id), token.encode("ascii"), 0o600)


def remove_token(root: Any, source_id: str) -> None:
    token_path(root, source_id).unlink(missing_ok=True)


def token_file_for(service: "DeploymentService", source: JSON) -> str | None:
    """The token file of a source registered on the page, if it has one; None uses the agent file's."""
    from .sources import config_sources

    source_id = source.get("id")
    if not isinstance(source_id, str) or not source.get("private"):
        return None
    if any(isinstance(item, dict) and item.get("id") == source_id for item in config_sources(service)):
        return None  # A source of the agent file always uses github.token_file.
    if not has_token(service.store.root, source_id):
        return None
    try:
        return str(private_file(token_path(service.store.root, source_id)))
    except (OSError, AgentError):
        raise AgentError("github_token_missing", 409) from None


def registered_private(service: "DeploymentService", source: JSON) -> bool:
    """A private source registered on the page: its packages reach the other nodes by blob."""
    from .sources import config_sources

    return bool(source.get("private")) and not any(
        isinstance(item, dict) and item.get("id") == source.get("id") for item in config_sources(service)
    )


# ---------------------------------------------------------------------------- the bus


def transport_private(root: Any, *, create: bool) -> Any:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    path = Path(root) / TRANSPORT_KEY
    if not path.exists():
        if not create:
            raise AgentError("token_transport_unavailable", 503)
        key = X25519PrivateKey.generate()
        from cryptography.hazmat.primitives import serialization

        raw = key.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )
        atomic_bytes(path, raw, 0o600)
    try:
        return X25519PrivateKey.from_private_bytes(private_file(path).read_bytes())
    except (OSError, ValueError, AgentError):
        raise AgentError("token_transport_unavailable", 503) from None


def _public_raw(private: Any) -> bytes:
    """The raw 32 bytes of the public half of an X25519 private key."""
    from cryptography.hazmat.primitives import serialization

    return bytes(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def _cipher(shared: bytes, salt: bytes) -> Any:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=SEAL_INFO).derive(shared)
    return ChaCha20Poly1305(key)


def seal(recipient: bytes, token: str, source_id: str) -> str:
    """The token sealed to the primary's public key: ephemeral key, nonce and ciphertext, in base64."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = _public_raw(ephemeral)
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient))
    nonce = os.urandom(12)
    sealed = _cipher(shared, ephemeral_public + recipient).encrypt(
        nonce, token.encode("ascii"), SEAL_AAD + source_id.encode("ascii")
    )
    return base64.b64encode(ephemeral_public + nonce + sealed).decode("ascii")


def unseal(root: Any, value: Any, source_id: str) -> str:
    """Open a token a follower sealed to this node's key; anything wrong is ``token_transport_failed``."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

    key = transport_private(root, create=False)
    try:
        if not isinstance(value, str) or len(value) > 4096:
            raise ValueError
        data = base64.b64decode(value, validate=True)
        if len(data) < 32 + 12 + 16:
            raise ValueError
        ephemeral, nonce, sealed = data[:32], data[32:44], data[44:]
        shared = key.exchange(X25519PublicKey.from_public_bytes(ephemeral))
        token = _cipher(shared, ephemeral + _public_raw(key)).decrypt(
            nonce, sealed, SEAL_AAD + source_id.encode("ascii")
        )
        return token.decode("ascii")
    except (ValueError, TypeError, InvalidTag, UnicodeError):
        raise AgentError("token_transport_failed", 409) from None


def publish_transport_key(service: Any) -> None:
    """The primary, when it takes the lock, publishes the public half of its transport key; never raises."""
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or not coordinator.is_primary:
        return
    try:
        key = transport_private(service.store.root, create=True)
        coordinator.set_transport_key(base64.b64encode(_public_raw(key)).decode("ascii"))
    except Exception as error:  # noqa: BLE001 - the next acquisition tries again; a follower then refuses
        if not isinstance(error, AgentError):
            log_internal_error(error)


def seal_forwarded(service: Any, path: str, body: Any) -> Any:
    """A follower seals what the web wrote once before the request goes on the bus.

    The token of ``POST /sources/set`` (#1043) and the password of ``POST /nodes/credential`` (#1529).
    """
    if path == "/nodes/credential" and isinstance(body, dict) and isinstance(body.get("password"), str):
        from . import sealing
        from .prepare import CREDENTIAL_CONTEXT

        sealed = sealing.seal(_primary_key(service), body["password"].encode("utf-8"), CREDENTIAL_CONTEXT)
        return {**body, "password": {"sealed": sealed}}
    if path != "/sources/set" or not isinstance(body, dict) or body.get("token") is None:
        return body
    token, source_id = body["token"], body.get("id")
    if not isinstance(token, str) or not isinstance(source_id, str) or not source_id.isascii():
        raise AgentError("invalid_source")
    token = valid_token(token)
    return {**body, "token": {"sealed": seal(_primary_key(service), token, source_id)}}


def _primary_key(service: Any) -> bytes:
    """The public key the primary published; without it nothing secret is sent."""
    try:
        published = service.coordinator.transport_key()
    except Exception:  # noqa: BLE001 - never send the token without the primary's key
        published = None
    try:
        recipient = base64.b64decode(published or "", validate=True)
    except ValueError:
        recipient = b""
    if len(recipient) != 32:
        raise AgentError("token_transport_unavailable", 503)
    return recipient


def received_token(service: Any, body: JSON) -> str | None:
    """The token of a ``POST /sources/set``: as typed on this node's page, or sealed by a follower."""
    value = body.get("token")
    if value is None:
        return None
    if isinstance(value, dict):
        if set(value) != {"sealed"} or not isinstance(body.get("id"), str) or not body["id"].isascii():
            raise AgentError("token_transport_failed", 409)
        return valid_token(unseal(service.store.root, value["sealed"], body["id"]))
    return valid_token(value)
