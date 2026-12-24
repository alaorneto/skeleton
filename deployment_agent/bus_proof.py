"""Which node asked, and that the primary answered, on the bus of a ``replicated`` instance (#1531).

Every follower connects as the same database role, so a row of ``skeleton_deploy.request`` proves nothing
about who wrote it: a forgotten server that kept the password could name an admitted node and approve its
own return. In ``replicated`` each request and each answer carries a MAC under a key only two sides can
compute: the X25519 key of the node (``node.key``, its public half in ``node_admitted``, written by the
owner's role only) and the primary's transport key (``transport_key``, idem).

The MAC covers every column the primary acts on, the primary's epoch and the time of the request in the
database's clock. The primary refuses an old one and one it already ran, so a copied row does nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from .sealing import node_public_of, public_bytes

INFO = b"skeleton-bus-proof-v1"
WINDOW_S = 60  # A request the follower gave up on (30 s) is closed; anything older is a copy.


def shared_key(private: Any, peer: str, *, node: str, primary: str) -> bytes:
    """The key both sides reach: ``private`` is one's own, ``peer`` the public key of the other."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    shared = private.exchange(X25519PublicKey.from_public_bytes(public_bytes(peer)))
    salt = public_bytes(node) + public_bytes(primary)
    return bytes(HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=INFO).derive(shared))


def node_side(private: Any, primary: str) -> bytes:
    return shared_key(private, primary, node=node_public_of(private), primary=primary)


def primary_side(private: Any, node: str) -> bytes:
    return shared_key(private, node, node=node, primary=node_public_of(private))


def _mac(key: bytes, *values: Any) -> str:
    # Through JSON once: what PostgreSQL gives back from a jsonb column has the same canonical text.
    text = json.dumps(json.loads(json.dumps(values)), sort_keys=True, separators=(",", ":"))
    return hmac.new(key, text.encode("ascii"), hashlib.sha256).hexdigest()


def of_request(
    key: bytes, *, request_id: str, epoch: int, stamp: int, node_id: str, method: str, path: str, body: Any, upload: Any
) -> str:
    return _mac(key, "request", request_id, epoch, stamp, node_id, method, path, body, upload)


def of_answer(key: bytes, *, request_id: str, status: int, response: Any) -> str:
    return _mac(key, "answer", request_id, status, response)


def same(expected: str, received: Any) -> bool:
    return isinstance(received, str) and hmac.compare_digest(expected.encode(), received.encode())
