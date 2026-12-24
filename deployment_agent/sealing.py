"""Values sealed to one node's X25519 key (#1530, #1531): the package of a node that joins, a rotated key.

The bus and the web only carry them. Each node keeps its private key in ``node.key`` of its private
directory (never in ``storage_root``, which the candidates share). A sealed value is an ephemeral
public key, a nonce and ChaCha20-Poly1305 ciphertext, in base64; the key comes from HKDF-SHA256 and
the associated data binds the value to its purpose, so one sealed value never passes for another.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

from .storage import AgentError, atomic_bytes, private_file

NODE_KEY = "node.key"
INFO = b"skeleton-node-seal-v1"
MAX_SEALED_CHARS = 1024 * 1024


def _raw_public(private: Any) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return bytes(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def node_private(directory: Path, *, renew: bool = False) -> Any:
    """This node's private key, created on first use; ``renew`` replaces it (a node that joins again)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    path = Path(directory) / NODE_KEY
    if renew or not path.exists():
        raw = X25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )
        atomic_bytes(path, raw, 0o600)
    try:
        return X25519PrivateKey.from_private_bytes(private_file(path).read_bytes())
    except (OSError, ValueError, AgentError):
        raise AgentError("node_key_unreadable", 503) from None


def node_public(directory: Path) -> str:
    return node_public_of(node_private(directory))


def node_public_of(private: Any) -> str:
    return base64.b64encode(_raw_public(private)).decode("ascii")


def public_bytes(value: Any) -> bytes:
    """The 32 bytes of a public key in base64; anything else is ``invalid_node_key``."""
    try:
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        raise AgentError("invalid_node_key") from None
    if len(raw) != 32:
        raise AgentError("invalid_node_key")
    return raw


def _cipher(shared: bytes, salt: bytes) -> Any:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return ChaCha20Poly1305(HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=INFO).derive(shared))


def seal(recipient: bytes, payload: bytes, context: str) -> str:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

    ephemeral = X25519PrivateKey.generate()
    public = _raw_public(ephemeral)
    try:
        shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient))
    except ValueError:  # A low-order point: never a key a node made.
        raise AgentError("invalid_node_key") from None
    nonce = os.urandom(12)
    sealed = _cipher(shared, public + recipient).encrypt(nonce, payload, context.encode("utf-8"))
    return base64.b64encode(public + nonce + sealed).decode("ascii")


def unseal(private: Any, value: Any, context: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

    try:
        if not isinstance(value, str) or len(value) > MAX_SEALED_CHARS:
            raise ValueError
        data = base64.b64decode(value, validate=True)
        if len(data) < 32 + 12 + 16:
            raise ValueError
        shared = private.exchange(X25519PublicKey.from_public_bytes(data[:32]))
        return bytes(
            _cipher(shared, data[:32] + _raw_public(private)).decrypt(data[32:44], data[44:], context.encode("utf-8"))
        )
    except (ValueError, TypeError, InvalidTag):
        raise AgentError("sealed_value_unreadable", 409) from None
