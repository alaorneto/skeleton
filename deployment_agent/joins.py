"""The nodes that may take part in the instance, and the inclusion of a new one (#1530, #1531, ADR 0002).

**Inclusion.** The administrator issues a one-time code on the Nós page; the web keeps it, and the agents
only see its selector and a digest. The new server shows its request with that code; both screens show the
fingerprint of its public key; only after the approval does the primary seal, to that key, what the node
needs. The sealed package leaves the database at the delivery or at the end of its time.

- Everything a caller without the right code hears is one refusal (``join_refused``): wrong, used,
  expired, cancelled or unknown. A wrong proof counts against the inclusion its selector names; the
  fifth cancels it. An unknown selector writes nothing.
- The first request binds the public key; another key with the same code is refused.
- A node is **admitted** when it confirms that it opened the package.

**Admission.** ``node_admitted`` is what lets a node serve. A follower without its row, or with one the
administrator removed, stops its services and goes back to the entry screen. A candidate has the owner
credential, so it admits itself, unless it was forgotten: then ``cluster admit`` brings it back.
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any

from skeleton_protocol import joining

from . import instance_config, prepare, sealing
from .storage import AgentError
from .types import JSON

JOINED_FILE = "node-join.json"  # In the node's private directory: what it received, kept 0600.
OPEN_STATES = ("open", "requested", "approved")
ACTIVE_STATES = (*OPEN_STATES, "delivered")
MAX_ACTIVE = 10
DELIVERED_S = 3600  # A node that never showed up after the delivery is said to have failed.
SHOWN_S = 24 * 3600
KEPT_DAYS = 30
ACTIONS = ("request", "status", "confirm", "report")
MAX_VERSION_CHARS = 32
# What an inclusion that ends without the node says when somebody already has its package (#1531).
TAKEN = "CASE WHEN fetched_at IS NULL THEN error ELSE 'node_join_taken' END"
PACKAGE_VERSION = 1


def private_dir(config: Any) -> Path:
    return Path(config["runtime_env_file"]).parent


def package_context(selector: str) -> str:
    return f"skeleton-node-join:{selector}"


# --------------------------------------------------------------------------- admission


def admission(coordinator: Any, node_id: str) -> str:
    """``admitted``, ``removed`` or ``unknown``."""
    row = coordinator.query_one(
        "SELECT removed_at IS NULL FROM skeleton_deploy.node_admitted WHERE node_id = %s", (node_id,)
    )
    return "unknown" if row is None else "admitted" if row[0] else "removed"


def admitted_key(coordinator: Any, node_id: str) -> str | None:
    """The public key of an admitted node; None for a forgotten or unknown one."""
    row = coordinator.query_one(
        "SELECT public_key FROM skeleton_deploy.node_admitted WHERE node_id = %s AND removed_at IS NULL", (node_id,)
    )
    return str(row[0]) if row is not None else None


def admit(coordinator: Any, node_id: str, public_key: str, author: str) -> None:
    coordinator._execute(
        "INSERT INTO skeleton_deploy.node_admitted (node_id, public_key, admitted_by) VALUES (%s, %s, %s)"
        " ON CONFLICT (node_id) DO UPDATE SET public_key = excluded.public_key, admitted_at = now(),"
        " admitted_by = excluded.admitted_by, removed_at = NULL, sealed_key = '', sealed_credential = ''",
        (node_id, public_key, author[:64]),
    )


def readmit(coordinator: Any, node_id: str) -> None:
    """``cluster admit``: a forgotten candidate back; its public key is refreshed at its next beat."""
    if not coordinator.settings.candidate:
        raise AgentError("not_primary", 409)
    if admission(coordinator, node_id) != "removed":
        raise AgentError("node_not_found", 404)
    coordinator._execute(
        "UPDATE skeleton_deploy.node_admitted SET removed_at = NULL, admitted_at = now(), admitted_by = 'cli'"
        " WHERE node_id = %s",
        (node_id,),
    )


def remove(coordinator: Any, node_id: str) -> None:
    """Forget in ``replicated``: the row stays as a tombstone, without anything sealed to the node."""
    coordinator._execute(
        "INSERT INTO skeleton_deploy.node_admitted (node_id, public_key, removed_at) VALUES (%s, '', now())"
        " ON CONFLICT (node_id) DO UPDATE SET removed_at = now(), sealed_key = '', sealed_credential = ''",
        (node_id,),
    )
    coordinator._execute(
        "UPDATE skeleton_deploy.node_join SET state = 'cancelled', sealed = '', changed_at = now(),"  # noqa: S608 - a constant
        f" error = {TAKEN} WHERE node_id = %s AND state = ANY(%s)",
        (node_id, list(ACTIVE_STATES)),
    )


def forget(coordinator: Any, node_id: str) -> None:
    """Off the list; in ``replicated`` also off the admitted ones, before the row that shows it goes."""
    if getattr(coordinator, "copy", None) is not None:
        primary = coordinator.primary()
        if primary and primary["node_id"] == node_id:
            raise AgentError("cannot_forget_primary", 409)
        remove(coordinator, node_id)
    coordinator.forget(node_id)


def admitted_nodes(coordinator: Any) -> dict[str, str]:
    rows = coordinator.query_all(
        "SELECT node_id, public_key FROM skeleton_deploy.node_admitted WHERE removed_at IS NULL ORDER BY node_id"
    )
    return {str(node_id): str(public_key) for node_id, public_key in rows}


def may_serve(service: Any) -> bool:
    """Before each heartbeat of a node in ``replicated``: whether it still belongs to the instance."""
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or coordinator.copy is None:
        return True
    node_id = coordinator.settings.node_id
    if not coordinator.settings.candidate:
        # Before revision 1 no follower can exist; and a database that does not answer says nothing.
        return admission(coordinator, node_id) == "admitted"
    public = sealing.node_public(private_dir(service.config))
    row = coordinator.query_one(
        "SELECT removed_at IS NULL, public_key FROM skeleton_deploy.node_admitted WHERE node_id = %s", (node_id,)
    )
    if row is None:
        admit(coordinator, node_id, public, "candidate")
    elif not row[0]:
        return False
    elif row[1] != public:  # A new private volume, or the return of a forgotten candidate.
        coordinator._execute(
            "UPDATE skeleton_deploy.node_admitted SET public_key = %s WHERE node_id = %s", (public, node_id)
        )
    return True


def leave(service: Any) -> None:
    """This node no longer belongs: its services stop; one that joined by the screen may ask to join again."""
    coordinator = service.coordinator
    if coordinator.is_primary:
        coordinator.release()
    if coordinator.problem != "node_not_admitted":
        instance_config._event("agent.node_not_admitted", service)
        coordinator.problem = "node_not_admitted"
    if not getattr(service, "left_instance", False):
        try:
            release: Path | None = Path(service.state()["release"])
        except AgentError:
            release = None  # Nothing installed yet: nothing serves.
        if release is not None:
            service.backend.drain(release, "node-removed")  # A failure is logged by the loop and tried again.
        service.left_instance = True
    if joined_state(private_dir(service.config)) is not None:
        mark_removed(private_dir(service.config))
        restart = getattr(service, "request_restart", None)
        if callable(restart):
            restart()  # The next start of this agent is the entry screen.


# --------------------------------------------------------------------------- the file of a joined node


def joined_state(directory: Path) -> JSON | None:
    """What this server received when it joined, or None when it never did or was removed."""
    from .storage import private_file

    path = Path(directory) / JOINED_FILE
    if not path.is_file():
        return None
    try:
        value = json.loads(private_file(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AgentError("node_join_state_unreadable", 503) from None
    return value if isinstance(value, dict) and value.get("state") == "joined" else None


def mark_removed(directory: Path) -> None:
    from .storage import atomic_json

    atomic_json(Path(directory) / JOINED_FILE, {"state": "removed"}, 0o600)


# --------------------------------------------------------------------------- the administrator's side


def _primary(service: Any) -> tuple[Any, Any]:
    copy = instance_config._copy(service)
    service.coordinator.assert_primary()
    return copy, service.coordinator


def _event(service: Any, event: str, node_id: str, **values: Any) -> None:
    instance_config._event(f"agent.node_join_{event}", service, node=node_id, **values)


def _actor(body: JSON) -> str:
    return str(body["actor_id"])[:64]


def issue(service: Any, body: JSON) -> JSON:
    """``POST /nodes/join/issue``: a code the web just made, known here only by selector and digest."""
    from .coordination import NODE_ID

    if set(body) != {"node_id", "selector", "digest", "actor_id"}:
        raise AgentError("unknown_fields")
    node_id, selector, value = body["node_id"], body["selector"], body["digest"]
    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
        raise AgentError("invalid_node_id")
    if (
        not isinstance(selector, str)
        or not joining.SELECTOR.fullmatch(selector)
        or not isinstance(value, str)
        or not joining.PROOF.fullmatch(value)
    ):
        raise AgentError("node_join_invalid")
    _, coordinator = _primary(service)
    settle(service)
    if not prepare.preparation(service)["ready"]:
        raise AgentError("node_preparation_incomplete", 409)
    with coordinator._lock:
        if admission(coordinator, node_id) == "admitted" or any(
            node["node_id"] == node_id for node in coordinator.nodes()
        ):
            raise AgentError("node_already_admitted", 409)
        states = [row[0] for row in coordinator.query_all(
            "SELECT state FROM skeleton_deploy.node_join WHERE node_id = %s AND state = ANY(%s)",
            (node_id, list(ACTIVE_STATES)),
        )]  # fmt: skip
        if set(states) & {"approved", "delivered"}:
            raise AgentError("node_join_running", 409)
        total = coordinator.query_one(
            "SELECT count(*) FROM skeleton_deploy.node_join WHERE state = ANY(%s) AND node_id <> %s",
            (list(ACTIVE_STATES), node_id),
        )
        if int(total[0]) >= MAX_ACTIVE:
            raise AgentError("node_join_limit", 409)
        coordinator.primary_execute(  # One code at a time for a name: the last one shown is the one that counts.
            "UPDATE skeleton_deploy.node_join SET state = 'cancelled', changed_at = now()"
            " WHERE node_id = %s AND state IN ('open', 'requested')",
            (node_id,),
        )
        cursor = coordinator.primary_execute(
            "INSERT INTO skeleton_deploy.node_join (selector, node_id, digest, state, created_by, expires_at, epoch)"
            " VALUES (%s, %s, %s, 'open', %s, now() + make_interval(secs => %s), %s) ON CONFLICT DO NOTHING",
            (selector, node_id, value, _actor(body), joining.CODE_TTL_S, coordinator.epoch),
        )
        if cursor.rowcount != 1:
            raise AgentError("node_join_selector_taken", 409)  # The web makes another code and asks again.
    _event(service, "issued", node_id, actor_id=_actor(body))
    return {"selector": selector, "node_id": node_id, "expires_in": joining.CODE_TTL_S}


COLUMNS = (
    "selector", "node_id", "digest", "state", "errors", "public_key", "agent_version", "sealed", "stage", "error",
    "decided_by", "created_at", "expires_at", "changed_at", "expired", "fetched",
)  # fmt: skip
SELECT = (
    "SELECT selector, node_id, digest, state, errors, public_key, agent_version, sealed, stage, error, decided_by,"
    " created_at, expires_at, changed_at, expires_at <= now(), fetched_at IS NOT NULL FROM skeleton_deploy.node_join"
)


def _row(values: Any) -> JSON:
    return dict(zip(COLUMNS, values, strict=True))


def _fingerprint(row: JSON) -> str | None:
    return joining.fingerprint(row["selector"], sealing.public_bytes(row["public_key"])) if row["public_key"] else None


def _reported(coordinator: Any) -> set[str]:
    return {node["node_id"] for node in coordinator.nodes()}


def _cancellable(row: JSON, reported: set[str]) -> bool:
    """Until the node speaks for itself: a delivery whose confirmation was lost has nobody else to end it."""
    return row["state"] in OPEN_STATES or (row["state"] == "delivered" and row["node_id"] not in reported)


def listing(service: Any) -> JSON:
    """``GET /nodes/joins``: the inclusions in progress and the ones of the last day, never a digest or a package."""
    _, coordinator = _primary(service)
    settle(service)
    rows = coordinator.query_all(
        SELECT + " WHERE state = ANY(%s) OR changed_at > now() - make_interval(secs => %s) ORDER BY created_at DESC"
        " LIMIT 20",
        (list(ACTIVE_STATES), SHOWN_S),
    )
    reported = _reported(coordinator)
    return {
        "joins": [
            {
                "selector": row["selector"],
                "node_id": row["node_id"],
                "state": row["state"],
                "fingerprint": _fingerprint(row),
                "agent_version": row["agent_version"],
                "stage": row["stage"],
                "error": row["error"],
                "cancellable": _cancellable(row, reported),
                "created_at": row["created_at"].isoformat(),
                "expires_at": row["expires_at"].isoformat(),
                "changed_at": row["changed_at"].isoformat(),
            }
            for row in map(_row, rows)
        ]
    }


def _pending(coordinator: Any, selector: Any, *, delivered: bool = False) -> JSON:
    values = (
        coordinator.query_one(SELECT + " WHERE selector = %s", (selector,))
        if isinstance(selector, str) and joining.SELECTOR.fullmatch(selector)
        else None
    )
    row = _row(values) if values is not None else None
    if row is not None and delivered and row["state"] == "delivered" and _cancellable(row, _reported(coordinator)):
        return row
    if row is None or row["state"] not in OPEN_STATES or row["expired"]:
        raise AgentError("node_join_ended", 409)
    return row


def approve(service: Any, body: JSON) -> JSON:
    """``POST /nodes/join/approve``: with the fingerprint the person compared; seals what the node receives."""
    if set(body) != {"selector", "fingerprint", "actor_id"}:
        raise AgentError("unknown_fields")
    copy, coordinator = _primary(service)
    with coordinator._lock:
        row = _pending(coordinator, body["selector"])
        if row["state"] != "requested" or not hmac.compare_digest(
            str(body["fingerprint"]).encode(), (_fingerprint(row) or "").encode()
        ):
            raise AgentError("node_join_changed", 409)
        if not prepare.preparation(service)["ready"]:
            raise AgentError("node_preparation_incomplete", 409)
        payload = json.dumps(package(service, copy, row["node_id"])).encode("utf-8")
        sealed = sealing.seal(sealing.public_bytes(row["public_key"]), payload, package_context(row["selector"]))
        coordinator.fenced_update(
            "UPDATE skeleton_deploy.node_join SET state = 'approved', sealed = %s, decided_by = %s, changed_at = now(),"
            " expires_at = now() + make_interval(secs => %s) WHERE selector = %s AND state = 'requested'",
            (sealed, _actor(body), joining.CODE_TTL_S, row["selector"]),
        )
    _event(service, "approved", row["node_id"], actor_id=_actor(body))
    return {"state": "approved", "node_id": row["node_id"]}


def cancel(service: Any, body: JSON) -> JSON:
    """``POST /nodes/join/cancel``: the code, the request, the approval, or a delivery nobody showed up for."""
    if set(body) != {"selector", "actor_id"}:
        raise AgentError("unknown_fields")
    _, coordinator = _primary(service)
    with coordinator._lock:
        row = _pending(coordinator, body["selector"], delivered=True)
        if row["state"] == "delivered":
            remove(coordinator, row["node_id"])
        coordinator.fenced_update(
            "UPDATE skeleton_deploy.node_join SET state = 'cancelled', sealed = '',"  # noqa: S608 - a constant
            f" decided_by = %s, changed_at = now(), error = {TAKEN} WHERE selector = %s",
            (_actor(body), row["selector"]),
        )
    _event(service, "cancelled", row["node_id"], actor_id=_actor(body))
    return {"state": "cancelled", "node_id": row["node_id"]}


def package(service: Any, copy: Any, node_id: str) -> JSON:
    """Everything the new node needs and nothing else: never the owner credential."""
    from .bootstrap import APP_VARIABLES

    coordinator, config = service.coordinator, service.config
    state = instance_config.pointers(coordinator)
    credential = prepare.stored_credential(service)
    if state is None or credential is None:
        raise AgentError("node_preparation_incomplete", 409)
    values, ca, _ = instance_config._revision(coordinator, state["applied"])
    runtime = instance_config.runtime_values(config)
    plain = copy.plain(values)
    publisher, key_file = next(iter(config["approved_publishers"].items()))
    source = next((item for item in config.get("catalogue_sources") or () if item.get("id") == "official"), None)
    return {
        "v": PACKAGE_VERSION,
        "node_id": node_id,
        "keys": [key.decode("ascii") for key in copy.keys()],
        "coordination_url": credential,
        "ca": ca,
        "features": {name: runtime.get(name, "") for name in APP_VARIABLES},
        "public_host": config.get("health_host") or "",
        "publisher": {
            "id": publisher,
            "key_pem": Path(key_file).read_text(encoding="ascii"),
            "source": (source or {}).get("github") or "none",
        },
        "revision": state["applied"],
        "settings": {key: [value, secret] for key, (value, secret) in values.items()},
        "files_marker": "" if plain.get("files_backend") == "s3" else prepare.write_marker(config) or "",
    }


# --------------------------------------------------------------------------- the new node's side


def _refused() -> AgentError:
    return AgentError("join_refused", 403)


def _proven(service: Any, coordinator: Any, selector: Any, proof: Any) -> JSON:
    """The inclusion a proof opens; every other case is the same refusal."""
    if (
        not isinstance(selector, str)
        or not joining.SELECTOR.fullmatch(selector)
        or not isinstance(proof, str)
        or not joining.PROOF.fullmatch(proof)
    ):
        raise _refused()
    values = coordinator.query_one(SELECT + " WHERE selector = %s", (selector,))
    row = _row(values) if values is not None else None
    if row is None or row["state"] not in ACTIVE_STATES or (row["expired"] and row["state"] in OPEN_STATES):
        raise _refused()
    if not hmac.compare_digest(joining.digest(proof), row["digest"]):
        if row["state"] in OPEN_STATES:
            coordinator.fenced_update(
                "UPDATE skeleton_deploy.node_join SET errors = errors + 1,"
                " state = CASE WHEN errors + 1 >= %s THEN 'cancelled' ELSE state END,"
                " sealed = CASE WHEN errors + 1 >= %s THEN '' ELSE sealed END,"
                " error = CASE WHEN errors + 1 < %s THEN error WHEN fetched_at IS NULL THEN 'node_join_attempts'"
                " ELSE 'node_join_taken' END,"
                " changed_at = now() WHERE selector = %s",
                (joining.MAX_ERRORS,) * 3 + (selector,),
            )
            _event(service, "refused", row["node_id"], errors=row["errors"] + 1)
        raise _refused()
    return row


def exchange(service: Any, body: JSON) -> JSON:
    """``POST /nodes/join/exchange``: one step of the new node, relayed by the web without interpreting it."""
    if not {"action", "selector", "proof"} <= set(body) <= {
        "action", "selector", "proof", "public_key", "agent_version", "stage", "error",
    }:  # fmt: skip
        raise _refused()
    action = body["action"]
    if action not in ACTIONS:
        raise _refused()
    _, coordinator = _primary(service)
    with coordinator._lock:
        row = _proven(service, coordinator, body["selector"], body["proof"])
        return STEPS[action](service, coordinator, row, body)


def _request(service: Any, coordinator: Any, row: JSON, body: JSON) -> JSON:
    try:
        sealing.public_bytes(body.get("public_key"))
    except AgentError:
        raise _refused() from None
    if row["state"] != "open":
        if row["state"] == "requested" and hmac.compare_digest(row["public_key"], body["public_key"]):
            return {"state": "requested"}  # The answer of the first attempt was lost.
        raise _refused()
    version = body.get("agent_version")
    version = (
        version if isinstance(version, str) and len(version) <= MAX_VERSION_CHARS and version.isprintable() else ""
    )
    coordinator.fenced_update(
        "UPDATE skeleton_deploy.node_join SET state = 'requested', public_key = %s, agent_version = %s,"
        " changed_at = now() WHERE selector = %s AND state = 'open'",
        (body["public_key"], version, row["selector"]),
    )
    _event(service, "requested", row["node_id"])
    return {"state": "requested"}


def _status(service: Any, coordinator: Any, row: JSON, body: JSON) -> JSON:
    if row["state"] == "open":
        raise _refused()
    if row["state"] != "approved":
        return {"state": row["state"]}
    if not row["fetched"]:
        # Written before the package goes out: whoever asked has everything the node receives from here on.
        coordinator.fenced_update(
            "UPDATE skeleton_deploy.node_join SET fetched_at = now() WHERE selector = %s", (row["selector"],)
        )
        _event(service, "fetched", row["node_id"])
    return {"state": "approved", "sealed": row["sealed"]}


def _confirm(service: Any, coordinator: Any, row: JSON, body: JSON) -> JSON:
    if row["state"] == "delivered":
        return {"state": "delivered"}
    if row["state"] != "approved":
        raise _refused()
    admit(coordinator, row["node_id"], row["public_key"], row["decided_by"])
    coordinator.fenced_update(
        "UPDATE skeleton_deploy.node_join SET state = 'delivered', sealed = '', stage = 'configuration',"
        " changed_at = now() WHERE selector = %s AND state = 'approved'",
        (row["selector"],),
    )
    _event(service, "delivered", row["node_id"])
    return {"state": "delivered"}


def _report(service: Any, coordinator: Any, row: JSON, body: JSON) -> JSON:
    """Before the delivery; afterwards the node speaks for itself, by its own row in the database.

    A node that never heard that its confirmation arrived gives up and says so: the admission goes back.
    """
    stage, error = body.get("stage"), body.get("error") or ""
    if stage not in joining.STAGES or (error and error not in joining.ERRORS):
        raise _refused()
    if row["state"] == "delivered" and error and row["node_id"] not in _reported(coordinator):
        remove(coordinator, row["node_id"])
    elif row["state"] != "approved":
        raise _refused()
    coordinator.fenced_update(
        "UPDATE skeleton_deploy.node_join SET stage = %s, error = %s, changed_at = now(),"
        " state = CASE WHEN %s THEN 'failed' ELSE state END, sealed = CASE WHEN %s THEN '' ELSE sealed END"
        " WHERE selector = %s",
        (stage, error, bool(error), bool(error), row["selector"]),
    )
    if error:
        _event(service, "failed", row["node_id"], stage=stage, error=error)
    return {"state": "failed" if error else "approved"}


STEPS = {"request": _request, "status": _status, "confirm": _confirm, "report": _report}


def settle(service: Any) -> None:
    """The primary's tick: ends what passed its time, erases its package and notices who arrived."""
    coordinator = service.coordinator
    ended = coordinator.query_all(
        "UPDATE skeleton_deploy.node_join SET state = 'expired', sealed = '',"  # noqa: S608 - a constant
        f" changed_at = now(), error = {TAKEN}"
        " WHERE state = ANY(%s) AND expires_at <= now() RETURNING node_id",
        (list(OPEN_STATES),),
    )
    for (node_id,) in ended:
        _event(service, "expired", node_id)
    waiting = coordinator.query_all(
        "SELECT selector, node_id, changed_at < now() - make_interval(secs => %s) FROM skeleton_deploy.node_join"
        " WHERE state = 'delivered'",
        (DELIVERED_S,),
    )
    if waiting:
        cluster = coordinator.cluster_release()
        nodes = {node["node_id"]: node for node in coordinator.nodes()}
        for selector, node_id, late in waiting:
            node = nodes.get(node_id)
            arrived = (
                node is not None
                and node["alive"]
                and cluster is not None
                and node["release"] == cluster["release"]
                and node["services"].get("web", {}).get("state") == "running"
            )
            if late and node is not None and node["alive"]:
                late = False  # It reports and still installs: its row says how that goes.
            if late and node is None:
                remove(coordinator, node_id)  # Nobody can forget a node that never showed up.
            if arrived or late:
                coordinator._execute(
                    "UPDATE skeleton_deploy.node_join SET state = %s, stage = 'release', error = %s, changed_at = now()"
                    " WHERE selector = %s",
                    ("joined" if arrived else "failed", "" if arrived else "node_join_silent", selector),
                )
                _event(service, "joined" if arrived else "failed", node_id)
    coordinator._execute(
        "DELETE FROM skeleton_deploy.node_join WHERE NOT (state = ANY(%s))"
        " AND changed_at < now() - make_interval(days => %s)",
        (list(ACTIVE_STATES), KEPT_DAYS),
    )


# --------------------------------------------------------------------------- the credential, after a change


def _credential_context(node_id: str) -> str:
    return f"skeleton-node-credential:{node_id}"


def share_credential(service: Any, url: str) -> None:
    """A changed password of ``skeleton_agent``, sealed to every admitted node but the candidates.

    The sessions of the followers are still open, so they read it; one that is down, or has not started for
    the first time yet, needs it too.
    """
    coordinator = service.coordinator
    candidates = {node["node_id"] for node in coordinator.nodes() if node["role"] != "follower"}
    for node_id, public_key in admitted_nodes(coordinator).items():
        if node_id not in candidates and public_key:
            sealed = sealing.seal(sealing.public_bytes(public_key), url.encode("utf-8"), _credential_context(node_id))
            coordinator._execute(
                "UPDATE skeleton_deploy.node_admitted SET sealed_credential = %s WHERE node_id = %s", (sealed, node_id)
            )
    coordinator.notice("rollout")


def recover_credential(directory: Path, state: JSON, password: str) -> JSON:
    """The joined node whose password no longer opens the database: the one typed on this server, if it does.

    ``SKELETON_AGENT_DB_PASSWORD``, for a server that was down while the password changed (#1531). It is
    only tried when the kept one is refused, so leaving the variable there later does no harm.
    """
    from urllib.parse import quote, urlsplit, urlunsplit

    from .storage import atomic_json

    try:
        prepare.check_credential(state["coordination_url"])
        return state
    except AgentError:
        parts = urlsplit(state["coordination_url"])
        user, address = parts.netloc.rsplit("@", 1)[0].split(":", 1)[0], parts.netloc.rsplit("@", 1)[-1]
        url = urlunsplit(parts._replace(netloc=f"{user}:{quote(password, safe='')}@{address}"))
    try:
        prepare.check_credential(url)
    except AgentError:
        return state  # The database is away, or this one is wrong as well: the agent keeps trying and says so.
    state = {**state, "coordination_url": url}
    atomic_json(Path(directory) / JOINED_FILE, state, 0o600)
    return state


def take_credential(service: Any) -> None:
    """A joined follower keeps the new URL and restarts to connect with it."""
    coordinator = service.coordinator
    if coordinator.copy is None or coordinator.settings.candidate:
        return
    directory = private_dir(service.config)
    row = coordinator.query_one(
        "SELECT sealed_credential FROM skeleton_deploy.node_admitted WHERE node_id = %s AND removed_at IS NULL",
        (coordinator.settings.node_id,),
    )
    state = joined_state(directory) if row is not None and row[0] else None
    if state is None:
        return
    context = _credential_context(coordinator.settings.node_id)
    url = sealing.unseal(sealing.node_private(directory), row[0], context).decode("utf-8")
    if url == state["coordination_url"]:
        return
    prepare.check_credential(url)
    from .storage import atomic_json

    atomic_json(directory / JOINED_FILE, {**state, "coordination_url": url}, 0o600)
    instance_config._event("agent.node_credential_changed", service)
    restart = getattr(service, "request_restart", None)
    if callable(restart):
        restart()
