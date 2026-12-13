"""Durable filesystem journal; deliberately independent of the application DB."""

try:
    import fcntl
except ImportError:  # Not POSIX: the modules that never lock still load (#678); locking refuses.
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any, TextIO
from uuid import UUID, uuid4

from .types import JSON, StrPath


class AgentError(ValueError):
    """A stable public code; details carry only identities, ranges and versions."""

    log: str | None = None  # The command log file of a failed subprocess (#244).

    def __init__(self, code: str, status: int = 400, details: Any = None) -> None:
        self.code = code
        self.status = status
        self.details = details
        super().__init__(code)


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def file_hash(path: StrPath) -> str:
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat()


def identifier(value: object) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise AgentError("invalid_uuid") from None


def artifact_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise AgentError("invalid_digest")
    return value


def atomic_json(path: StrPath, value: object, mode: int = 0o600) -> None:
    atomic_bytes(path, canonical(value) + b"\n", mode)


def atomic_bytes(path: StrPath, data: bytes, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.{uuid4()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        flag = getattr(os, "O_DIRECTORY", None)  # POSIX: make the rename durable; elsewhere nothing to sync.
        if flag is not None:
            directory = os.open(path.parent, flag)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def load_json(path: StrPath) -> Any:
    try:
        return json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        raise AgentError("invalid_state", 409) from None


def valid_copy(path: StrPath) -> Path:
    """Where the last version of ``path`` the agent wrote and validated is kept (#1235)."""
    path = Path(path)
    return path.with_name(f"{path.stem}.valid{path.suffix}")


def write_with_valid_copy(path: StrPath, value: object) -> None:
    """Write a validated document and its copy (#1235): the copy is what "restaurar" brings back.

    The copy is written after the file, so a crash between the two leaves the previous valid copy.
    """
    atomic_json(path, value, 0o600)
    atomic_json(valid_copy(path), value, 0o600)


def inventory_files(root: StrPath) -> JSON:
    """Include links as resources without following them; code links are refused elsewhere."""
    root = Path(root)
    result: JSON = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_symlink():
            result[relative] = {"sha256": hashlib.sha256(os.readlink(path).encode()).hexdigest(), "type": "symlink"}
        elif path.is_file():
            result[relative] = {"sha256": file_hash(path), "size": path.stat().st_size, "type": "file"}
        elif not path.is_dir():
            raise AgentError("unsupported_file_type", 409)
    return result


@contextmanager
def deployment_lock(root: StrPath, *, blocking: bool = False, timeout: float | None = None) -> Iterator[None]:
    """The journal's lock; ``timeout`` waits that many seconds for it before ``deployment_busy`` (#1002)."""
    if fcntl is None:
        raise AgentError("deployment_lock_unavailable", 409)
    path = Path(root) / "deployment.lock"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a+b") as stream:
        os.chmod(path, 0o600)
        deadline = time.monotonic() + timeout if timeout is not None else None
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
                break
            except BlockingIOError:
                if deadline is None or time.monotonic() >= deadline:
                    raise AgentError("deployment_busy", 409) from None
                time.sleep(0.5)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


# The life lock of this process, held until it exits (#1002): the daemon, or an offline command.
_HELD_AGENT_LOCK: list[Any] = []
AGENT_LOCK = "agent.lock"


def agent_lock_path(config: Any) -> Path:
    """The node's own life lock, beside its control socket (the ``control`` volume of the node).

    Never in ``storage_root``, which the candidates of a cluster share: the lock says that one agent
    process operates this node, not the cluster.
    """
    return Path(config["socket_path"]).with_name(AGENT_LOCK)


def acquire_agent_lock(path: StrPath) -> Any:
    """Open and lock ``path`` without waiting; the open file holds the lock. ``agent_running`` if taken."""
    if fcntl is None:
        raise AgentError("deployment_lock_unavailable", 409)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    stream = path.open("a+b")
    try:
        os.chmod(path, 0o600)
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        raise AgentError("agent_running", 409) from None
    except BaseException:
        stream.close()
        raise
    return stream


def hold_agent_lock(config: Any) -> None:
    """One agent process operates a node at a time (#1002); idempotent within this process.

    The daemon holds it while it runs, and every offline command that writes the journal (``recover``,
    ``prune``, ``agent-rollback``...) for its whole run: either refuses with ``agent_running`` while
    the other is up. The kernel releases it when the process ends, even killed.
    """
    if _HELD_AGENT_LOCK:
        return
    _HELD_AGENT_LOCK.append(acquire_agent_lock(agent_lock_path(config)))


def release_agent_lock() -> None:
    """Close the life lock (tests, and a process that hands the node over)."""
    while _HELD_AGENT_LOCK:
        _HELD_AGENT_LOCK.pop().close()


def private_file(path: StrPath) -> Path:
    path = Path(path)
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o027 or path.is_symlink():
        raise AgentError("insecure_private_file")
    return path


_ID_SEGMENT = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|[0-9a-fA-F]{32,}")


def log_request(method: str, path: str, duration_ms: float, stream: TextIO | None = None) -> None:
    """One JSON line per read of the control socket (#1164): the route and how long it took.

    Identifiers in the path become ``{id}``: never a query, body, token or the answer.
    """
    route = "/".join("{id}" if _ID_SEGMENT.fullmatch(part) else part for part in path.split("?", 1)[0].split("/"))
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": "INFO",
        "event": "agent.request",
        "method": method,
        "route": route[:200],
        "duration_ms": round(duration_ms, 1),
    }
    stream = stream or sys.stderr
    stream.write(json.dumps(record, sort_keys=True) + "\n")
    stream.flush()


def log_internal_error(error: BaseException, stream: TextIO | None = None) -> None:
    """Emit one JSON line locating the failure; never the message, request, token or subprocess output."""
    frames = traceback.extract_tb(error.__traceback__)[-25:]
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": "ERROR",
        "event": "agent.internal_error",
        "error_class": type(error).__name__,
        "error_stack": [f"{PurePath(frame.filename).name}:{frame.lineno}:{frame.name}" for frame in frames],
    }
    stream = stream or sys.stderr
    stream.write(json.dumps(record, sort_keys=True) + "\n")
    stream.flush()


QUARANTINE = "quarantine"
QUARANTINE_INDEX = "index.json"
QUARANTINE_LIMIT = 200  # Entries kept in the index; the files themselves stay until removed by hand.
QUARANTINE_NOTICE_DAYS = 7  # How long the inventory warns about a file set aside.
_QUARANTINE_LOCK = threading.Lock()


def log_quarantined(collection: str, reason: str, stream: TextIO | None = None) -> None:
    """One JSON line when a state file is set aside (#1235): which collection and why, never its content."""
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": "WARNING",
        "event": "agent.state_quarantined",
        "collection": collection,
        "reason": reason,
    }
    stream = stream or sys.stderr
    stream.write(json.dumps(record, sort_keys=True) + "\n")
    stream.flush()


class Store:
    def __init__(self, root: StrPath) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.stat().st_mode & 0o007:
            raise AgentError("insecure_storage_root")
        for name in ("uploads", "plans", "operations", "backups", "catalogues"):
            (self.root / name).mkdir(exist_ok=True, mode=0o700)

    def path(self, collection: str, key: str) -> Path:
        if collection == "uploads":
            return self.root / collection / f"{artifact_id(key)}.skapp"
        return self.root / collection / f"{identifier(key)}.json"

    def put(self, collection: str, key: str, value: object) -> None:
        atomic_json(self.path(collection, key), value)

    def get(self, collection: str, key: str) -> Any:
        path = self.path(collection, key)
        if not path.exists():
            raise AgentError("not_found", 404)
        return load_json(path)

    def listed(self, path: Path, required: tuple[str, ...] = ()) -> Any:
        """The record of ``path`` for a listing, or None once an unreadable file is set aside (#1235).

        Listings never fail on one bad file: a file that is not JSON, not an object or lacks a
        ``required`` text field goes to ``quarantine/`` and the listing goes on. A file that vanished
        meanwhile is skipped. Reading one record by its id (``get``) still fails closed.
        """
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            value = None
        else:
            try:
                value = json.loads(data)
            except ValueError:
                value = None
        if isinstance(value, dict) and all(isinstance(value.get(key), str) for key in required):
            return value
        self.quarantine(path, "unreadable" if value is None else "unexpected_content")
        return None

    def quarantine(self, path: Path, reason: str) -> None:
        """Move ``path`` to ``quarantine/`` under a unique name and record it; never deletes (#1235)."""
        directory = self.root / QUARANTINE
        directory.mkdir(exist_ok=True, mode=0o700)
        collection = path.parent.name if path.parent != self.root else "root"
        try:
            record = identifier(path.stem)
        except AgentError:
            record = None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        name = f"{collection}-{stamp}-{uuid4().hex[:12]}.json"
        with _QUARANTINE_LOCK:
            try:
                os.replace(path, directory / name)
            except FileNotFoundError:
                return
            entries = self.quarantined()
            entries.append({"file": name, "collection": collection, "record": record, "reason": reason, "at": now()})
            atomic_json(directory / QUARANTINE_INDEX, entries[-QUARANTINE_LIMIT:])
        log_quarantined(collection, reason)

    def quarantined(self) -> list[JSON]:
        """What was set aside (#1235): collection, record id, reason and date; never fails."""
        try:
            value = json.loads((self.root / QUARANTINE / QUARANTINE_INDEX).read_bytes())
        except (OSError, ValueError):
            return []
        return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []

    def recent_quarantine(self, days: float = QUARANTINE_NOTICE_DAYS) -> list[JSON]:
        """The entries set aside in the last ``days`` (#1235): the warning of the inventory."""
        limit = datetime.now(UTC).timestamp() - days * 86400
        result = []
        for entry in self.quarantined():
            try:
                at = datetime.fromisoformat(str(entry.get("at"))).timestamp()
            except ValueError:
                continue
            if at >= limit:
                result.append(entry)
        return result

    def plans(self) -> list[tuple[str, Any, float]]:
        """``(plan_id, record, mtime)`` of every stored preview plan; an unreadable one is quarantined."""
        result = []
        for path in sorted((self.root / "plans").glob("*.json")):
            try:
                mtime = path.stat().st_mtime
            except FileNotFoundError:
                continue
            record = self.listed(path)
            if record is not None:
                result.append((path.stem, record, mtime))
        return result

    def operations(self, limit: int | None = None) -> list[Any]:
        """Operations newest first; with limit, only the most recently written files are parsed (#281).

        An unreadable operation is quarantined and left out (#1235).
        """
        paths = list((self.root / "operations").glob("*.json"))
        if limit is not None:
            paths = sorted(paths, key=_mtime_ns, reverse=True)[:limit]
        rows = [self.listed(path, ("created_at", "state")) for path in paths]
        return sorted((row for row in rows if row is not None), key=lambda row: row["created_at"], reverse=True)

    def operation_states(self) -> dict[str, str]:
        """``{operation_id: state}`` of every operation, from an index kept beside the journal.

        The index is derived: each entry records the file's mtime_ns, and any file whose mtime
        changed (or that the index lacks) is read again, so a lost concurrent update never hides a
        pending operation. Security decisions other than ensure_available keep reading the files.
        """
        index_path = self.root / "operations-index.json"
        try:
            index = load_json(index_path)
        except (OSError, ValueError, AgentError):
            index = {}
        result, fresh, changed = {}, {}, False
        for path in (self.root / "operations").glob("*.json"):
            stamp = _mtime_ns(path)
            entry = index.get(path.stem) if isinstance(index, dict) else None
            if not isinstance(entry, list) or len(entry) != 2 or entry[1] != stamp:
                row = self.listed(path, ("created_at", "state"))
                if row is None:  # Set aside (#1235): the marker, if any, keeps the maintenance on.
                    continue
                entry, changed = [row["state"], stamp], True
            fresh[path.stem] = entry
            result[path.stem] = entry[0]
        if changed or set(fresh) != set(index if isinstance(index, dict) else {}):
            atomic_json(index_path, fresh)
        return result


def _mtime_ns(path: Path) -> int:
    """A file's mtime, or 0 when it vanished between the listing and the stat."""
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0
