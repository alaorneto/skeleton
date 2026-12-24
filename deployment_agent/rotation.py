"""A new master key on every node without downtime (#1531, ADR 0002).

The two steps of ``instance rotate-key``, driven by the primary's tick over ``instance_config.rotation``:

1. ``distribute``: the new key is sealed to every admitted node, which appends it to its key file. Both
   keys decrypt; the old one is still the one that encrypts.
2. ``reencrypt``: once every admitted node reports the new key, a revision with the same values under
   it becomes the applied one. The nodes take it without a restart: what they read does not change.
3. ``retire``: once every node is on that revision, each one drops the old key. When all report only the
   new key, the older revisions go away and the rotation ends.

An admitted node that does not answer holds the rotation, and the old key with it: it would come back
unable to read its configuration. The page names it; forgetting the node lets the rotation go on.
Everything is in the database, so another primary continues from where the first one stopped. The
configuration cannot change meanwhile (``instance_key_rotating``).
"""

from __future__ import annotations

from typing import Any

from . import instance_config, joins, sealing
from .storage import AgentError
from .types import JSON


def _context(node_id: str, key_id: str) -> str:
    return f"skeleton-master-key:{node_id}:{key_id}"


def _key(copy: Any, key_id: str) -> bytes | None:
    from skeleton_protocol.instance import crypto

    return next((key for key in copy.keys() if crypto.key_id(key) == key_id), None)


def _set(coordinator: Any, step: str, key_id: str) -> None:
    coordinator.fenced_update(
        "UPDATE skeleton_deploy.instance_config SET rotation = %s, rotation_key = %s, epoch = %s WHERE id = 1",
        (step, key_id, coordinator.epoch),
    )


def _seal_to(coordinator: Any, key: bytes, key_id: str, *, missing: bool = False) -> None:
    sealed = {
        row[0]: row[1] for row in coordinator.query_all("SELECT node_id, sealed_key FROM skeleton_deploy.node_admitted")
    }
    for node_id, public_key in joins.admitted_nodes(coordinator).items():
        if public_key and not (missing and sealed.get(node_id)):
            coordinator.primary_execute(
                "UPDATE skeleton_deploy.node_admitted SET sealed_key = %s WHERE node_id = %s AND removed_at IS NULL",
                (sealing.seal(sealing.public_bytes(public_key), key, _context(node_id, key_id)), node_id),
            )


def start(service: Any, body: JSON) -> JSON:
    """``POST /instance/key/rotate``: the new key is made here, on the primary, and never leaves unsealed."""
    from cryptography.fernet import Fernet

    from skeleton_protocol.instance import crypto

    if set(body) != {"actor_id"}:
        raise AgentError("unknown_fields")
    copy, coordinator = instance_config._copy(service), service.coordinator
    with coordinator._lock:
        coordinator.assert_primary()
        state = instance_config._writable(coordinator)
        if state["latest"] != state["applied"]:
            raise AgentError("instance_change_pending", 409)
        if coordinator.query_one("SELECT 1 FROM skeleton_deploy.node_join WHERE state = 'approved' LIMIT 1"):
            raise AgentError("node_join_running", 409)  # Its package already has the old key alone.
        key = Fernet.generate_key()
        key_id = crypto.key_id(key)
        crypto.write_keys(copy.key_path, [*copy.keys(), key])
        coordinator.primary_execute("UPDATE skeleton_deploy.node_admitted SET sealed_key = ''")
        _seal_to(coordinator, key, key_id)
        _set(coordinator, "distribute", key_id)
    coordinator.notice("rollout")
    instance_config._event("agent.instance_key_rotation_started", service, actor_id=str(body["actor_id"])[:64])
    return {"rotation": "distribute"}


def waiting(coordinator: Any, state: JSON) -> list[str]:
    """The admitted nodes the current step still waits for, in order."""
    nodes = {node["node_id"]: node for node in coordinator.nodes()}
    key_id = state["rotation_key"]

    def ready(node: JSON | None) -> bool:
        if node is None or not node["alive"]:
            return False
        if state["rotation"] == "distribute":
            return key_id in node["key_ids"]
        if state["rotation"] == "reencrypt":
            return bool(node["config_revision"] == state["applied"])
        return bool(node["key_ids"] == [key_id])

    return [node_id for node_id in joins.admitted_nodes(coordinator) if not ready(nodes.get(node_id))]


def advance(service: Any) -> None:
    """The primary's tick: one step forward when every admitted node finished the current one."""
    coordinator = service.coordinator
    with coordinator._lock:
        state = instance_config.pointers(coordinator)
        if state is None or not state["rotation"]:
            return
        copy, key_id = instance_config._copy(service), state["rotation_key"]
        key = _key(copy, key_id)
        if key is None:
            return  # This node took over the primary: ``follow`` first opens the key sealed to it.
        if state["rotation"] == "distribute":
            _seal_to(coordinator, key, key_id, missing=True)
        if waiting(coordinator, state):
            return
        if state["rotation"] == "distribute":
            with coordinator.primary_transaction():
                _reencrypt(copy, coordinator, state, key, key_id)
                _set(coordinator, "reencrypt", key_id)
        elif state["rotation"] == "reencrypt":
            _set(coordinator, "retire", key_id)
        else:
            with coordinator.primary_transaction():
                coordinator.primary_execute(
                    "DELETE FROM skeleton_deploy.instance_revision WHERE revision < %s", (state["applied"],)
                )
                coordinator.primary_execute("UPDATE skeleton_deploy.node_admitted SET sealed_key = ''")
                coordinator.fenced_update(
                    "UPDATE skeleton_deploy.instance_config SET rotation = '', rotation_key = '', rotated_at = now(),"
                    " epoch = %s WHERE id = 1",
                    (coordinator.epoch,),
                )
            instance_config._event("agent.instance_key_rotated", service)
    coordinator.notice("rollout")


def _reencrypt(copy: Any, coordinator: Any, state: JSON, key: bytes, key_id: str) -> None:
    from cryptography.fernet import Fernet, MultiFernet

    from skeleton_protocol.instance import crypto

    values, ca, current = instance_config._revision(coordinator, state["latest"])
    if current == key_id:
        return  # The revision was written, and this step stopped before saying so.
    plain, fernet = copy.plain(values), MultiFernet([Fernet(key)])
    again = {
        name: (crypto.encrypt(fernet, plain[name]) if secret else value, secret)
        for name, (value, secret) in values.items()
    }
    instance_config._next_revision(coordinator, state, again, ca, key_id, "key-rotation", apply=True)


def follow(service: Any) -> None:
    """Every node's tick: take the key sealed to it, and drop the old one once nothing needs it."""
    from skeleton_protocol.instance import crypto

    copy, coordinator = instance_config.local_copy(service.config), service.coordinator
    if copy is None:
        return
    with coordinator._lock:  # Never between the new key in the file and the rotation in the database.
        state = instance_config.pointers(coordinator)
        if state is None:
            return
        keys, key_id = copy.keys(), state["rotation_key"]
        if state["rotation"] and key_id not in copy.key_ids():
            node_id = coordinator.settings.node_id
            row = coordinator.query_one(
                "SELECT sealed_key FROM skeleton_deploy.node_admitted WHERE node_id = %s", (node_id,)
            )
            if row is None or not row[0]:
                return
            private = sealing.node_private(joins.private_dir(service.config))
            key = sealing.unseal(private, row[0], _context(node_id, key_id))
            if crypto.key_id(key) != key_id:
                raise AgentError("sealed_value_unreadable", 409)
            crypto.write_keys(copy.key_path, [*keys, key])
        elif state["rotation"] in ("", "retire") and len(keys) > 1:
            _retire(copy, coordinator, state)


def _retire(copy: Any, coordinator: Any, state: JSON) -> None:
    """Only the applied revision's key stays, and only if it alone reads this node's copy and every pending value."""
    from cryptography.fernet import Fernet, MultiFernet

    from skeleton_protocol.instance import crypto

    if copy.store.replica_revision() != state["applied"]:
        return
    key = _key(copy, instance_config._revision(coordinator, state["applied"])[2])
    if key is None:
        return
    alone = MultiFernet([Fernet(key)])
    stored = [
        copy.store.settings(),
        *(instance_config._revision(coordinator, number)[0] for number in {state["applied"], state["latest"]}),
    ]
    try:
        for values in stored:
            for value, secret in values.values():
                if secret:
                    crypto.decrypt(alone, value)
    except crypto.InstanceKeyError:
        return
    crypto.write_keys(copy.key_path, [key])
