"""The code and the fingerprint of a node that joins an instance (#1530, ADR 0002).

The web that shows the code, the web that receives it and both agents read them here. The code never
leaves the web process that made it, nor the new server where it is typed: the instance's agents only see
the *proof* (a digest of the code) and store a digest of the proof. Standard library only.

- The **code** has five groups of four characters (Crockford's alphabet, no I, L, O or U). The first
  group names the inclusion (the selector); the other sixteen are 80 random bits. A wrong attempt
  counts only against the inclusion it names, so nobody cancels a code they do not know.
- The **fingerprint** is 60 bits of the new node's public key, bound to the selector, in three groups
  of four characters: short enough to compare by eye, and useless to compute before the code exists.
"""

from __future__ import annotations

import hashlib
import re
import secrets

VERSION = 1  # Of the conversation between the new node and the instance.
CODE_TTL_S = 15 * 60
MAX_ERRORS = 5
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SELECTOR_CHARS, SECRET_CHARS = 4, 16
SELECTOR = re.compile(rf"[{ALPHABET}]{{{SELECTOR_CHARS}}}")
PROOF = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(rf"[{ALPHABET}]{{{SELECTOR_CHARS + SECRET_CHARS}}}")
_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1"})
# What a new node says of its own progress (#1530): a closed vocabulary, shown on the Nós page.
STAGES = ("received", "database", "cache", "files", "configuration", "release")
ERRORS = (
    "node_join_package_invalid",
    "node_join_database_unreachable",
    "node_join_cache_unreachable",
    "node_join_files_unreachable",
    "node_join_files_local",
    "node_join_configuration_unreadable",
    "node_join_write_failed",
    "node_join_failed",
)


def _grouped(text: str) -> str:
    return "-".join(text[start : start + 4] for start in range(0, len(text), 4))


def new_code() -> str:
    return _grouped("".join(secrets.choice(ALPHABET) for _ in range(SELECTOR_CHARS + SECRET_CHARS)))


def normalize(value: object) -> str | None:
    """The code without separators, as typed by a person; None when it cannot be one."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    text = re.sub(r"[\s-]", "", value).upper().translate(_LOOKALIKES)
    return text if _CODE.fullmatch(text) else None


def _hash(context: str, value: bytes) -> bytes:
    return hashlib.sha256(context.encode("ascii") + b"\0" + value).digest()


def split(code: str) -> tuple[str, str]:
    """``(selector, proof)`` of a normalized code: all the agents ever receive."""
    text = normalize(code)
    if text is None:
        raise ValueError("invalid code")
    return text[:SELECTOR_CHARS], _hash("skeleton-node-join-proof-v1", text.encode("ascii")).hex()


def digest(proof: str) -> str:
    """What the primary stores: reading it does not let anyone present the proof."""
    return _hash("skeleton-node-join-digest-v1", proof.encode("ascii")).hex()


def fingerprint(selector: str, public_key: bytes) -> str:
    """The 60 bits both screens show, as ``XXXX-XXXX-XXXX``."""
    value = int.from_bytes(
        _hash("skeleton-node-join-fingerprint-v1", selector.encode("ascii") + b"\0" + public_key)[:8], "big"
    )
    value >>= 4
    return _grouped("".join(ALPHABET[(value >> shift) & 31] for shift in range(55, -1, -5)))
