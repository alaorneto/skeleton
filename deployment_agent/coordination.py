"""Coordination of the deployment agents of a cluster in PostgreSQL (#678).

Several application nodes run one agent each. Exactly one of them, the **primary**, migrates and
coordinates; the others, the **followers**, prepare and switch their own releases (#681). This
module defines who the primary is and how it changes hands:

- Only a **candidate** node (``cluster.role = "candidate"``, with the owner credential) can be the
  primary; a ``follower`` never receives the owner and never becomes primary.
- The primary is the candidate that holds the session advisory lock ``LOCK_KEY`` on a dedicated,
  direct connection (never through PgBouncer), plus the current **epoch** of the single row of
  ``skeleton_deploy."primary"``. PostgreSQL releases the lock only when that session ends, so
  there are never two primaries while the first one is alive and connected.
- Every write of the primary to the coordination state carries ``WHERE epoch = <its epoch>``, and
  ``assert_primary`` checks the lock connection and the epoch before each step that changes the
  database: a primary that froze, lost the lock and came back refuses instead of migrating.
- First start: a ``preferred`` candidate tries at once, the others after ``FIRST_WAIT_S``.
- Planned change: ``request_handover`` writes ``handover_to``; the primary releases the lock on its
  next tick and the other candidates give the target ``HANDOVER_WAIT_S`` before trying.
- Loss of the primary: its session ends (TCP keepalives notice in about 30 s), the lock is free and
  the next candidate to try (every ``RETRY_S``) takes it with the next epoch. The agent's journal
  then marks an operation in flight as ``interrupted`` and refuses new ones until the operator's
  ``recover`` (the same procedure as one node): the decision stays human.

The coordination tables live in schema ``skeleton_deploy`` (created by ``deploy/postgres/bootstrap.sql``
and owned by the owner); the candidates create the tables, the followers read and report through
the role ``skeleton_agent``; the web and the runtime role never see them. Only the standard library
and ``psycopg``: no Django here.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .storage import AgentError
from .types import JSON

SCHEMA = "skeleton_deploy"
# A fixed 64-bit key of the cluster's advisory lock: hashtext-independent, the same in every release.
LOCK_KEY = 0x736B5F6465706C79  # "sk_deply"
SCHEMA_VERSION = 9
# Held by ``manage.py migrate_atomic`` for its whole transaction (#1000): a new primary never decides
# about a lost primary's update while its migrations may still run (#1001). The same value is in
# ``skeleton/system/management/commands/migrate_atomic.py``.
MIGRATION_LOCK_KEY = 0x736B5F6D69677261  # "sk_migra"
NODE_ID = re.compile(r"[a-z0-9-]{1,40}")
ROLES = ("candidate", "follower")
# Keys of the channel between agents (#680), written by earlier versions of bootstrap.py (#938).
LEGACY_CLUSTER_KEYS = ("cluster_url", "listen", "tls_cert", "tls_key", "tls_ca", "secret_file")
RENEW_S = 10.0
RETRY_S = 15.0
FIRST_WAIT_S = 60.0
HANDOVER_WAIT_S = 30.0
ALIVE_S = 60.0
FORGET_AFTER_S = 300.0  # A node is forgotten from the screen only after five minutes without a heartbeat (#1239).
STORAGE_GRACE_S = 60.0
KEEPALIVES = {
    "keepalives": 1,
    "keepalives_idle": 10,
    "keepalives_interval": 5,
    "keepalives_count": 3,
    "tcp_user_timeout": 30000,
    "connect_timeout": 10,
}

DDL = (
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.schema_version (version integer NOT NULL)",
    'CREATE TABLE IF NOT EXISTS skeleton_deploy."primary" ('
    " id integer PRIMARY KEY CHECK (id = 1), node_id text NOT NULL, epoch bigint NOT NULL,"
    " acquired_at timestamptz NOT NULL, renewed_at timestamptz NOT NULL, cluster_url text NOT NULL DEFAULT '',"
    " handover_to text)",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.node ("
    " node_id text PRIMARY KEY, role text NOT NULL CHECK (role IN ('candidate', 'follower')),"
    " cluster_url text NOT NULL DEFAULT '', release text NOT NULL DEFAULT '', generation integer,"
    " phase text NOT NULL DEFAULT '', phase_epoch bigint, agent_version text NOT NULL DEFAULT '',"
    " registered_at timestamptz NOT NULL DEFAULT now(), heartbeat_at timestamptz NOT NULL DEFAULT now())",
    # Version 2 (#681): the release the cluster runs, the operation a node answers, the rollout phases.
    "ALTER TABLE skeleton_deploy.\"primary\" ADD COLUMN IF NOT EXISTS release text NOT NULL DEFAULT ''",
    'ALTER TABLE skeleton_deploy."primary" ADD COLUMN IF NOT EXISTS generation integer',
    "ALTER TABLE skeleton_deploy.\"primary\" ADD COLUMN IF NOT EXISTS release_digest text NOT NULL DEFAULT ''",
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS operation_id text NOT NULL DEFAULT ''",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.rollout ("
    " operation_id text PRIMARY KEY, epoch bigint NOT NULL, mode text NOT NULL CHECK (mode IN ('window', 'rolling')),"
    " phase text NOT NULL, release text NOT NULL, release_digest text NOT NULL, base_generation integer NOT NULL,"
    " target_generation integer NOT NULL, nodes jsonb NOT NULL, current_node text NOT NULL DEFAULT '',"
    " started_at timestamptz NOT NULL DEFAULT now(), phase_started_at timestamptz NOT NULL DEFAULT now())",
    # Version 3 (#689): the agent version every node follows, set by the primary.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.agent_target ("
    " id integer PRIMARY KEY CHECK (id = 1), version text NOT NULL, release text NOT NULL, epoch bigint NOT NULL,"
    " set_at timestamptz NOT NULL DEFAULT now())",
    # Version 4 (#933): the bus between the agents (requests, blobs, artifacts) and each node's services.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.request ("
    " id uuid PRIMARY KEY, node_id text NOT NULL, method text NOT NULL CHECK (method IN ('GET', 'POST')),"
    " path text NOT NULL, body jsonb, upload_digest text,"
    " state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'done')),"
    " status integer, response jsonb, created_at timestamptz NOT NULL DEFAULT now(), answered_at timestamptz)",
    "CREATE INDEX IF NOT EXISTS request_queued ON skeleton_deploy.request (created_at) WHERE state = 'queued'",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.blob_meta ("
    " digest text PRIMARY KEY, size bigint NOT NULL,"
    " purpose text NOT NULL CHECK (purpose IN ('upload', 'artifact', 'release')), node_id text NOT NULL,"
    " complete boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.blob ("
    " digest text REFERENCES skeleton_deploy.blob_meta ON DELETE CASCADE, seq integer NOT NULL,"
    " data bytea NOT NULL, PRIMARY KEY (digest, seq))",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.artifact ("
    " digest text PRIMARY KEY, kind text NOT NULL, origin jsonb NOT NULL, size bigint NOT NULL,"
    " epoch bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now())",
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS services jsonb NOT NULL DEFAULT '{}'",
    "ALTER TABLE skeleton_deploy.rollout ADD COLUMN IF NOT EXISTS inputs jsonb",
    # #937: why a node did not reach the agent target, and which target that was.
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS problem text NOT NULL DEFAULT ''",
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS problem_target text NOT NULL DEFAULT ''",
    # #935: what another node needs to build a release, and the platform page's sources (no tokens).
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.release_inputs ("
    " release text PRIMARY KEY, inputs jsonb NOT NULL, epoch bigint NOT NULL,"
    " created_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.source ("
    " id text PRIMARY KEY, github text NOT NULL DEFAULT '', url text NOT NULL DEFAULT '',"
    " publisher text NOT NULL, channels jsonb NOT NULL DEFAULT '[]', private boolean NOT NULL DEFAULT false,"
    " epoch bigint NOT NULL)",
    # Version 5 (#1001): django_migrations as the plan was approved, for a primary that takes over.
    "ALTER TABLE skeleton_deploy.rollout ADD COLUMN IF NOT EXISTS base_applied jsonb",
    # Version 6 (#1042): the app publishers registered on the page, public keys only.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.publisher ("
    " id text PRIMARY KEY, public_key_pem text NOT NULL, fingerprint text NOT NULL, epoch bigint NOT NULL)",
    # Version 7 (#1043): the primary's X25519 public key, to which a follower seals a source's token.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.transport_key ("
    " id integer PRIMARY KEY CHECK (id = 1), public_key text NOT NULL, epoch bigint NOT NULL)",
    # Version 8 (#1145): the deployment protocol each node's agent runs; a rollout needs it on every node.
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS agent_protocol text NOT NULL DEFAULT ''",
    # Version 9 (#1528-#1531): the instance configuration by revision, the nodes that may take part and
    # the inclusions in progress. Secrets are ciphertext of the master key, which never gets here.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.instance_revision ("
    " revision bigint PRIMARY KEY, settings jsonb NOT NULL, ca text NOT NULL DEFAULT '', key_id text NOT NULL,"
    " author text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now(), epoch bigint NOT NULL)",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.instance_config ("
    " id integer PRIMARY KEY CHECK (id = 1), last_number bigint NOT NULL, applied bigint NOT NULL,"
    " failed_revision bigint, failed_node text NOT NULL DEFAULT '', failed_code text NOT NULL DEFAULT '',"
    " failed_at timestamptz, rotation text NOT NULL DEFAULT ''"
    " CHECK (rotation IN ('', 'distribute', 'reencrypt', 'retire')),"
    " rotation_key text NOT NULL DEFAULT '', rotated_at timestamptz, epoch bigint NOT NULL)",
    "ALTER TABLE skeleton_deploy.rollout ADD COLUMN IF NOT EXISTS config_revision bigint",
    # The proofs of ``bus_proof.py``: who asked, when, and that the primary answered. Empty outside ``replicated``.
    "ALTER TABLE skeleton_deploy.request ADD COLUMN IF NOT EXISTS proof text NOT NULL DEFAULT ''",
    "ALTER TABLE skeleton_deploy.request ADD COLUMN IF NOT EXISTS stamp bigint NOT NULL DEFAULT 0",
    "ALTER TABLE skeleton_deploy.request ADD COLUMN IF NOT EXISTS answer_proof text NOT NULL DEFAULT ''",
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS config_revision bigint",
    "ALTER TABLE skeleton_deploy.node ADD COLUMN IF NOT EXISTS key_ids text NOT NULL DEFAULT ''",
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.node_admitted ("
    " node_id text PRIMARY KEY, public_key text NOT NULL, admitted_at timestamptz NOT NULL DEFAULT now(),"
    " admitted_by text NOT NULL DEFAULT '', removed_at timestamptz, sealed_key text NOT NULL DEFAULT '',"
    " sealed_credential text NOT NULL DEFAULT '')",
    # Never readable by a follower: a digest, a sealed package and who approved what.
    "CREATE TABLE IF NOT EXISTS skeleton_deploy.node_join ("
    " selector text PRIMARY KEY, node_id text NOT NULL, digest text NOT NULL,"
    " state text NOT NULL CHECK (state IN ('open', 'requested', 'approved', 'delivered', 'joined', 'failed',"
    " 'cancelled', 'expired')), errors integer NOT NULL DEFAULT 0, public_key text NOT NULL DEFAULT '',"
    " agent_version text NOT NULL DEFAULT '', sealed text NOT NULL DEFAULT '', stage text NOT NULL DEFAULT '',"
    " error text NOT NULL DEFAULT '', created_by text NOT NULL DEFAULT '', decided_by text NOT NULL DEFAULT '',"
    " created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, fetched_at timestamptz,"
    " changed_at timestamptz NOT NULL DEFAULT now(), epoch bigint NOT NULL)",
    "CREATE UNIQUE INDEX IF NOT EXISTS node_join_active ON skeleton_deploy.node_join (node_id)"
    " WHERE state IN ('open', 'requested', 'approved', 'delivered')",
    "REVOKE ALL ON ALL TABLES IN SCHEMA skeleton_deploy FROM PUBLIC",
    "GRANT SELECT ON skeleton_deploy.instance_revision, skeleton_deploy.instance_config,"
    " skeleton_deploy.node_admitted TO skeleton_agent",
    'GRANT SELECT ON skeleton_deploy."primary", skeleton_deploy.schema_version, skeleton_deploy.rollout,'
    " skeleton_deploy.agent_target, skeleton_deploy.artifact, skeleton_deploy.release_inputs,"
    " skeleton_deploy.source, skeleton_deploy.publisher, skeleton_deploy.transport_key TO skeleton_agent",
    "GRANT SELECT, INSERT, UPDATE ON skeleton_deploy.node TO skeleton_agent",
    # A follower inserts its requests and closes one it gave up on (state 'done', 504).
    "GRANT SELECT, INSERT, UPDATE ON skeleton_deploy.request TO skeleton_agent",
    "GRANT SELECT, INSERT, DELETE ON skeleton_deploy.blob, skeleton_deploy.blob_meta TO skeleton_agent",
)


@dataclass(frozen=True)
class ClusterSettings:
    node_id: str
    role: str
    preferred: bool
    database_url: str

    @property
    def candidate(self) -> bool:
        return self.role == "candidate"


def validate_cluster(values: JSON) -> None:
    """The ``cluster`` key of ``agent.json`` (#678); absent means a single node, as before."""
    cluster = values.get("cluster")
    if cluster is None:
        return
    if not isinstance(cluster, dict):
        raise AgentError("invalid_cluster_config")
    if not isinstance(cluster.get("node_id"), str) or not NODE_ID.fullmatch(cluster["node_id"]):
        raise AgentError("invalid_cluster_node_id")
    if cluster.get("role") not in ROLES:
        raise AgentError("invalid_cluster_role")
    if not isinstance(cluster.get("preferred", False), bool):
        raise AgentError("invalid_cluster_config")
    for key in LEGACY_CLUSTER_KEYS:
        if key in cluster:
            # The channel between agents is gone (#938): ignored with a warning, never refused.
            del cluster[key]
            print(
                json.dumps({"event": "legacy_config_key_ignored", "key": f"cluster.{key}"}), file=sys.stderr, flush=True
            )
    if cluster["role"] == "follower":
        path = cluster.get("coordination_env_file")
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise AgentError("missing_coordination_credentials")


def settings_for(config: Any) -> ClusterSettings | None:
    """The cluster settings of a loaded configuration, with the connection URL of its role."""
    from .config import read_environment

    cluster = config.get("cluster")
    if not cluster:
        return None
    if cluster["role"] == "candidate":
        url = read_environment(config["migration_env_file"]).get("MIGRATION_DATABASE_URL", "")
    else:
        url = read_environment(cluster["coordination_env_file"]).get("COORDINATION_DATABASE_URL", "")
    if not url:
        raise AgentError("missing_coordination_credentials")
    return ClusterSettings(
        node_id=cluster["node_id"],
        role=cluster["role"],
        preferred=bool(cluster.get("preferred", False)),
        database_url=url,
    )


PROBLEM = re.compile(r"[a-z0-9_]{1,64}")
PROTOCOL = re.compile(r"(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})")
UNDEFINED_COLUMN = "42703"
SERVICES = ("web", "worker", "scheduler")
SERVICE_STATES = frozenset({"running", "stopped", "waiting", "failed"})


def clean_services(raw: Any) -> JSON:
    """Only ``{service: {"state", "release"}}`` of the known services: never a pid or a path (#933)."""
    result: JSON = {}
    for name in SERVICES:
        item = raw.get(name) if isinstance(raw, dict) else None
        if isinstance(item, dict) and item.get("state") in SERVICE_STATES:
            release = item.get("release")
            result[name] = {
                "state": item["state"],
                "release": Path(release).name if isinstance(release, str) and release else "",
            }
    return result


def read_services(state_root: Any) -> JSON:
    """The launchers' ``state.json`` of this node (``deployment_agent.control``), cleaned."""
    from .control import read_json

    if not state_root:
        return {}
    return clean_services({name: read_json(Path(state_root) / name / "state.json") for name in SERVICES})


def _connect(url: str) -> Any:
    import psycopg
    from psycopg.conninfo import make_conninfo

    return psycopg.connect(make_conninfo(url, **KEEPALIVES), autocommit=True)


class Coordinator:
    """One node's view of the cluster: registration, heartbeat, the primary's lock and epoch."""

    def __init__(
        self,
        settings: ClusterSettings,
        *,
        storage_root: Path,
        agent_version: str = "",
        agent_protocol: str = "",
        connect: Callable[[str], Any] = _connect,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.storage_root = Path(storage_root)
        self.agent_version = agent_version
        self.agent_protocol = agent_protocol
        self._connect = connect
        self._clock = clock
        self._lock = threading.RLock()
        self._conn: Any = None
        self._lock_conn: Any = None
        self.epoch: int | None = None
        self.started = clock()
        self._last_try: float | None = None
        self._last_renew = 0.0
        self.problem: str | None = None
        # The code with which this node failed to follow an agent target, and that target (#937).
        self.agent_problem: tuple[str, str] | None = None
        # This node's copy of the configuration (``instance_config.LocalCopy``) in ``replicated`` mode (#1528).
        self.copy: Any = None
        # Where this node keeps its own key (``sealing.node_private``), set with ``copy`` (#1531).
        self.private_root: Path | None = None

    # ------------------------------------------------------------------ connections

    def _db(self) -> Any:
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect(self.settings.database_url)
            return self._conn

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        with self._lock:
            try:
                return self._db().execute(sql, params)
            except Exception:
                conn, self._conn = self._conn, None
                if conn is not None:
                    conn.close()
                raise

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        with self._lock:
            return self._execute(sql, params).fetchone()

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        with self._lock:
            return list(self._execute(sql, params).fetchall())

    def primary_execute(self, sql: str, params: tuple[Any, ...] = (), *, expect_row: bool = False) -> Any:
        """Execute a write on the primary's lock connection under ``_lock``; release on error or 0 rows."""
        with self._lock:
            if not self.is_primary or self._lock_conn is None:
                raise AgentError("not_primary", 409)
            try:
                cursor = self._lock_conn.execute(sql, params)
            except Exception:  # noqa: BLE001 - a lost session is a lost lock: become a follower
                self.release()
                raise AgentError("not_primary", 409) from None
            if expect_row and cursor.rowcount != 1:
                self.release()
                raise AgentError("not_primary", 409)
            return cursor

    def fenced_update(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        """Primary write that must affect exactly one row (fenced by epoch), else ``not_primary``."""
        self.primary_execute(sql, params, expect_row=True)

    @contextmanager
    def primary_transaction(self) -> Iterator[None]:
        """The primary's writes inside become one: all of them, or none when anything stops in between."""
        with self._lock:
            if not self.is_primary or self._lock_conn is None:
                raise AgentError("not_primary", 409)
            try:
                with self._lock_conn.transaction():
                    yield
            except AgentError:
                raise
            except Exception:  # noqa: BLE001 - the session was lost at the BEGIN or at the COMMIT
                self.release()
                raise AgentError("not_primary", 409) from None

    def notice(self, payload: str) -> None:
        """Wake the other agents (#933); never data, best effort: they also poll."""
        from .bus import CHANNEL, valid_notice

        if not valid_notice(payload):
            raise ValueError("A bus notice carries no data.")
        try:
            self._execute("SELECT pg_notify(%s, %s)", (CHANNEL, payload))
        except Exception:  # noqa: BLE001, S110 - a lost notice only waits for the next poll
            pass

    def close(self) -> None:
        with self._lock:
            self.release()
            conn, self._conn = self._conn, None
            if conn is not None:
                conn.close()

    # ------------------------------------------------------------------ schema and nodes

    def ensure_schema(self) -> None:
        """Create the coordination tables (candidates, with the owner); idempotent."""
        if not self.settings.candidate:
            return
        with self._lock:
            connection = self._db()
            with connection.transaction():
                for statement in DDL:
                    connection.execute(statement)
                row = connection.execute("SELECT max(version) FROM skeleton_deploy.schema_version").fetchone()
                if row[0] is None:
                    connection.execute(
                        "INSERT INTO skeleton_deploy.schema_version (version) VALUES (%s)", (SCHEMA_VERSION,)
                    )
                elif row[0] < SCHEMA_VERSION:
                    connection.execute("UPDATE skeleton_deploy.schema_version SET version = %s", (SCHEMA_VERSION,))

    def heartbeat(
        self,
        *,
        release: str = "",
        generation: int | None = None,
        phase: str | None = None,
        operation_id: str | None = None,
        services: JSON | None = None,
        problem: tuple[str, str] | None = None,
    ) -> None:
        """Register this node or refresh its row; ``phase`` (with its operation and epoch) only when given.

        ``services``: the state of web, worker and scheduler on this node (#933), only when given.
        """
        import json

        code, target = problem if problem is not None and PROBLEM.fullmatch(problem[0]) else ("", "")
        with self._lock:
            self._execute(
                # cluster_url stays in the table with its default, unused since the channel left (#938).
                "INSERT INTO skeleton_deploy.node (node_id, role, release, generation, phase, operation_id,"
                " phase_epoch, agent_version, services, problem, problem_target)"
                " VALUES (%s, %s, %s, %s, COALESCE(%s, ''), COALESCE(%s, ''), %s, %s, COALESCE(%s::jsonb, '{}'),"
                " %s, %s)"
                " ON CONFLICT (node_id) DO UPDATE SET role = excluded.role, cluster_url = '',"
                " release = excluded.release, generation = excluded.generation,"
                " phase = COALESCE(%s, skeleton_deploy.node.phase),"
                " operation_id = COALESCE(%s, skeleton_deploy.node.operation_id),"
                " phase_epoch = COALESCE(%s, skeleton_deploy.node.phase_epoch),"
                " services = COALESCE(%s::jsonb, skeleton_deploy.node.services),"
                " problem = excluded.problem, problem_target = excluded.problem_target,"
                " agent_version = excluded.agent_version, heartbeat_at = now()",
                (
                    self.settings.node_id,
                    self.settings.role,
                    release,
                    generation,
                    phase,
                    operation_id,
                    self._phase_epoch if phase is not None else None,
                    self.agent_version,
                    json.dumps(services) if services is not None else None,
                    code,
                    target,
                    phase,
                    operation_id,
                    self._phase_epoch if phase is not None else None,
                    json.dumps(services) if services is not None else None,
                ),
            )
            self._record_protocol()
            self._record_copy()

    def _record_copy(self) -> None:
        """The revision and the master keys of this node's copy (#1528); nothing outside ``replicated``."""
        copy = self.copy
        if copy is None:
            return
        try:
            self._execute(
                "UPDATE skeleton_deploy.node SET config_revision = %s, key_ids = %s WHERE node_id = %s",
                (copy.store.replica_revision(), ",".join(copy.key_ids()), self.settings.node_id),
            )
        except Exception as error:
            if getattr(error, "sqlstate", None) != UNDEFINED_COLUMN:
                raise

    def _record_protocol(self) -> None:
        """The deployment protocol of this agent on its row (#1145); skipped before schema version 8.

        A follower may run before any candidate added the column: the rollout then reads '' and
        refuses a release with a deployment document until every node reports its protocol.
        """
        if not self.agent_protocol:
            return
        try:
            self._execute(
                "UPDATE skeleton_deploy.node SET agent_protocol = %s WHERE node_id = %s AND agent_protocol <> %s",
                (self.agent_protocol, self.settings.node_id, self.agent_protocol),
            )
        except Exception as error:
            if getattr(error, "sqlstate", None) != UNDEFINED_COLUMN:
                raise

    _phase_epoch: int | None = None

    def acknowledge(self, operation_id: str, phase: str, epoch: int, **state: Any) -> None:
        """A follower's answer to the primary's phase (#681): ``prepared``, ``drained``, ``healthy``..."""
        with self._lock:
            self._phase_epoch = epoch
            self.heartbeat(phase=phase, operation_id=operation_id, **state)
        self.notice("rollout")

    def publish_release(self, release: str, generation: int, release_digest: str) -> None:
        """The release the cluster runs now (#681), fenced by the epoch: what a joining node installs."""
        with self._lock:
            if not self.is_primary:
                raise AgentError("not_primary", 409)
            self.fenced_update(
                'UPDATE skeleton_deploy."primary" SET release = %s, generation = %s, release_digest = %s'
                " WHERE id = 1 AND epoch = %s AND node_id = %s",
                (Path(release).name, generation, release_digest, self.epoch, self.settings.node_id),
            )

    def set_agent_target(self, version: str, release: str) -> None:
        """The agent version every node follows (#689), fenced by the epoch."""
        with self._lock:
            self.assert_primary()
            self.fenced_update(
                "INSERT INTO skeleton_deploy.agent_target (id, version, release, epoch) VALUES (1, %s, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET version = excluded.version, release = excluded.release,"
                " epoch = excluded.epoch, set_at = now()",
                (version, release, self.epoch),
            )
        self.notice("agent_target")

    def begin_rollout(
        self,
        *,
        operation_id: str,
        mode: str,
        release_name: str,
        release_digest: str,
        base_generation: int,
        target_generation: int,
        nodes_json: str,
        base_applied_json: str | None = None,
        phase: str = "prepare",
    ) -> None:
        """Announce a rollout row fenced by the primary's lock connection and epoch.

        The followers act on ``phase`` at once: announce only one whose answers the primary waits for,
        or a phase that acts on a node's turn.
        """
        with self._lock:
            self.assert_primary()
            self.fenced_update(
                "INSERT INTO skeleton_deploy.rollout (operation_id, epoch, mode, phase, release, release_digest,"
                " base_generation, target_generation, nodes, base_applied)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (operation_id) DO UPDATE SET epoch = excluded.epoch, nodes = excluded.nodes",
                (
                    operation_id,
                    self.epoch,
                    mode,
                    phase,
                    release_name,
                    release_digest,
                    base_generation,
                    target_generation,
                    nodes_json,
                    base_applied_json,
                ),
            )

    def set_rollout_phase(self, operation_id: str, phase: str, *, current_node: str | None = None) -> None:
        """Clear prior node answers and advance the rollout phase under the primary's lock."""
        with self._lock:
            self.assert_primary()
            if current_node is None:
                self.primary_execute(
                    "UPDATE skeleton_deploy.node SET phase = '' WHERE operation_id = %s", (operation_id,)
                )
                self.fenced_update(
                    "UPDATE skeleton_deploy.rollout SET phase = %s, epoch = %s, phase_started_at = now()"
                    " WHERE operation_id = %s",
                    (phase, self.epoch, operation_id),
                )
            else:
                self.primary_execute(
                    "UPDATE skeleton_deploy.node SET phase = '' WHERE operation_id = %s AND node_id = %s",
                    (operation_id, current_node),
                )
                self.fenced_update(
                    "UPDATE skeleton_deploy.rollout SET phase = %s, current_node = %s, epoch = %s,"
                    " phase_started_at = now() WHERE operation_id = %s",
                    (phase, current_node, self.epoch, operation_id),
                )
            self.notice("rollout")

    def last_rollout(self) -> JSON | None:
        """The newest rollout of the cluster, whatever primary announced it (#1001)."""
        row = self.query_one(
            "SELECT operation_id, epoch, mode, phase, release, base_applied FROM skeleton_deploy.rollout"
            " ORDER BY started_at DESC LIMIT 1"
        )
        if row is None:
            return None
        applied = row[5]
        if isinstance(applied, str):
            applied = json.loads(applied)
        keys = ("operation_id", "epoch", "mode", "phase", "release")
        return {**dict(zip(keys, row[:5], strict=True)), "base_applied": applied}

    def rollout_state(self, operation_id: str) -> JSON | None:
        """The phase and epoch of one operation's rollout, or None when it has none (#1001)."""
        row = self.query_one(
            "SELECT phase, epoch FROM skeleton_deploy.rollout WHERE operation_id = %s", (operation_id,)
        )
        return None if row is None else {"phase": row[0], "epoch": row[1]}

    def migration_running(self) -> bool:
        """A ``migrate_atomic`` transaction holds ``MIGRATION_LOCK_KEY`` somewhere (#1001)."""
        with self._lock:
            row = self.query_one("SELECT pg_try_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
            if row is not None and row[0]:
                self.query_one("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
                return False
            return True

    def rollout_answers(self, operation_id: str) -> dict[str, str]:
        with self._lock:
            rows = self.query_all(
                "SELECT node_id, phase FROM skeleton_deploy.node WHERE operation_id = %s AND phase_epoch = %s",
                (operation_id, self.epoch),
            )
            return {node_id: phase for node_id, phase in rows}

    # ------------------------------------------------------------------ packages and releases (#935)

    def record_artifact(self, value: str, kind: str, origin: JSON, size: int) -> None:
        """Where a package comes from (never a token, key or path), fenced by the primary's epoch."""
        import json

        with self._lock:
            self.assert_primary()
            self.primary_execute(
                "INSERT INTO skeleton_deploy.artifact (digest, kind, origin, size, epoch) VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (digest) DO UPDATE SET kind = excluded.kind, origin = excluded.origin,"
                " size = excluded.size, epoch = excluded.epoch",
                (value, kind, json.dumps(origin), size, self.epoch),
            )

    def artifact(self, value: str) -> JSON | None:
        row = self.query_one("SELECT kind, origin, size FROM skeleton_deploy.artifact WHERE digest = %s", (value,))
        return None if row is None else {"kind": row[0], "origin": row[1], "size": int(row[2])}

    def record_release_inputs(self, release: str, inputs: JSON) -> None:
        import json

        with self._lock:
            self.assert_primary()
            self.primary_execute(
                "INSERT INTO skeleton_deploy.release_inputs (release, inputs, epoch) VALUES (%s, %s, %s)"
                " ON CONFLICT (release) DO UPDATE SET inputs = excluded.inputs, epoch = excluded.epoch",
                (Path(release).name, json.dumps(inputs), self.epoch),
            )

    def release_inputs(self, release: str) -> JSON | None:
        row = self.query_one(
            "SELECT inputs FROM skeleton_deploy.release_inputs WHERE release = %s", (Path(release).name,)
        )
        return None if row is None else row[0]

    def set_sources(self, sources: list[JSON]) -> None:
        """Mirror the platform page's sources for the other nodes: ids, repositories, publishers only."""
        import json

        with self._lock:
            self.assert_primary()
            ids = [source["id"] for source in sources]
            self.primary_execute("DELETE FROM skeleton_deploy.source WHERE NOT (id = ANY(%s))", (ids,))
            for source in sources:
                self.primary_execute(
                    "INSERT INTO skeleton_deploy.source (id, github, url, publisher, channels, private, epoch)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET github = excluded.github,"
                    " url = excluded.url, publisher = excluded.publisher, channels = excluded.channels,"
                    " private = excluded.private, epoch = excluded.epoch",
                    (
                        source["id"],
                        source["github"],
                        source["url"],
                        source["publisher"],
                        json.dumps(source["channels"]),
                        source["private"],
                        self.epoch,
                    ),
                )

    def sources(self) -> list[JSON]:
        rows = self.query_all(
            "SELECT id, github, url, publisher, channels, private FROM skeleton_deploy.source ORDER BY id"
        )
        return [
            {"id": row[0], "github": row[1], "url": row[2], "publisher": row[3], "channels": row[4], "private": row[5]}
            for row in rows
        ]

    def set_publishers(self, publishers: list[JSON]) -> None:
        """Mirror the app publishers registered on the page (#1042): ids, public keys, fingerprints."""
        with self._lock:
            self.assert_primary()
            ids = [publisher["id"] for publisher in publishers]
            self.primary_execute("DELETE FROM skeleton_deploy.publisher WHERE NOT (id = ANY(%s))", (ids,))
            for publisher in publishers:
                self.primary_execute(
                    "INSERT INTO skeleton_deploy.publisher (id, public_key_pem, fingerprint, epoch)"
                    " VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET public_key_pem = excluded.public_key_pem,"
                    " fingerprint = excluded.fingerprint, epoch = excluded.epoch",
                    (publisher["id"], publisher["public_key_pem"], publisher["fingerprint"], self.epoch),
                )

    def publishers(self) -> list[JSON]:
        rows = self.query_all("SELECT id, public_key_pem, fingerprint FROM skeleton_deploy.publisher ORDER BY id")
        return [{"id": row[0], "public_key_pem": row[1], "fingerprint": row[2]} for row in rows]

    def set_transport_key(self, public_key: str) -> None:
        """The primary's X25519 public key (base64) for the tokens followers forward (#1043)."""
        with self._lock:
            self.assert_primary()
            self.primary_execute(
                "INSERT INTO skeleton_deploy.transport_key (id, public_key, epoch) VALUES (1, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET public_key = excluded.public_key, epoch = excluded.epoch",
                (public_key, self.epoch),
            )

    def transport_key(self) -> str | None:
        row = self.query_one("SELECT public_key FROM skeleton_deploy.transport_key WHERE id = 1")
        return None if row is None else str(row[0])

    def agent_target(self) -> JSON | None:
        row = self.query_one("SELECT version, release, epoch FROM skeleton_deploy.agent_target WHERE id = 1")
        return None if row is None else {"version": row[0], "release": row[1], "epoch": int(row[2])}

    def cluster_release(self) -> JSON | None:
        row = self.query_one(
            'SELECT release, generation, release_digest, epoch FROM skeleton_deploy."primary" WHERE id = 1'
        )
        if row is None or not row[0]:
            return None
        return {"release": row[0], "generation": row[1], "release_digest": row[2], "epoch": int(row[3])}

    def forget(self, node_id: str) -> None:
        with self._lock:
            primary = self.primary()
            if primary and primary["node_id"] == node_id:
                raise AgentError("cannot_forget_primary", 409)
            self._execute("DELETE FROM skeleton_deploy.node WHERE node_id = %s", (node_id,))

    # ------------------------------------------------------------------ the primary

    @property
    def is_primary(self) -> bool:
        with self._lock:
            return self.epoch is not None and self._lock_conn is not None

    def primary(self) -> JSON | None:
        row = self.query_one(
            'SELECT node_id, epoch, handover_to, extract(epoch FROM now() - renewed_at) FROM skeleton_deploy."primary"'
            " WHERE id = 1"
        )
        if row is None:
            return None
        node_id, epoch, handover_to, age = row
        return {
            "node_id": node_id,
            "epoch": int(epoch),
            "handover_to": handover_to,
            "renewed_age_s": float(age),
        }

    def try_acquire(self) -> bool:
        """Take the lock and the next epoch; False when another candidate holds it."""
        with self._lock:
            if not self.settings.candidate or self.is_primary:
                return self.is_primary
            connection = self._connect(self.settings.database_url)
            try:
                acquired = connection.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]
            except Exception:
                connection.close()
                raise
            if not acquired:
                connection.close()
                return False
            try:
                with connection.transaction():
                    row = connection.execute(
                        'UPDATE skeleton_deploy."primary" SET node_id = %s, epoch = epoch + 1, acquired_at = now(),'
                        " renewed_at = now(), cluster_url = '', handover_to = NULL WHERE id = 1 RETURNING epoch",
                        (self.settings.node_id,),
                    ).fetchone()
                    if row is None:
                        row = connection.execute(
                            'INSERT INTO skeleton_deploy."primary" (id, node_id, epoch, acquired_at, renewed_at)'
                            " VALUES (1, %s, 1, now(), now()) RETURNING epoch",
                            (self.settings.node_id,),
                        ).fetchone()
            except Exception:
                connection.close()
                raise
            self._lock_conn = connection
            self.epoch = int(row[0])
            self._last_renew = self._clock()
            return True

    def renew(self) -> bool:
        """Refresh ``renewed_at``; False (and released) when the epoch moved or a handover asks for it."""
        with self._lock:
            if not self.is_primary or self._lock_conn is None:
                return False
            try:
                row = self._lock_conn.execute(
                    'UPDATE skeleton_deploy."primary" SET renewed_at = now() WHERE id = 1 AND epoch = %s AND node_id = %s'
                    " RETURNING handover_to",
                    (self.epoch, self.settings.node_id),
                ).fetchone()
            except Exception:  # noqa: BLE001 - a lost session is a lost lock: become a follower
                self.release()
                return False
            if row is None or (row[0] and row[0] != self.settings.node_id):
                self.release()
                return False
            self._last_renew = self._clock()
            return True

    def release(self) -> None:
        """Give the lock back (or let the closed session do it) and become a follower."""
        with self._lock:
            connection, self._lock_conn, self.epoch = self._lock_conn, None, None
            if connection is None:
                return
            try:
                connection.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            except Exception:  # noqa: BLE001, S110 - closing the session releases the lock anyway
                pass
            connection.close()

    def assert_primary(self) -> None:
        """Before every step that changes the database: still the lock holder, still the epoch."""
        with self._lock:
            if not self.is_primary or self._lock_conn is None:
                raise AgentError("not_primary", 409)
            try:
                self._lock_conn.execute("SELECT 1").fetchone()
                row = self._lock_conn.execute(
                    'SELECT epoch, node_id FROM skeleton_deploy."primary" WHERE id = 1'
                ).fetchone()
            except Exception:  # noqa: BLE001 - a lost session is a lost lock: refuse the step
                self.release()
                raise AgentError("not_primary", 409) from None
            if row is None or int(row[0]) != self.epoch or row[1] != self.settings.node_id:
                self.release()
                raise AgentError("not_primary", 409)

    def request_handover(self, target: str, *, busy: bool) -> JSON:
        """Ask the primary to give the lock to ``target`` (an alive candidate), only when idle."""
        if busy:
            raise AgentError("cluster_busy", 409)
        with self._lock:
            primary = self.primary()
            nodes = {node["node_id"]: node for node in self.nodes()}
            node = nodes.get(target)
            if (
                primary is None
                or node is None
                or node["role"] != "candidate"
                or not node["alive"]
                or target == primary["node_id"]
            ):
                raise AgentError("handover_target_invalid", 409)
            cursor = self._execute(
                'UPDATE skeleton_deploy."primary" SET handover_to = %s WHERE id = 1 AND epoch = %s',
                (target, primary["epoch"]),
            )
            if cursor.rowcount != 1:
                raise AgentError("stale_epoch", 409)
            return {"state": "requested", "from": primary["node_id"], "to": target, "epoch": primary["epoch"]}

    # ------------------------------------------------------------------ status

    def nodes(self) -> list[JSON]:
        rows = self.query_all(
            "SELECT node_id, role, release, generation, phase, phase_epoch, agent_version,"
            " extract(epoch FROM now() - heartbeat_at), extract(epoch FROM now() - registered_at), services,"
            # to_jsonb: the column of version 8 (#1145), read as '' before a candidate added it.
            " problem, problem_target, COALESCE(to_jsonb(n) ->> 'agent_protocol', ''),"
            " (to_jsonb(n) ->> 'config_revision')::bigint, COALESCE(to_jsonb(n) ->> 'key_ids', '')"
            " FROM skeleton_deploy.node n ORDER BY node_id"
        )
        return [
            {
                "node_id": node_id,
                "role": role,
                "release": Path(release).name if release else "",
                "generation": generation,
                "phase": phase,
                "phase_epoch": phase_epoch,
                "agent_version": version,
                "agent_protocol": protocol if PROTOCOL.fullmatch(protocol or "") else "",
                "heartbeat_age_s": round(float(age), 1),
                "registered_age_s": float(registered),
                "alive": float(age) < ALIVE_S,
                "services": clean_services(services),
                "problem": problem if PROBLEM.fullmatch(problem or "") else "",
                "problem_target": problem_target if problem and PROBLEM.fullmatch(problem) else "",
                "config_revision": config_revision,
                "key_ids": [item for item in key_ids.split(",") if item],
            }
            for (
                node_id,
                role,
                release,
                generation,
                phase,
                phase_epoch,
                version,
                age,
                registered,
                services,
                problem,
                problem_target,
                protocol,
                config_revision,
                key_ids,
            ) in rows
        ]

    def refresh_snapshot(self) -> None:
        """Keep the answer of ``GET /cluster`` (#1164): built by the loop, read without the database."""
        status = self.status()
        status["checked_at"] = datetime.now(UTC).isoformat()
        self._snapshot = json.loads(json.dumps(status, default=str))  # One assignment: readers never see half.

    def snapshot(self) -> JSON:
        """The last status the loop built, never a query nor a wait for ``_lock``; ``checked_at`` says when.

        Before the first tick only what this node knows by itself, with ``checked_at`` None.
        """
        cached = getattr(self, "_snapshot", None)
        if cached is not None:
            return json.loads(json.dumps(cached))
        return {
            "mode": "cluster",
            **self._configuration(),
            "node_id": self.settings.node_id,
            "role": self.settings.role,
            "is_primary": False,
            "primary": None,
            "nodes": [],
            "problem": self.problem,
            "agent_target": None,
            "checked_at": None,
        }

    def _configuration(self) -> JSON:
        """Where the nodes read their configuration (#1528); said only in ``replicated`` mode."""
        return {} if self.copy is None else {"configuration": "replicated"}

    def status(self) -> JSON:
        with self._lock:
            return {
                "mode": "cluster",
                **self._configuration(),
                "node_id": self.settings.node_id,
                "role": self.settings.role,
                "is_primary": self.is_primary,
                "primary": self.primary(),
                "nodes": self.nodes(),
                "problem": self.problem,
                "agent_target": self.agent_target(),
            }

    # ------------------------------------------------------------------ shared storage of the candidates

    def storage_problem(self) -> str | None:
        """Two candidates need the same ``storage_root`` (journal, plans, uploads, backups)."""
        if not self.settings.candidate:
            return None
        marks = self.storage_root / ".cluster"
        marks.mkdir(parents=True, exist_ok=True, mode=0o700)
        (marks / self.settings.node_id).write_text(self.settings.node_id, encoding="utf-8")
        for node in self.nodes():
            if (
                node["role"] == "candidate"
                and node["node_id"] != self.settings.node_id
                and node["alive"]
                and node["registered_age_s"] > STORAGE_GRACE_S
                and not (marks / node["node_id"]).exists()
            ):
                return "cluster_storage_not_shared"
        return None

    # ------------------------------------------------------------------ the loop

    def _may_try(self, primary: JSON | None, now: float) -> bool:
        waited = now - self.started
        if not self.settings.preferred and primary is None and waited < FIRST_WAIT_S:
            return False
        if primary and primary["handover_to"] and primary["handover_to"] != self.settings.node_id:
            if waited < HANDOVER_WAIT_S or (self._last_try is not None and now - self._last_try < HANDOVER_WAIT_S):
                return False
        return self._last_try is None or now - self._last_try >= RETRY_S

    def tick(
        self, *, describe: Callable[[], JSON] | None = None, on_acquired: Callable[[], None] | None = None
    ) -> None:
        """One step of the background loop of ``serve``: heartbeat, renew or try the lock."""
        state = describe() if describe else {}
        self.heartbeat(
            release=str(state.get("release", "")),
            generation=state.get("generation"),
            services=state.get("services"),
            problem=self.agent_problem,
        )
        if not self.settings.candidate:
            return
        now = self._clock()
        if self.is_primary:
            if now - self._last_renew >= RENEW_S:
                self.renew()
            return
        self.problem = self.storage_problem()
        if self.problem:
            return
        if not self._may_try(self.primary(), now):
            return
        self._last_try = now
        if self.try_acquire() and on_acquired is not None:
            on_acquired()


def coordinator_for(config: Any, *, agent_version: str = "", agent_protocol: str = "") -> Coordinator | None:
    settings = settings_for(config)
    if settings is None:
        return None
    coordinator = Coordinator(
        settings, storage_root=Path(config["storage_root"]), agent_version=agent_version, agent_protocol=agent_protocol
    )
    from .instance_config import local_copy

    coordinator.copy = local_copy(config)
    if coordinator.copy is not None:
        from .joins import private_dir

        coordinator.private_root = private_dir(config)
    return coordinator
