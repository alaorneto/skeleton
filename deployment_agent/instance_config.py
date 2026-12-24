"""The instance configuration of several nodes (#1528, ADR 0002): one source, one copy per node.

In ``SKELETON_INSTANCE_MODE=replicated`` every change is a numbered **revision** in
``skeleton_deploy.instance_revision`` with the whole configuration; secrets are Fernet tokens of the
master key, which never gets there. The web reads only the SQLite of its own node, as in
``standalone``: the agent of each node keeps that file equal to the **applied** revision.

- Only the primary writes, fenced by its epoch. The web of any node validates the value, encrypts a
  secret with the node's master key and hands it to its agent; the bus carries ciphertext only.
- A write names the revision the person saw; another one in between refuses it (``instance_conflict``).
- Saving never restarts anything. ``cluster restart`` applies the latest revision node by node
  (``rollout.restart_cluster``): each node tests a changed database or cache address, leaves the
  balancer, switches its copy, restarts and checks its health. ``applied`` only moves after the last
  node; on a failure every node goes back to the applied revision, and the node and the code stay.
- A node whose copy is not the applied revision (it was down, it just joined) switches when no
  rollout is in progress. If the effective values are the same (a rotated master key), it only
  replaces the file: nothing restarts.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .storage import AgentError, log_internal_error
from .types import JSON

REPLICATED = "replicated"
KEEP_REVISIONS = 20
MAX_VALUE_CHARS = 8192
MAX_CHANGES = 64
RETRY_S = 60.0
CA_TAKEN = "ca.taken"  # Beside the CA: the digest of the last ``SKELETON_CA_FILE`` this node took.
LATEST: Any = object()  # ``cluster restart`` without a revision: whatever is the latest one.
# Read by the agent before revision 1 exists: the address other nodes reach replaces the old one.
INITIAL = {"SKELETON_RUNTIME_DATABASE_URL": "DATABASE_URL", "SKELETON_RUNTIME_CACHE_URL": "CACHE_URL"}

Values = dict[str, tuple[str, bool]]


def runtime_values(config: Any) -> dict[str, str]:
    from .config import read_environment

    path = config.get("runtime_env_file")
    return read_environment(path) if path else {}


def replicated(config: Any) -> bool:
    return (runtime_values(config).get("SKELETON_INSTANCE_MODE") or "").strip().lower() == REPLICATED


@dataclass(frozen=True)
class LocalCopy:
    """This node's SQLite, master key and CA file."""

    database: Path
    key_path: Path

    @property
    def store(self) -> Any:
        from skeleton_protocol.instance.store import InstanceStore

        return InstanceStore(self.database)

    @property
    def ca_path(self) -> Path:
        from .probes import CA_NAME

        return self.database.parent / CA_NAME

    def keys(self) -> list[bytes]:
        from skeleton_protocol.instance.crypto import read_keys

        try:
            return read_keys(self.key_path)
        except OSError:
            return []

    def key_ids(self) -> list[str]:
        from skeleton_protocol.instance.crypto import key_id

        return [key_id(key) for key in self.keys()]

    def fernet(self) -> Any:
        from skeleton_protocol.instance import crypto

        try:
            return crypto.load_key(self.key_path)
        except crypto.InstanceKeyError:
            raise AgentError("instance_key_missing", 409) from None

    def plain(self, values: Values) -> dict[str, str]:
        """The effective values; ``instance_key_mismatch`` when a secret is not of this node's key."""
        from skeleton_protocol.instance import crypto

        fernet = self.fernet() if any(secret for _, secret in values.values()) else None
        try:
            return {
                key: crypto.decrypt(fernet, value) if secret and fernet is not None else value
                for key, (value, secret) in values.items()
            }
        except crypto.InstanceKeyError:
            raise AgentError("instance_key_mismatch", 409) from None

    def ca(self) -> str:
        try:
            return self.ca_path.read_text(encoding="ascii")
        except (OSError, UnicodeError):
            return ""

    def write_ca(self, text: str) -> None:
        from skeleton_protocol.instance.crypto import atomic_write

        if text and text != self.ca():
            atomic_write(self.ca_path, text.encode("ascii"), mode=0o644)

    def take_ca(self, text: str) -> None:
        """The CA of the operator's file, only when that file changed: an old one never undoes a revision's."""
        import hashlib

        from skeleton_protocol.instance.crypto import atomic_write

        taken, digest = self.database.parent / CA_TAKEN, hashlib.sha256(text.encode("ascii")).hexdigest()
        if taken.is_file() and taken.read_text(encoding="ascii").strip() == digest:
            return
        self.write_ca(text)
        atomic_write(taken, digest.encode("ascii"), mode=0o600)

    def write(self, values: Values, revision: int, ca: str = "") -> None:
        self.write_ca(ca)
        self.store.replace_all(values, revision=revision, source="agent:replicated")


def local_copy(config: Any) -> LocalCopy | None:
    """The copy of a node in ``replicated`` mode; None in the other modes."""
    runtime = runtime_values(config)
    if (runtime.get("SKELETON_INSTANCE_MODE") or "").strip().lower() != REPLICATED:
        return None
    database, key = runtime.get("SKELETON_INSTANCE_DB"), runtime.get("SKELETON_INSTANCE_KEY_FILE")
    if not database or not key:
        raise AgentError("invalid_agent_config")
    return LocalCopy(Path(database), Path(key))


def _copy(service: Any) -> LocalCopy:
    copy = local_copy(service.config)
    if copy is None or getattr(service, "coordinator", None) is None:
        raise AgentError("instance_not_replicated", 409)
    return copy


# --------------------------------------------------------------------------- before the agent starts


def prepare_local(environ: Any) -> None:
    """A candidate about to start in ``replicated``: its key must exist; its first copy gets the new addresses.

    Before revision 1 the SQLite is still the setup's, with the addresses of the Compose services. The
    two variables of ``INITIAL`` replace them here, once: from the first revision on, the
    configuration page is the only place to change them.
    """
    from skeleton_protocol.instance import crypto
    from skeleton_protocol.instance.schema import BY_ENV

    copy = LocalCopy(Path(environ["SKELETON_INSTANCE_DB"]), Path(environ["SKELETON_INSTANCE_KEY_FILE"]))
    ca_file = environ.get("SKELETON_CA_FILE")
    if ca_file and Path(ca_file).is_file():
        try:
            text = Path(ca_file).read_text(encoding="ascii")
        except (OSError, UnicodeError):
            raise AgentError("instance_ca_unreadable") from None
        if "PRIVATE KEY" in text:
            raise AgentError("instance_ca_private_key")
        if "BEGIN CERTIFICATE" in text:
            copy.take_ca(text)
    if not copy.keys():
        # A new key would strand the secrets other nodes hold: the first node comes from the setup,
        # and another candidate gets the key file of the instance by hand.
        raise AgentError("instance_key_missing", 409)
    if copy.store.replica_revision():
        return
    fernet, stored = copy.fernet(), copy.store.settings()
    billing = BY_ENV["SKELETON_BILLING_ENABLED"]  # Only a switch of the web: no longer the environment's.
    if environ.get(billing.env) and billing.key not in stored:
        copy.store.put(billing.key, billing.clean(environ[billing.env]), secret=False, source="agent:first-node")
    for name, target in INITIAL.items():
        value, key = environ.get(name), BY_ENV[target].key
        if not value:
            continue
        current = stored.get(key)
        if current is not None and copy.plain({key: current})[key] == value:
            continue
        copy.store.put(key, crypto.encrypt(fernet, value), secret=True, source="agent:first-node")


# --------------------------------------------------------------------------- reading


def _revision(coordinator: Any, revision: int) -> tuple[Values, str, str]:
    row = coordinator.query_one(
        "SELECT settings, ca, key_id FROM skeleton_deploy.instance_revision WHERE revision = %s", (revision,)
    )
    if row is None:
        raise AgentError("instance_revision_missing", 409)
    settings = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    return {key: (item["value"], bool(item["secret"])) for key, item in settings.items()}, row[1], row[2]


def pointers(coordinator: Any) -> JSON | None:
    """The latest and applied revisions, the last failure and the key rotation; None before revision 1."""
    row = coordinator.query_one(
        "SELECT c.last_number, c.applied, c.failed_revision, c.failed_node, c.failed_code, c.failed_at,"
        " c.rotation, c.rotation_key, c.rotated_at, (SELECT max(revision) FROM skeleton_deploy.instance_revision)"
        " FROM skeleton_deploy.instance_config c WHERE c.id = 1"
    )
    if row is None:
        return None
    return {
        "last_number": int(row[0]),
        "applied": int(row[1]),
        "failure": None
        if row[2] is None
        else {"revision": int(row[2]), "node": row[3], "code": row[4], "at": row[5].isoformat()},
        "rotation": row[6],
        "rotation_key": row[7],
        "rotated_at": row[8].isoformat() if row[8] else None,
        "latest": int(row[9]),
    }


def changed_keys(old: Values, new: Values) -> list[str]:
    """Keys whose stored value differs; an untouched secret keeps its token, so it never shows."""
    return sorted(key for key in {*old, *new} if old.get(key) != new.get(key))


def overview(service: Any) -> JSON:
    """``GET /instance/config``: what the page shows. A secret is only ``set``; never a token."""
    from .rotation import waiting

    _copy(service)
    coordinator = service.coordinator
    state = pointers(coordinator)
    if state is None:
        raise AgentError("instance_not_ready", 503)
    latest, _, _ = _revision(coordinator, state["latest"])
    pending = (
        changed_keys(_revision(coordinator, state["applied"])[0], latest) if state["latest"] != state["applied"] else []
    )
    running = coordinator.query_one(
        "SELECT operation_id, current_node, config_revision FROM skeleton_deploy.rollout"
        " WHERE phase <> 'done' AND config_revision IS NOT NULL AND epoch ="
        ' (SELECT epoch FROM skeleton_deploy."primary" WHERE id = 1) ORDER BY started_at DESC LIMIT 1'
    )
    return {
        "revision": state["latest"],
        "applied": state["applied"],
        "pending": pending,
        "settings": {key: None if secret else value for key, (value, secret) in latest.items()},
        "failure": state["failure"] if pending else None,
        "applying": None
        if running is None
        else {"revision": int(running[2]), "node": running[1] or coordinator.settings.node_id},
        "rotation": state["rotation"],
        "rotation_waiting": waiting(coordinator, state) if state["rotation"] else [],
        "rotated_at": state["rotated_at"],
        "nodes": [
            {"node_id": node["node_id"], "revision": node["config_revision"], "alive": node["alive"]}
            for node in coordinator.nodes()
        ],
    }


# --------------------------------------------------------------------------- writing (the primary)


def _insert(coordinator: Any, number: int, values: Values, ca: str, key_id: str, author: str) -> None:
    coordinator.fenced_update(
        "INSERT INTO skeleton_deploy.instance_revision (revision, settings, ca, key_id, author, epoch)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (
            number,
            json.dumps({key: {"value": value, "secret": secret} for key, (value, secret) in values.items()}),
            ca,
            key_id,
            author,
            coordinator.epoch,
        ),
    )


def _next_revision(
    coordinator: Any, state: JSON, values: Values, ca: str, key_id: str, author: str, *, apply: bool = False
) -> int:
    """A new latest revision; ``apply`` makes it the applied one at once (the values did not change)."""
    number = state["last_number"] + 1
    with coordinator.primary_transaction():  # The revision and its number: one without the other blocks every write.
        _insert(coordinator, number, values, ca, key_id, author)
        coordinator.fenced_update(
            "UPDATE skeleton_deploy.instance_config SET last_number = %s, applied = %s, epoch = %s WHERE id = 1",
            (number, number if apply else state["applied"], coordinator.epoch),
        )
        coordinator.primary_execute(
            "DELETE FROM skeleton_deploy.instance_revision WHERE revision < %s AND revision < %s",
            (number - KEEP_REVISIONS, state["applied"]),
        )
    return number


def seed(service: Any) -> None:
    """The primary, when it takes the lock: revision 1 from its own copy; later, only a changed CA."""
    copy = local_copy(service.config)
    coordinator = getattr(service, "coordinator", None)
    if copy is None or coordinator is None or not coordinator.is_primary:
        return
    state = pointers(coordinator)
    if state is None:
        from skeleton_protocol.instance.schema import CATALOG

        values: Values = {key: row for key, row in copy.store.settings().items() if key in CATALOG}
        copy.plain(values)  # A secret this node cannot read must never become the instance's.
        with coordinator.primary_transaction():
            _insert(coordinator, 1, values, copy.ca(), copy.key_ids()[0], "first-node")
            coordinator.fenced_update(
                "INSERT INTO skeleton_deploy.instance_config (id, last_number, applied, epoch) VALUES (1, 1, 1, %s)",
                (coordinator.epoch,),
            )
        copy.write(values, 1)  # Its services have not started yet: the launchers wait for the agent.
        return
    if copy.store.replica_revision() != state["applied"]:
        return  # A candidate that was away: its CA may be the old one, and it takes the applied revision first.
    latest, ca, key_id = _revision(coordinator, state["latest"])
    if copy.ca() and copy.ca() != ca and not state["rotation"]:
        _next_revision(coordinator, state, latest, copy.ca(), key_id, "ca-file")


def _validated(copy: LocalCopy, changes: Any) -> dict[str, tuple[str, bool] | None]:
    """Only catalog keys, with the secrecy of the catalog; a secret must be of this instance's key."""
    from skeleton_protocol.instance.schema import CATALOG

    if not isinstance(changes, dict) or not changes or len(changes) > MAX_CHANGES:
        raise AgentError("invalid_instance_change")
    result: dict[str, tuple[str, bool] | None] = {}
    for key, value in changes.items():
        spec = CATALOG.get(key) if isinstance(key, str) else None
        if spec is None:
            raise AgentError("unknown_instance_key")
        if value is None:
            if spec.required_for_setup:
                raise AgentError("instance_key_required", 409)
            result[key] = None
            continue
        if (
            not isinstance(value, str)
            or len(value) > MAX_VALUE_CHARS
            or any(character in value for character in "\n\r\x00")
        ):
            raise AgentError("invalid_instance_change")
        result[key] = (value, spec.secret)
    copy.plain({key: value for key, value in result.items() if value is not None})
    return result


def change(service: Any, body: JSON) -> JSON:
    """``POST /instance/config/set``: a new revision from the one the person saw; nothing restarts."""
    if set(body) != {"changes", "expected_revision", "actor_id"}:
        raise AgentError("unknown_fields")
    copy, coordinator = _copy(service), service.coordinator
    changes = _validated(copy, body["changes"])
    with coordinator._lock:
        coordinator.assert_primary()
        state = _writable(coordinator)
        if type(body["expected_revision"]) is not int or body["expected_revision"] != state["latest"]:
            raise AgentError("instance_conflict", 409)
        values, ca, key_id = _revision(coordinator, state["latest"])
        for key, value in changes.items():
            if value is None:
                values.pop(key, None)
            else:
                values[key] = value
        number = _next_revision(coordinator, state, values, ca, key_id, str(body["actor_id"])[:64])
    _event("agent.instance_changed", service, revision=number, keys=sorted(changes), actor_id=str(body["actor_id"]))
    return {"revision": number, "applied": state["applied"]}


def _writable(coordinator: Any) -> JSON:
    state = pointers(coordinator)
    if state is None:
        raise AgentError("instance_not_ready", 503)
    if state["rotation"]:
        raise AgentError("instance_key_rotating", 409)
    if _applying(coordinator):
        raise AgentError("cluster_busy", 409)  # The revision being applied stays the latest until it ends.
    return state


def _applying(coordinator: Any) -> bool:
    row = coordinator.query_one(
        "SELECT 1 FROM skeleton_deploy.rollout WHERE phase <> 'done' AND config_revision IS NOT NULL AND epoch = %s",
        (coordinator.epoch,),
    )
    return row is not None


def discard(service: Any, body: JSON) -> JSON:
    """``POST /instance/config/discard``: forget the saved changes that were never applied."""
    if set(body) != {"expected_revision", "actor_id"}:
        raise AgentError("unknown_fields")
    _copy(service)
    coordinator = service.coordinator
    with coordinator._lock:
        coordinator.assert_primary()
        state = _writable(coordinator)
        if body["expected_revision"] != state["latest"]:
            raise AgentError("instance_conflict", 409)
        with coordinator.primary_transaction():
            coordinator.primary_execute(
                "DELETE FROM skeleton_deploy.instance_revision WHERE revision > %s", (state["applied"],)
            )
            coordinator.primary_execute(
                "UPDATE skeleton_deploy.instance_config SET failed_revision = NULL WHERE id = 1 AND epoch <= %s",
                (coordinator.epoch,),
            )
    _event("agent.instance_discarded", service, revision=state["applied"], actor_id=str(body["actor_id"]))
    return {"revision": state["applied"], "applied": state["applied"]}


def _event(event: str, service: Any, **values: Any) -> None:
    """One JSON line for the operator's log: keys and numbers, never a value."""
    import sys

    record = {"event": event, "node_id": service.coordinator.settings.node_id, **values}
    print(json.dumps(record, sort_keys=True), file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- one node's switch


class Switch:
    """This node's copy becoming ``revision``, with the way back; ``prepare`` runs before any stop."""

    def __init__(self, service: Any, revision: int) -> None:
        self.copy = _copy(service)
        self.revision = revision
        self.values, self.ca, self.key_id = _revision(service.coordinator, revision)
        self.previous = (self.copy.store.settings(), self.copy.store.replica_revision(), self.copy.ca())
        self.plain = self.copy.plain(self.values)

    def restarts(self) -> bool:
        """Whether the running processes would read something else after the switch."""
        try:
            before = self.copy.plain(self.previous[0])
        except AgentError:
            return True
        return before != self.plain or bool(self.ca and self.ca != self.previous[2])

    def prepare(self) -> None:
        """A changed address is tested from this node before anything stops."""
        from . import probes

        try:
            before = self.copy.plain(self.previous[0])
        except AgentError:
            before = {}
        if self.ca:
            self.copy.write_ca(self.ca)  # The new addresses may already need it; the old ones do not mind.
        try:
            if self.plain.get("database_url") and before.get("database_url") != self.plain["database_url"]:
                probes.check_database(self.plain["database_url"])
            if self.plain.get("cache_url") and before.get("cache_url") != self.plain["cache_url"]:
                probes.check_cache(self.plain["cache_url"])
        except AgentError:
            self.copy.write_ca(self.previous[2])
            raise

    def apply(self) -> None:
        self.copy.write(self.values, self.revision, self.ca)

    def undo(self) -> None:
        self.copy.write(self.previous[0], self.previous[1], self.previous[2])


def switch_for(service: Any, revision: int | None) -> Switch | None:
    """The switch a node's turn of a rolling restart needs, already tested; None when there is none."""
    if revision is None:
        return None
    copy = local_copy(service.config)
    if copy is None or copy.store.replica_revision() == revision:
        return None
    switch = Switch(service, revision)
    switch.prepare()
    return switch


def _serving(service: Any) -> bool:
    """A service of this node runs now, whatever this agent process started."""
    from .coordination import read_services

    services = read_services((service.config.get("service_control") or {}).get("state_root"))
    return any(service["state"] == "running" for service in services.values())


def behind(service: Any) -> bool:
    """Whether this node's copy is not the applied revision."""
    copy, state = local_copy(service.config), pointers(service.coordinator)
    return copy is not None and state is not None and copy.store.replica_revision() != state["applied"]


def converge(service: Any, follower: Any) -> bool:
    """Outside a rollout, make this node's copy the applied revision; True when it already is, or now is.

    With its services running, the node leaves the balancer and restarts as in its turn of a
    rollout; waiting to start (the launchers hold until the agent says so), it only takes the copy.
    """
    copy = local_copy(service.config)
    if copy is None:
        return True
    coordinator = service.coordinator
    state = pointers(coordinator)
    if state is None:
        return False
    if copy.store.replica_revision() == state["applied"]:
        if follower.config_problem:
            follower.config_problem = None
            coordinator.agent_problem = None
        return True
    if time.monotonic() < follower.config_retry_at:
        return bool(copy.store.replica_revision())
    try:
        switch = Switch(service, state["applied"])
        release, _ = follower._active()
        if release is None or not _serving(service) or not switch.restarts():
            switch.apply()
        else:
            from .rollout import roll_local

            switch.prepare()
            roll_local(service, release, release, "instance-config", change=switch.apply, undo=switch.undo)
    except Exception as error:  # noqa: BLE001 - reported on the node's row and tried again later
        if not isinstance(error, AgentError):
            log_internal_error(error)
        follower.config_retry_at = time.monotonic() + RETRY_S
        follower.config_problem = error.code if isinstance(error, AgentError) else "instance_not_applied"
        coordinator.agent_problem = (follower.config_problem, "")
        return bool(copy.store.replica_revision())
    follower.config_problem = None
    coordinator.agent_problem = None
    return True


# --------------------------------------------------------------------------- the rollout (the primary)


def revision_to_apply(service: Any, revision: Any = LATEST) -> JSON | None:
    """What a restart of the nodes installs, or why it cannot start; None outside ``replicated``.

    ``revision`` is the one the person saw: another one saved since then refuses it. ``None`` keeps the
    applied configuration, for a restart asked where no change is shown.
    """
    if local_copy(service.config) is None:
        if revision is not LATEST:
            raise AgentError("instance_not_replicated", 409)
        return None
    state = pointers(service.coordinator)
    if state is None:
        raise AgentError("instance_not_ready", 503)
    if state["rotation"]:
        raise AgentError("instance_key_rotating", 409)
    if revision is None:
        return {**state, "target": state["applied"]}
    if revision is not LATEST and (type(revision) is not int or revision != state["latest"]):
        raise AgentError("instance_conflict", 409)
    return {**state, "target": state["latest"]}


class Apply:
    """The configuration's part of ``restart_cluster``: which revision, and how it ends."""

    def __init__(self, service: Any, operation_id: str, revision: int, applied: int) -> None:
        self.service = service
        self.coordinator = service.coordinator
        self.operation_id = operation_id
        self.revision = revision
        self.applied = applied
        self.current = revision  # What each node's turn installs: ``applied`` again on the way back.
        self.done: list[str] = []

    @classmethod
    def begin(cls, service: Any, operation_id: str, revision: Any = LATEST) -> Apply | None:
        state = revision_to_apply(service, revision)
        if state is None:
            return None
        apply = cls(service, operation_id, state["target"], state["applied"])
        apply.target(apply.revision)
        return apply

    def target(self, revision: int) -> None:
        self.current = revision
        self.coordinator.fenced_update(
            "UPDATE skeleton_deploy.rollout SET config_revision = %s WHERE operation_id = %s AND epoch = %s",
            (revision, self.operation_id, self.coordinator.epoch),
        )

    def commit(self) -> None:
        if self.revision == self.applied:
            return  # Nothing new was installed: a saved change and its last failure stay as they are.
        self.coordinator.fenced_update(
            "UPDATE skeleton_deploy.instance_config SET applied = %s, failed_revision = NULL, epoch = %s WHERE id = 1",
            (self.revision, self.coordinator.epoch),
        )
        _event("agent.instance_applied", self.service, revision=self.revision)

    def fail(self, node: str, code: str, back: Callable[[str], None]) -> None:
        """Record who failed and why; the nodes already on the new revision go back one at a time."""
        if self.revision == self.applied:
            return  # The configuration did not change: there is nothing to record or to undo.
        self.coordinator.fenced_update(
            "UPDATE skeleton_deploy.instance_config SET failed_revision = %s, failed_node = %s, failed_code = %s,"
            " failed_at = now(), epoch = %s WHERE id = 1",
            (self.revision, node, code[:64], self.coordinator.epoch),
        )
        _event("agent.instance_apply_failed", self.service, revision=self.revision, node=node, error=code)
        self.target(self.applied)
        for done in reversed(self.done):
            try:
                back(done)
            except Exception as error:  # noqa: BLE001 - it converges on its own after the rollout ends
                if not isinstance(error, AgentError):
                    log_internal_error(error)


__all__ = ["Apply", "LocalCopy", "change", "converge", "discard", "local_copy", "overview", "prepare_local", "seed"]
