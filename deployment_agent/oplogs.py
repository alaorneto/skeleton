"""The tail of the command logs of a run, redacted, for the screen and the rescue console (#1232).

Every command of an operation, of the preparation of a plan and of the build of a new agent writes
its output to ``logs/<run>/NN-<code>.log`` in the agent's private storage (``backends.Backend``,
``selfupdate.build_version``). Until #1232 nothing of it left the agent (#244): the screen showed
only the error code, and the cause was read on the server. Now the last ``TAIL_BYTES`` of one step
leave through the control socket, always redacted here, before leaving the process:

* the values of every environment file of the agent and of the release, and of the token files
  (the control token, the smoke token, the GitHub and the per-source read tokens), read now and
  kept only in memory;
* the agent's own environment variables whose name says secret (``PASSWORD``, ``SECRET``,
  ``TOKEN``, ``KEY``) and any of them that carries a URL with credentials;
* the credential part of any URL (``scheme://user:password@``), ``Authorization`` headers,
  bearer tokens, GitHub tokens and any ``NAME=value`` or ``"name": value`` whose name says secret;
* the agent's own directories, which become ``<storage>``, ``<releases>``, ``<project>``, ``<agent>``.

The redaction fails closed: when a source of secrets cannot be read, the steps are listed (name and
size) but no text leaves. Only the closed name ``NN-<code>`` of a step is exposed, never a path.
"""

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .storage import AgentError, identifier
from .types import JSON

if TYPE_CHECKING:
    from .backends import Backend
    from .service import DeploymentService

TAIL_BYTES = 64 * 1024
REDACTED = "[REDACTED]"
LOG_NAME = re.compile(r"(\d{2})-([a-z][a-z0-9_]{0,63})\.log\Z")
STEP = re.compile(r"\d{2}\Z")
MAX_STEPS = 99

ENV_FILE_KEYS = (
    "runtime_env_file",
    "migration_env_file",
    "build_env_file",
    "backup_env_file",
    "rehearsal_env_file",
)
TOKEN_FILE_KEYS = ("token_file", "smoke_token_file")
ROOT_KEYS = (
    ("releases_root", "<releases>"),
    ("project_root", "<project>"),
    ("agent_root", "<agent>"),
    ("storage_root", "<storage>"),
)
# A value of an environment file at least this long is redacted whatever its name; a shorter one
# only under a secret name. Absolute paths are no secret and keep the log readable.
MIN_VALUE = 8
MIN_SECRET_VALUE = 3

SECRET_NAME = r"[A-Za-z0-9_.-]*(?:PASSWORD|PASSWD|SECRET|TOKEN|KEY)[A-Za-z0-9_.-]*"  # noqa: S105 - a pattern
_SECRET_NAME = re.compile(SECRET_NAME + r"\Z", re.IGNORECASE)
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@\"']+@")
_AUTHORIZATION = re.compile(r"(?im)^(.*?\b(?:proxy-)?authorization\b[\"']?\s*[:=]\s*).*$")
_BEARER = re.compile(r"\b(Bearer|Basic|bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}")
_GITHUB = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")
_ASSIGNMENT = re.compile(r"(?i)([\"']?\b" + SECRET_NAME + r"[\"']?\s*[=:]\s*)([\"']?)[^\s\"',;}]+")
_CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


class RedactionUnavailable(Exception):
    """A source of secrets could not be read: no text leaves the agent."""


def run_directory(service: "DeploymentService", run_id: Any) -> tuple[str, Path]:
    """``(id, logs/<id>)`` of a run with logs; ``not_found`` for any other value, before any file."""
    try:
        key = identifier(run_id)
    except AgentError:
        raise AgentError("not_found", 404) from None
    directory = service.store.root / "logs" / key
    if directory.is_symlink() or not directory.is_dir():
        raise AgentError("not_found", 404)
    return key, directory


def steps(directory: Path) -> list[tuple[int, str, Path]]:
    """``(number, code, path)`` of each step log, in order; anything else in the directory is ignored."""
    result = []
    for path in directory.iterdir():
        match = LOG_NAME.fullmatch(path.name)
        if match is None or path.is_symlink() or not path.is_file():
            continue
        result.append((int(match.group(1)), match.group(2), path))
    return sorted(result)[:MAX_STEPS]


def _read_environment(path: Any) -> dict[str, str]:
    from .config import read_environment

    return read_environment(path)


def _instance_secrets(runtime: Mapping[str, str]) -> set[str]:
    """The secrets an instance configured by the setup keeps in its own store, and in no file (#1545)."""
    database, key = runtime.get("SKELETON_INSTANCE_DB"), runtime.get("SKELETON_INSTANCE_KEY_FILE")
    if not database or not key:
        return set()
    from skeleton_protocol.instance import crypto
    from skeleton_protocol.instance.store import InstanceStore

    values: set[str] = set()
    try:
        tokens = [value for value, secret in InstanceStore(Path(database)).settings().values() if secret]
        if not tokens:
            return values
        master = crypto.load_key(Path(key))
        for token in tokens:
            value = crypto.decrypt(master, token)
            # A keyring is a list, and a message may name one key of it.
            values.update(part for part in (value, *value.split(",")) if len(part.strip()) >= MIN_SECRET_VALUE)
    except Exception as error:  # noqa: BLE001 - unreadable store or key: nothing is shown
        raise RedactionUnavailable from error
    return values


def secret_values(service: "DeploymentService | Backend") -> list[str]:
    """Every literal the redaction replaces, longest first; ``RedactionUnavailable`` if one cannot be read."""
    config = service.config
    values: set[str] = set()
    try:
        for key in ENV_FILE_KEYS:
            if not config.get(key):
                continue
            for name, value in _read_environment(config[key]).items():
                if _SECRET_NAME.fullmatch(name) and len(value) >= MIN_SECRET_VALUE:
                    values.add(value)
                elif len(value) >= MIN_VALUE and not value.startswith("/"):
                    values.add(value)
        if config.get("runtime_env_file"):
            values |= _instance_secrets(_read_environment(config["runtime_env_file"]))
        files = [config.get(key) for key in TOKEN_FILE_KEYS]
        files.append((config.get("github") or {}).get("token_file"))
        files += [
            source.get("token_file") for source in config.get("catalogue_sources") or () if isinstance(source, dict)
        ]
        tokens = service.store.root / "source-tokens"
        if tokens.is_dir():
            files += [path for path in tokens.iterdir() if path.is_file() and not path.is_symlink()]
        for path in files:
            if path:
                value = Path(path).read_text(encoding="utf-8").strip()
                if len(value) >= MIN_SECRET_VALUE:
                    values.add(value)
    except (AgentError, OSError, ValueError) as error:
        raise RedactionUnavailable from error
    for name, value in os.environ.items():
        if len(value) >= MIN_SECRET_VALUE and (_SECRET_NAME.fullmatch(name) or _URL_CREDENTIALS.search(value)):
            values.add(value)
    return sorted(values, key=len, reverse=True)


def redact(text: str, secrets: Sequence[str], roots: Sequence[tuple[str, str]] = ()) -> str:
    """``text`` with every secret replaced; ``roots`` are ``(path, placeholder)`` pairs."""
    text = _CONTROL.sub("", text)
    for value in secrets:
        text = text.replace(value, REDACTED)
    text = _URL_CREDENTIALS.sub(lambda match: match.group(1) + REDACTED + "@", text)
    text = _AUTHORIZATION.sub(lambda match: match.group(1) + REDACTED, text)
    text = _BEARER.sub(lambda match: match.group(1) + " " + REDACTED, text)
    text = _GITHUB.sub(REDACTED, text)
    text = _ASSIGNMENT.sub(lambda match: match.group(1) + match.group(2) + REDACTED, text)
    for path, placeholder in roots:
        text = text.replace(path, placeholder)
    return text


def _roots(service: "DeploymentService") -> list[tuple[str, str]]:
    roots = [(str(Path(service.config[key])), placeholder) for key, placeholder in ROOT_KEYS if service.config.get(key)]
    return sorted((pair for pair in roots if len(pair[0]) > 1), key=lambda pair: len(pair[0]), reverse=True)


def tail(path: Path) -> tuple[str, bool]:
    """The last ``TAIL_BYTES`` of ``path``, from the first whole line; ``(text, cut)``."""
    with path.open("rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        start = max(0, size - TAIL_BYTES)
        handle.seek(start)
        data = handle.read(TAIL_BYTES)
    if start:
        newline = data.find(b"\n")
        data = data[newline + 1 :] if newline >= 0 else b""
    return data.decode("utf-8", "replace"), bool(start)


def listing(service: "DeploymentService", run_id: Any, step: Any = None) -> JSON:
    """The steps of a run with logs and the redacted tail of one: ``step`` (``"NN"``) or the last.

    ``{"id", "steps": [{"name", "number", "code", "size"}], "redaction": "ok"|"unavailable",
    "step": {"name", "text", "truncated"} | None}``. Never a path.
    """
    if step is not None and (not isinstance(step, str) or not STEP.fullmatch(step)):
        raise AgentError("not_found", 404)
    key, directory = run_directory(service, run_id)
    found = steps(directory)
    rows = [
        {"name": f"{number:02d}-{code}", "number": number, "code": code, "size": path.stat().st_size}
        for number, code, path in found
    ]
    if step is None:
        chosen = found[-1] if found else None
    else:
        chosen = next((row for row in found if row[0] == int(step)), None)
        if chosen is None:
            raise AgentError("not_found", 404)
    try:
        secrets = secret_values(service)
    except RedactionUnavailable:
        return {"id": key, "steps": rows, "redaction": "unavailable", "step": None}
    shown = None
    if chosen is not None:
        number, code, path = chosen
        text, cut = tail(path)
        shown = {"name": f"{number:02d}-{code}", "text": redact(text, secrets, _roots(service)), "truncated": cut}
    return {"id": key, "steps": rows, "redaction": "ok", "step": shown}


def close_log(path: Path, descriptor: int, limit: int = 256 * 1024) -> None:
    """Close a step log and keep only its last ``limit`` bytes."""
    os.close(descriptor)
    size = path.stat().st_size
    if size > limit:
        with path.open("rb") as handle:
            handle.seek(size - limit)
            data = handle.read()
        with path.open("r+b") as handle:
            handle.write(data)
            handle.truncate()


def open_log(directory: Path, code: str) -> tuple[Path, int]:
    """A new private log file ``NN-<code>.log`` in ``directory`` (O_EXCL: never follows a planted link)."""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    number = sum(1 for _ in directory.glob("*.log")) + 1
    path = directory / f"{number:02d}-{code}.log"
    return path, os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
