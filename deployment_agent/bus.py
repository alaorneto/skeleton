"""The bus between the agents of a cluster, in the instance's PostgreSQL (#933).

Every node already reports to schema ``skeleton_deploy`` (``coordination.py``). The bus adds what the
channel between agents (#680) carried, so a node needs no certificate, secret or port of its own:

- **Requests.** A follower's control socket runs locally only ``GET /inventory`` and ``GET /cluster``;
  any other request of its web becomes a row of ``request`` that the primary executes with the same
  routes as its own socket, recording ``source: node:<id>`` from the row (never from the body). The
  follower waits up to ``FORWARD_TIMEOUT_S`` for the answer, at most ``MAX_CONCURRENT_FORWARDS`` at a
  time; without a primary the answer is ``no_primary`` and without an answer ``primary_unreachable``
  (a row still ``queued`` is then closed with 504, so the primary never runs it late).
- **Blobs.** Package bytes go in chunks of ``CHUNK_BYTES`` in ``blob`` under ``blob_meta``, written
  in one transaction (a half-written blob is never visible) and checked again by size and SHA-256
  when read (``package_verification_failed``).
- **Notices.** ``NOTIFY skeleton_deploy`` wakes the other agents at once. A notice never carries
  data: its payload is one of :data:`NOTICES` or ``response:<uuid>``, and whoever receives it reads
  the tables again. A lost notice delays nothing beyond the polling ceiling of each wait.

Every follower connects as the same role ``skeleton_agent``: the database does not stop one follower
from inserting a request with another node's id. In a cluster configured by files that is the same trust
as the shared secret of the former channel (any holder signed as any node), and the primary still checks
every request like one from its own socket. In ``replicated``, where a server can be forgotten, each
request and each answer carry a proof made with the node's own key (``bus_proof.py``, #1531). The web
and the runtime role never see the schema. Standard library and ``psycopg`` only: no Django here.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .storage import AgentError, log_internal_error
from .types import JSON

# The first agent that serves the bus (#933, #938). A follower already on it, whose primary is an
# older agent still on the channel, answers primary_upgrading at once instead of waiting 30 s.
BUS_SINCE = "0.12.0"

if TYPE_CHECKING:
    from .coordination import Coordinator

CHANNEL = "skeleton_deploy"
NOTICES = frozenset({"request", "rollout", "agent_target"})
RESPONSE = re.compile(r"response:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The rescue console (#1228) is answered by the node that received it: the candidates share the
# codes and the journal in ``storage_root``, and its actions go to the primary as the routes they reuse.
# Every node may read the revisions of the configuration (#1528): the page works without a primary.
LOCAL_GETS = frozenset({"/inventory", "/cluster", "/rescue/codes", "/diagnostics", "/instance/config"})
# The agent code of this node, never the primary's (#1005, #1231).
LOCAL_POSTS = frozenset(
    {
        "/agent/rollback",
        "/agent/restart",
        "/repairs/restart-services",  # This node's services (#1234).
        "/rescue/exchange",
        "/rescue/ticket",
        "/rescue/codes/add",
        "/rescue/codes/revoke",
        "/rescue/sessions/revoke",
        "/node-entry/exchange",  # The page a joined server still shows while it installs the release (#1530).
    }
)
# Requests whose body or answer is a proof or a sealed value (#1529, #1530): erased once answered.
SCRUBBED = ("/nodes/credential", "/nodes/join/exchange")
SCRUB_S = 60
FORWARD_TIMEOUT_S = 30.0
POLL_S = 0.25  # The ceiling of a follower's wait for its answer when a notice is lost.
MAX_CONCURRENT_FORWARDS = 4
CHUNK_BYTES = 1024 * 1024
RETENTION_S = 3600
DIGEST = re.compile(r"[0-9a-f]{64}")
PURPOSES = ("upload", "artifact", "release")
MAX_RELEASE_BYTES = 2 * 1024 * 1024 * 1024  # A frozen release archive for a joining node (#935).


def valid_notice(payload: str) -> bool:
    return payload in NOTICES or bool(RESPONSE.fullmatch(payload))


class Bus:
    """One node's side of the bus; the coordinator owns the connection and the node's identity."""

    def __init__(
        self,
        coordinator: Coordinator,
        *,
        max_upload_bytes: int = 128 * 1024 * 1024,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.coordinator = coordinator
        self.max_upload_bytes = max_upload_bytes
        self._clock = clock
        self._sleep = sleep
        self._forwards = threading.BoundedSemaphore(MAX_CONCURRENT_FORWARDS)
        self._listen_lock = threading.Lock()
        self._listener: Any = None
        self._ran: dict[str, int] = {}  # The proven requests this primary ran, for as long as one is accepted.

    @property
    def signed(self) -> bool:
        """Whether requests and answers carry a proof: only the ``replicated`` mode has a key per node."""
        return getattr(self.coordinator, "copy", None) is not None

    @property
    def node_id(self) -> str:
        return self.coordinator.settings.node_id

    # ------------------------------------------------------------------ notices

    def notify(self, payload: str) -> None:
        """Wake the other agents; best effort, never data (a lost notice only waits for the next poll)."""
        self.coordinator.notice(payload)

    def wait(self, timeout: float) -> list[str]:
        """Sleep up to ``timeout``, waking at the first notice; the notices received (maybe none)."""
        with self._listen_lock:
            try:
                if self._listener is None or self._listener.closed:
                    # LISTEN needs a session of its own: a direct connection, never a transaction pooler.
                    self._listener = self.coordinator._connect(self.coordinator.settings.database_url)
                    self._listener.execute(f"LISTEN {CHANNEL}")
                received = [
                    notice.payload
                    for notice in self._listener.notifies(timeout=timeout, stop_after=1)
                    if valid_notice(notice.payload)
                ]
                return received
            except Exception as error:  # noqa: BLE001 - without the listener, the loop just polls
                log_internal_error(error)
                listener, self._listener = self._listener, None
                if listener is not None:
                    listener.close()
        self._sleep(timeout)
        return []

    def close(self) -> None:
        with self._listen_lock:
            listener, self._listener = self._listener, None
            if listener is not None:
                listener.close()

    # ------------------------------------------------------------------ requests (follower side)

    def should_forward(self, method: str, path: str) -> bool:
        if self.coordinator.is_primary:
            return False
        return not ((method == "GET" and path in LOCAL_GETS) or (method == "POST" and path in LOCAL_POSTS))

    def forward(self, method: str, path: str, body: Any) -> Any:
        """A request the web made to this follower's socket, run by the primary over the bus."""
        if not self._forwards.acquire(blocking=False):
            raise AgentError("too_many_forwarded_requests", 503)
        try:
            primary = self.coordinator.primary()
            if primary is None:
                raise AgentError("no_primary", 503)
            if self._primary_is_older(primary):
                raise AgentError("primary_upgrading", 503)
            upload = None
            if method == "POST" and path == "/uploads":
                upload, body = self.put_blob(body, "upload"), None
            request_id = str(uuid.uuid4())
            row = (request_id, self.node_id, method, path, json.dumps(body) if body is not None else None, upload)
            key = self._insert_signed(row, body, int(primary["epoch"])) if self.signed else None
            if key is None:
                self.coordinator._execute(
                    "INSERT INTO skeleton_deploy.request (id, node_id, method, path, body, upload_digest)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    row,
                )
            self.notify("request")
            try:
                return self._answer(request_id, key)
            finally:
                if path in SCRUBBED:
                    self.coordinator._execute(
                        "UPDATE skeleton_deploy.request SET body = NULL, response = NULL"
                        " WHERE id = %s AND state = 'done'",
                        (request_id,),
                    )
        finally:
            self._forwards.release()

    def _insert_signed(self, row: tuple[Any, ...], body: Any, epoch: int) -> bytes:
        """The request with this node's proof; the key also checks the answer."""
        from . import bus_proof, sealing

        directory, primary = self.coordinator.private_root, self.coordinator.transport_key()
        if directory is None or not primary:
            raise AgentError("token_transport_unavailable", 503)
        key = bus_proof.node_side(sealing.node_private(directory), primary)
        stamp = int(self.coordinator.query_one("SELECT extract(epoch FROM now())::bigint")[0])
        request_id, node_id, method, path, _, upload = row
        proof = bus_proof.of_request(
            key, request_id=request_id, epoch=epoch, stamp=stamp, node_id=node_id, method=method, path=path, body=body,
            upload=upload,
        )  # fmt: skip
        self.coordinator._execute(
            "INSERT INTO skeleton_deploy.request (id, node_id, method, path, body, upload_digest, proof, stamp)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (*row, proof, stamp),
        )
        return key

    def _primary_is_older(self, primary: JSON) -> bool:
        """True when the primary runs an agent before the bus and older than this one (#938)."""
        from packaging.version import InvalidVersion, Version

        row = self.coordinator.query_one(
            "SELECT agent_version FROM skeleton_deploy.node WHERE node_id = %s", (primary["node_id"],)
        )
        try:
            theirs = Version(row[0]) if row is not None else None
            ours = Version(self.coordinator.agent_version)
        except (InvalidVersion, TypeError):
            return False  # Unknown: try the bus; the 30 s still answer primary_unreachable.
        return theirs is not None and theirs < Version(BUS_SINCE) and theirs < ours

    def _answer(self, request_id: str, key: bytes | None = None) -> Any:
        columns = "state, status, response" + (", answer_proof" if key is not None else "")
        deadline = self._clock() + FORWARD_TIMEOUT_S
        while True:
            row = self.coordinator.query_one(
                f"SELECT {columns} FROM skeleton_deploy.request WHERE id = %s",  # noqa: S608 - fixed columns
                (request_id,),
            )
            if row is not None and row[0] == "done":
                status, response = int(row[1]), row[2]
                if key is not None:
                    self._check_answer(key, request_id, status, response, row[3])
                if status >= 400:
                    error = response if isinstance(response, dict) else {}
                    code = error.get("error")
                    raise AgentError(
                        code if isinstance(code, str) else "primary_unreachable", status, error.get("details")
                    )
                return response
            if self._clock() >= deadline:
                # Still queued: close it so the primary never runs it after the web gave up.
                self.coordinator._execute(
                    "UPDATE skeleton_deploy.request SET state = 'done', status = 504, answered_at = now()"
                    " WHERE id = %s AND state = 'queued'",
                    (request_id,),
                )
                raise AgentError("primary_unreachable", 503)
            self._sleep(POLL_S)

    @staticmethod
    def _check_answer(key: bytes, request_id: str, status: int, response: Any, proof: Any) -> None:
        """Only the primary answers. Its refusal of a node it no longer knows has no key to prove it with."""
        from . import bus_proof

        if bus_proof.same(bus_proof.of_answer(key, request_id=request_id, status=status, response=response), proof):
            return
        if (status, response) != (403, {"error": "node_not_admitted"}):
            raise AgentError("primary_unreachable", 503)

    # ------------------------------------------------------------------ blobs

    def put_blob(self, data: Any, purpose: str) -> str:
        """Store ``data`` in chunks, in one transaction; its SHA-256 is the key."""
        if purpose not in PURPOSES:
            raise ValueError("Unknown blob purpose.")
        if not isinstance(data, bytes | bytearray) or not data:
            raise AgentError("invalid_upload_size")
        if len(data) > self.max_upload_bytes:
            raise AgentError("request_too_large", 413)
        digest = hashlib.sha256(data).hexdigest()
        connection = self.coordinator._connect(self.coordinator.settings.database_url)
        try:
            with connection.transaction():
                exists = connection.execute(
                    "SELECT size FROM skeleton_deploy.blob_meta WHERE digest = %s AND complete", (digest,)
                ).fetchone()
                if exists is not None and int(exists[0]) == len(data):
                    return digest
                connection.execute("DELETE FROM skeleton_deploy.blob_meta WHERE digest = %s", (digest,))
                connection.execute(
                    "INSERT INTO skeleton_deploy.blob_meta (digest, size, purpose, node_id, complete)"
                    " VALUES (%s, %s, %s, %s, true)",
                    (digest, len(data), purpose, self.node_id),
                )
                for sequence, start in enumerate(range(0, len(data), CHUNK_BYTES)):
                    connection.execute(
                        "INSERT INTO skeleton_deploy.blob (digest, seq, data) VALUES (%s, %s, %s)",
                        (digest, sequence, bytes(data[start : start + CHUNK_BYTES])),
                    )
        finally:
            connection.close()
        return digest

    def read_blob(self, digest: str) -> bytes:
        """The bytes of a complete blob, checked by size and SHA-256 against its key."""
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise AgentError("invalid_artifact")
        connection = self.coordinator._connect(self.coordinator.settings.database_url)
        try:
            meta = connection.execute(
                "SELECT size FROM skeleton_deploy.blob_meta WHERE digest = %s AND complete", (digest,)
            ).fetchone()
            if meta is None:
                raise AgentError("artifact_unavailable", 409)
            chunks = connection.execute(
                "SELECT data FROM skeleton_deploy.blob WHERE digest = %s ORDER BY seq", (digest,)
            ).fetchall()
        finally:
            connection.close()
        data = b"".join(bytes(chunk[0]) for chunk in chunks)
        if len(data) != int(meta[0]) or hashlib.sha256(data).hexdigest() != digest:
            raise AgentError("package_verification_failed", 409)
        return data

    def put_blob_file(self, path: Any, purpose: str, *, maximum: int = MAX_RELEASE_BYTES) -> str:
        """Like ``put_blob`` for a file read in chunks (a release archive): never all in memory."""
        from pathlib import Path

        path = Path(path)
        size = path.stat().st_size
        if size > maximum:
            raise AgentError("request_too_large", 413)
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
        connection = self.coordinator._connect(self.coordinator.settings.database_url)
        try:
            with connection.transaction():
                connection.execute("DELETE FROM skeleton_deploy.blob_meta WHERE digest = %s", (digest,))
                connection.execute(
                    "INSERT INTO skeleton_deploy.blob_meta (digest, size, purpose, node_id, complete)"
                    " VALUES (%s, %s, %s, %s, true)",
                    (digest, size, purpose, self.node_id),
                )
                with path.open("rb") as stream:
                    for sequence, chunk in enumerate(iter(lambda: stream.read(CHUNK_BYTES), b"")):
                        connection.execute(
                            "INSERT INTO skeleton_deploy.blob (digest, seq, data) VALUES (%s, %s, %s)",
                            (digest, sequence, chunk),
                        )
        finally:
            connection.close()
        return digest

    def read_blob_to_file(self, digest: str, destination: Any) -> None:
        """Write a complete blob to ``destination`` chunk by chunk, checked by size and SHA-256."""
        from pathlib import Path

        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise AgentError("invalid_artifact")
        destination = Path(destination)
        hasher, written = hashlib.sha256(), 0
        connection = self.coordinator._connect(self.coordinator.settings.database_url)
        try:
            meta = connection.execute(
                "SELECT size FROM skeleton_deploy.blob_meta WHERE digest = %s AND complete", (digest,)
            ).fetchone()
            if meta is None:
                raise AgentError("artifact_unavailable", 409)
            with destination.open("wb") as stream:
                sequence = 0
                while True:
                    row = connection.execute(
                        "SELECT data FROM skeleton_deploy.blob WHERE digest = %s AND seq = %s", (digest, sequence)
                    ).fetchone()
                    if row is None:
                        break
                    chunk = bytes(row[0])
                    hasher.update(chunk)
                    written += len(chunk)
                    stream.write(chunk)
                    sequence += 1
        finally:
            connection.close()
        if written != int(meta[0]) or hasher.hexdigest() != digest:
            destination.unlink(missing_ok=True)
            raise AgentError("package_verification_failed", 409)

    def delete_blob(self, digest: str) -> None:
        self.coordinator._execute("DELETE FROM skeleton_deploy.blob_meta WHERE digest = %s", (digest,))

    # ------------------------------------------------------------------ requests (primary side)

    def serve_one(self, service: Any, tickets: Any) -> bool:
        """Run the oldest queued request of a follower; ``False`` when there was none."""
        if not self.coordinator.is_primary:
            return False
        row = self.coordinator.query_one(
            "UPDATE skeleton_deploy.request SET state = 'running' WHERE id = ("
            " SELECT id FROM skeleton_deploy.request WHERE state = 'queued' ORDER BY created_at"
            " FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id, node_id, method, path, body, upload_digest, proof, stamp,"
            " extract(epoch FROM now())::bigint"
        )
        if row is None:
            return False
        request_id, node_id, method, path, body, upload = row[:6]
        public, key = self._admitted(node_id) if self.signed else None, None
        if self.signed:
            key = self._proven(row, public)
        if self.signed and not public:  # Forgotten, and its agent still asks (#1531).
            status, response = 403, {"error": "node_not_admitted"}
        elif self.signed and key is None:  # Not the node it says, a copy, or signed for another primary.
            status, response = 503, {"error": "primary_unreachable"}
        else:
            status, response = self._run(service, tickets, node_id, method, path, body, upload)
        proof = ""
        if key is not None:
            from . import bus_proof

            proof = bus_proof.of_answer(key, request_id=str(request_id), status=status, response=response)
        self.coordinator._execute(
            "UPDATE skeleton_deploy.request SET state = 'done', status = %s, response = %s, answer_proof = %s,"
            " answered_at = now() WHERE id = %s",
            (status, json.dumps(response), proof, str(request_id)),
        )
        self.notify(f"response:{request_id}")
        return True

    def _admitted(self, node_id: str) -> str | None:
        from .joins import admitted_key

        return admitted_key(self.coordinator, node_id)

    def _proven(self, row: Any, public: str | None) -> bytes | None:
        """The key shared with the admitted node that made this request, or None when nobody proved it."""
        from . import bus_proof
        from .source_tokens import transport_private

        request_id, node_id, method, path, body, upload, proof, stamp, now = row
        request_id, stamp, now = str(request_id), int(stamp), int(now)
        self._ran = {ran: at for ran, at in self._ran.items() if at >= now - bus_proof.WINDOW_S}
        if not public or not now - bus_proof.WINDOW_S <= stamp <= now or request_id in self._ran:
            return None
        try:
            key = bus_proof.primary_side(transport_private(self.coordinator.storage_root, create=False), public)
        except (AgentError, ValueError) as error:
            log_internal_error(error)
            return None
        expected = bus_proof.of_request(
            key, request_id=request_id, epoch=int(self.coordinator.epoch or 0), stamp=stamp, node_id=node_id,
            method=method, path=path, body=body, upload=upload,
        )  # fmt: skip
        if not bus_proof.same(expected, proof):
            return None
        self._ran[request_id] = stamp
        return key

    def _run(self, service: Any, tickets: Any, node_id: str, method: str, path: str, body: Any, upload: Any) -> Any:
        from .routes import Routes

        try:
            if method == "POST" and path == "/uploads":
                data = self.read_blob(upload)
                try:
                    return 200, service.upload(data)
                finally:
                    self.delete_blob(upload)
            if method not in ("GET", "POST") or not isinstance(path, str) or not path.startswith("/"):
                raise AgentError("invalid_forward")
            result = Routes(service, tickets, source=f"node:{node_id}").call(method, path, body)
            if isinstance(result, dict) and result.get("id") and method == "POST" and path == "/submit":
                result.setdefault("source_node", node_id)
            return 200, result
        except AgentError as error:
            payload: JSON = {"error": error.code}
            if error.details:
                payload["details"] = error.details
            return error.status, payload
        except Exception as error:  # noqa: BLE001 - unexpected errors answer 500 with class and stack logged only
            log_internal_error(error)
            return 500, {"error": "agent_internal_error"}

    def cleanup(self) -> None:
        """Answered requests and orphan or partial blobs older than ``RETENTION_S`` (primary's tick)."""
        if not self.coordinator.is_primary:
            return
        self.coordinator._execute(
            "DELETE FROM skeleton_deploy.request WHERE state = 'done'"
            " AND coalesce(answered_at, created_at) < now() - make_interval(secs => %s)",
            (RETENTION_S,),
        )
        self.coordinator._execute(  # A follower that stopped before it read the answer.
            "UPDATE skeleton_deploy.request SET body = NULL, response = NULL WHERE path = ANY(%s) AND state = 'done'"
            " AND (body IS NOT NULL OR response IS NOT NULL) AND answered_at < now() - make_interval(secs => %s)",
            (list(SCRUBBED), SCRUB_S),
        )
        self.coordinator._execute(
            "DELETE FROM skeleton_deploy.blob_meta AS meta WHERE meta.created_at < now() - make_interval(secs => %s)"
            " AND (NOT meta.complete OR (meta.purpose = 'upload' AND NOT EXISTS ("
            " SELECT 1 FROM skeleton_deploy.request AS r WHERE r.upload_digest = meta.digest AND r.state <> 'done')))",
            (RETENTION_S,),
        )
        # A release archive served to a joining node, and an owned-files list no release names any more.
        self.coordinator._execute(
            "DELETE FROM skeleton_deploy.blob_meta AS meta WHERE meta.purpose = 'release'"
            " AND meta.created_at < now() - make_interval(secs => %s) AND NOT EXISTS ("
            " SELECT 1 FROM skeleton_deploy.release_inputs AS i WHERE i.inputs->>'owned_files_digest' = meta.digest)",
            (RETENTION_S,),
        )

    def prune_artifacts(self, referenced: set[str]) -> None:
        """Origins and sent packages that no plan, active state or agent target references (#935)."""
        if not self.coordinator.is_primary:
            return
        rows = self.coordinator.query_all("SELECT digest, origin FROM skeleton_deploy.artifact")
        for value, origin in rows:
            if value in referenced:
                continue
            self.coordinator.primary_execute("DELETE FROM skeleton_deploy.artifact WHERE digest = %s", (value,))
            package = (origin or {}).get("package") if isinstance(origin, dict) else None
            if (origin or {}).get("type") == "blob" and package and package not in referenced:
                still = self.coordinator.query_one(
                    "SELECT 1 FROM skeleton_deploy.artifact WHERE origin->>'package' = %s LIMIT 1", (package,)
                )
                if still is None:
                    self.delete_blob(package)


def run_requests(service: Any, tickets: Any, bus: Bus, stop: threading.Event) -> None:
    """The primary's thread of follower requests: one at a time, woken by notices, polled every second."""
    while not stop.is_set():
        try:
            if bus.serve_one(service, tickets):
                continue
        except Exception as error:  # noqa: BLE001 - one failed request never stops the thread
            log_internal_error(error)
        stop.wait(1.0)
