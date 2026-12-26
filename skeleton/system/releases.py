"""Platform control plane. Privileged deployment work belongs to the agent."""

import contextlib
import logging
import re
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.context import current_context

from .models import ComponentInstallation, DeploymentOperation


class DeploymentUnavailable(RuntimeError):
    pass


def require_platform(user):
    from skeleton.accounts.platform import require_platform_context

    require_platform_context(user)


def require_release_operator(user):
    """Release operations (#34): the platform administrator or the release operator."""
    from skeleton.accounts.platform import UPDATES_OPERATE, require_platform_context

    # The same guard as every platform service (#285), with the release operator's capability.
    require_platform_context(user, capability=UPDATES_OPERATE, message="Release operation required.")


def agent_client():
    from .deployment_client import AgentClient

    socket = getattr(settings, "SKELETON_AGENT_SOCKET", "")
    token = getattr(settings, "SKELETON_AGENT_TOKEN_FILE", "")
    if not socket or not token:
        raise DeploymentUnavailable("Deployment agent is not configured.")
    return AgentClient(socket, token)


PLAN_STATES = {"preparing", "ready", "failed"}


def plan_artifact(upload):
    """Digest to plan and the action to preselect for an upload or fetch result (#495).

    A release package is planned through the core package it carries: the agent kept both.
    """
    if upload.get("kind") == "release":
        return upload["core"]["digest"], "core_update"
    return upload["digest"], None


def update_agent(*, user, digest):
    """Ask the agent to replace itself from an uploaded release package (#497); identifiers only."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValidationError("Invalid release package digest.")
    ctx = current_context()
    result = agent_client().update_agent(digest, actor_id=user.pk)
    security_event(
        "deployment.agent_update_requested",
        request_id=ctx.request_id,
        source="deployment:agent-update",
        outcome=str(result.get("state", ""))[:40],
    )
    return result


DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def accept_catalogue_digest(*, user, component_id, version, source_id, found_digest):
    """Fetch a catalogue release whose bytes differ from the index, accepting ``found_digest`` (#1139).

    The agent verifies signature, publisher and identity again and goes on only if the bytes it
    downloads now have exactly this digest. The acceptance is recorded in the security log and in
    the agent (actor, digests) and announced to the update operators.
    """
    require_release_operator(user)
    identifiers = (component_id, version, source_id)
    if not all(isinstance(value, str) and 0 < len(value) <= 128 for value in identifiers):
        raise ValidationError("Invalid release selection.")
    if not isinstance(found_digest, str) or not DIGEST_PATTERN.fullmatch(found_digest):
        raise ValidationError("Invalid digest.")
    result = agent_client().fetch_release(
        component_id, version, source_id, accept_digest=found_digest, actor_id=user.pk
    )
    announce_digest_acceptance(component_id=component_id, version=version, digest=found_digest)
    return result


def announce_digest_acceptance(*, component_id, version, digest):
    """The security log entry and the platform alert of an accepted divergent digest (#1139)."""
    from skeleton.common.logging import security_event
    from skeleton.notifications.platform_alerts import update_digest_accepted

    security_event(
        "deployment.digest_override_accepted",
        request_id=current_context().request_id,
        source="deployment:digest-override",
        reason_code=component_id,
        outcome=digest,
    )
    update_digest_accepted(component=component_id, version=version, digest=digest)


UPSTREAM_REPOSITORY = "alaorneto/skeleton"
# Must stay equal to REPOSITORY in deployment_agent/github.py: the core never imports the agent.
GITHUB_REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9._-]{1,100}\Z")


def update_sources(*, user):
    """The release sources the agent consults (#499); identities only."""
    require_release_operator(user)
    return agent_client().sources()


def save_update_source(*, user, source_id, repository, publisher, channel, private, token=None, remove_token=False):
    """Register (or replace) a GitHub source; the agent validates it against the approved publishers.

    ``token`` (#1043) is the read token of a private source: handed to the agent once and kept only
    there; the log of security events says only that it changed, never the value.
    """
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(repository, str) or not GITHUB_REPOSITORY.fullmatch(repository):
        raise ValidationError("Invalid GitHub repository.")
    result = agent_client().set_source(
        id=source_id,
        github=repository,
        publisher=publisher,
        channels=[channel],
        private=private,
        actor_id=user.pk,
        token=token or None,
        remove_token=bool(remove_token),
    )
    if token:
        security_event("deployment.source_token_changed", reason_code=source_id, outcome="replaced")
    elif remove_token:
        security_event("deployment.source_token_changed", reason_code=source_id, outcome="removed")
    return result


def probe_update_source(*, user, source_id):
    """Read a source now, with its token, and say how it answered; never the token (#1043)."""
    require_release_operator(user)
    return agent_client().probe_source(source_id)


def remove_update_source(*, user, source_id):
    require_release_operator(user)
    return agent_client().remove_source(source_id, actor_id=user.pk)


LOG_STEP_NAME = re.compile(r"\d{2}-[a-z][a-z0-9_]{0,63}\Z")
MAX_LOG_TEXT = 128 * 1024  # The agent sends at most 64 KiB of a step; anything longer is cut here.


def operation_logs(*, user, run_id, step=None):
    """The steps of a run's command logs and the redacted tail of one (#1232); every read is logged.

    ``run_id`` is an operation, a plan or an agent build. The agent redacts the text before it
    leaves; the web only bounds the shape: ``{"steps": [{"name", "size"}], "redaction", "step"}``.
    """
    from skeleton.common.logging import security_event

    require_release_operator(user)
    run_id = str(UUID(str(run_id)))
    raw = agent_client().operation_logs(run_id, step)
    security_event("deployment.logs_read", target_sysid=run_id, reason_code=step or "last")
    raw = raw if isinstance(raw, dict) else {}
    steps = [
        {"name": row["name"], "size": row["size"] if type(row.get("size")) is int else None}
        for row in (raw.get("steps") or ())[:99]
        if isinstance(row, dict) and isinstance(row.get("name"), str) and LOG_STEP_NAME.fullmatch(row["name"])
    ]
    shown = raw.get("step") if isinstance(raw.get("step"), dict) else None
    if shown is not None and (
        not isinstance(shown.get("name"), str)
        or not LOG_STEP_NAME.fullmatch(shown["name"])
        or not isinstance(shown.get("text"), str)
    ):
        shown = None
    return {
        "id": run_id,
        "steps": steps,
        "redaction": "ok" if raw.get("redaction") == "ok" else "unavailable",
        "step": (
            {"name": shown["name"], "text": shown["text"][-MAX_LOG_TEXT:], "truncated": shown.get("truncated") is True}
            if shown is not None
            else None
        ),
    }


# Must stay equal to deployment_agent.diagnostics and deployment_agent.repair: the core never imports the agent.
DIAGNOSTIC_SEVERITIES = ("error", "warning", "ok")
REMEDIES = (
    "rescue_console",
    "prune",
    "repair_release",
    "cancel_preparation",
    "restart_services",
    "agent_update",
    "sources",
    "nodes",
    "retry",
    "upload_package",
    "infrastructure",
    "none",
)
REPAIR_KINDS = ("prune", "cancel_preparation", "restart_services", "repair_release")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,99}\Z")


def _numbers(value):
    if not isinstance(value, dict):
        return {}
    return {
        key: number
        for key, number in value.items()
        if isinstance(key, str) and _CODE.fullmatch(key) and type(number) is int
    }


def installation_diagnostics(*, user):
    """The agent's checks of this node (#1233), bounded to the closed shape: the problems first."""
    require_release_operator(user)
    raw = agent_client().diagnostics()
    rows = []
    for row in (raw.get("checks") if isinstance(raw, dict) else None) or ():
        if not isinstance(row, dict):
            continue
        check, code = row.get("check"), row.get("code")
        if not (isinstance(check, str) and _CODE.fullmatch(check) and isinstance(code, str) and _CODE.fullmatch(code)):
            continue
        if row.get("severity") not in DIAGNOSTIC_SEVERITIES or row.get("remedy") not in REMEDIES:
            continue
        rows.append(
            {
                "check": check,
                "code": code,
                "severity": row["severity"],
                "remedy": row["remedy"],
                "data": _numbers(row.get("data")),
            }
        )
    rows.sort(key=lambda row: DIAGNOSTIC_SEVERITIES.index(row["severity"]))
    checked = raw.get("checked_at") if isinstance(raw, dict) and isinstance(raw.get("checked_at"), str) else None
    return {"checked_at": checked, "checks": rows[:50]}


def repair_history(*, user):
    """The latest repairs (#1234): kind, who asked (a person id), when and the result code."""
    require_release_operator(user)
    raw = agent_client().repairs()
    rows = []
    for row in (raw.get("repairs") if isinstance(raw, dict) else None) or ():
        if not isinstance(row, dict) or row.get("kind") not in REPAIR_KINDS:
            continue
        result = row.get("result")
        if not (isinstance(result, str) and _CODE.fullmatch(result)):
            continue
        try:
            actor = str(UUID(str(row["actor_id"]))) if row.get("actor_id") else None
        except ValueError:
            actor = None
        at = row.get("at") if isinstance(row.get("at"), str) else None
        rows.append(
            {"kind": row["kind"], "actor_id": actor, "result": result, "at": at, "data": _numbers(row.get("data"))}
        )
    return rows[:50]


def prune_listing(*, user):
    """What a prune would remove (#1234): kind, name and size of each item, never a path."""
    require_release_operator(user)
    raw = agent_client().prune_listing()
    items = []
    for row in (raw.get("items") if isinstance(raw, dict) else None) or ():
        if not isinstance(row, dict) or row.get("kind") not in ("release", "plan", "backup"):
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name or "/" in name or len(name) > 80 or type(row.get("bytes")) is not int:
            continue
        items.append({"kind": row["kind"], "name": name, "bytes": row["bytes"]})
    return {"items": items[:500], "bytes": sum(item["bytes"] for item in items)}


def run_repair(*, user, kind, plan_id=None):
    """Ask the agent for one repair of #1234; each is logged here and recorded by the agent with who asked."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if kind not in REPAIR_KINDS:
        raise ValueError(kind)
    plan_id = str(UUID(str(plan_id))) if kind == "cancel_preparation" and plan_id else None
    result = agent_client().repair(kind, actor_id=user.pk, plan_id=plan_id)
    security_event("deployment.repair_requested", target_sysid=plan_id, reason_code=kind)
    return result


# Must stay equal to deployment_agent.settings.EDITABLE: the core never imports the agent.
AGENT_SETTING_KEYS = ("auto_rollback", "backup", "recovery_paths", "update_check_interval", "rehearsal_max_bytes")


def _setting_value(key, value):
    """A setting's value in the closed shape of its key, or ``_UNSET`` when the agent sent another."""
    if key == "auto_rollback":
        return value if isinstance(value, bool) else _UNSET
    if key in ("update_check_interval", "rehearsal_max_bytes"):
        return value if type(value) is int else _UNSET
    if key == "recovery_paths":
        if isinstance(value, list) and all(isinstance(item, str) and len(item) <= 4096 for item in value):
            return value[:16]
        return _UNSET
    if key == "backup" and isinstance(value, dict) and value.get("mode") in ("pg_dump", "external"):
        return {
            "mode": value["mode"],
            "restore_point": value.get("restore_point", True) is True,
            "acknowledge_continuous_backup": value.get("acknowledge_continuous_backup") is True,
        }
    return _UNSET


_UNSET = object()


def agent_settings(*, user):
    """The agent's operational settings (#1238): value in force, origin and the history of changes."""
    require_release_operator(user)
    raw = agent_client().agent_settings()
    raw = raw if isinstance(raw, dict) else {}
    rows = []
    for row in raw.get("settings") or ():
        if not isinstance(row, dict) or row.get("key") not in AGENT_SETTING_KEYS:
            continue
        value = _setting_value(row["key"], row.get("value"))
        if value is _UNSET or row.get("origin") not in ("screen", "file", "default"):
            continue
        rows.append({"key": row["key"], "value": value, "origin": row["origin"]})
    history = []
    for entry in raw.get("history") or ():
        if not isinstance(entry, dict) or entry.get("key") not in AGENT_SETTING_KEYS:
            continue
        try:
            actor = str(UUID(str(entry["actor_id"]))) if entry.get("actor_id") else None
        except ValueError:
            actor = None
        before, after = _setting_value(entry["key"], entry.get("from")), _setting_value(entry["key"], entry.get("to"))
        history.append(
            {
                "key": entry["key"],
                "from": None if before is _UNSET else before,
                "to": None if after is _UNSET else after,
                "actor_id": actor,
                "at": entry.get("at") if isinstance(entry.get("at"), str) else None,
            }
        )
    revision = raw.get("revision") if type(raw.get("revision")) is int else None
    return {"revision": revision, "settings": rows, "history": history[:50]}


def set_agent_setting(*, user, key, value, revision):
    """Change one setting with the revision read (CAS); ``None`` gives the key back to ``agent.json``."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if key not in AGENT_SETTING_KEYS or type(revision) is not int:
        raise ValueError(key)
    result = agent_client().set_agent_setting(key=key, value=value, revision=revision, actor_id=user.pk)
    security_event("deployment.setting_changed", reason_code=key)
    return result


# Must stay equal to NODE_ID and FORGET_AFTER_S in deployment_agent/coordination.py.
NODE_ID = re.compile(r"[a-z0-9-]{1,40}\Z")
FORGET_AFTER_S = 300


def forget_cluster_node(*, user, node_id):
    """Take a node without a heartbeat off the cluster (#1239); the agent checks the heartbeat again."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
        raise ValueError(node_id)
    result = agent_client().cluster_forget(node_id=node_id, actor_id=user.pk)
    security_event("deployment.cluster_node_forgotten", reason_code=node_id)
    return result


def hand_over_primary(*, user, node_id):
    """Ask the idle primary to give its role to ``node_id`` (#1239)."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
        raise ValueError(node_id)
    result = agent_client().cluster_handover(node_id=node_id, actor_id=user.pk)
    security_event("deployment.cluster_handover_requested", reason_code=node_id)
    return result


def restore_update_sources(*, user):
    """Bring back the last valid list of sources the agent kept (#1235); the agent refuses when nothing is wrong."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().restore_sources(actor_id=user.pk)
    security_event("deployment.sources_restored")
    return result


# Must stay equal to PUBLISHER_ID in deployment_agent/publishers.py: the core never imports the agent.
PUBLISHER_ID = re.compile(r"[a-z][a-z0-9._-]{1,63}\Z")
MAX_PUBLIC_KEY_BYTES = 4096


class PublicKeyRefused(ValidationError):
    """A key the page refuses before it reaches the agent; ``code`` is the agent's code for it."""


def public_key_fingerprint(text):
    """``(PEM, SHA-256 of the DER public key)`` of an Ed25519 public key, as the agent computes it (#1042).

    A private key is refused by name and never parsed, so it never reaches the agent or a log.
    """
    import hashlib

    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > MAX_PUBLIC_KEY_BYTES:
        raise PublicKeyRefused("Invalid public key.", code="invalid_publisher_key")
    if "PRIVATE KEY" in text.upper():
        raise PublicKeyRefused("Private key.", code="publisher_key_private")
    try:
        key = serialization.load_pem_public_key(text.strip().encode("ascii"))
    except (ValueError, TypeError, UnicodeError, UnsupportedAlgorithm):
        raise PublicKeyRefused("Invalid public key.", code="invalid_publisher_key") from None
    if not isinstance(key, Ed25519PublicKey):
        raise PublicKeyRefused("Not Ed25519.", code="publisher_key_not_ed25519")
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    pem = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return pem.decode("ascii"), hashlib.sha256(der).hexdigest()


def update_publishers(*, user):
    """The publishers the agent trusts (#1042): its file's and the app publishers registered here."""
    require_release_operator(user)
    return agent_client().publishers()


def add_update_publisher(*, user, publisher_id, public_key, fingerprint):
    """Register an app publisher with the fingerprint the administrator confirmed; the agent checks it again."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(publisher_id, str) or not PUBLISHER_ID.fullmatch(publisher_id):
        raise ValidationError("Invalid publisher id.")
    pem, computed = public_key_fingerprint(public_key)
    if fingerprint != computed:
        raise PublicKeyRefused("Fingerprint mismatch.", code="publisher_fingerprint_mismatch")
    result = agent_client().add_publisher(id=publisher_id, public_key=pem, fingerprint=computed, actor_id=user.pk)
    # The actor comes from the request context; never the key itself.
    security_event("deployment.publisher_added", reason_code=publisher_id, outcome=computed)
    return result


def remove_update_publisher(*, user, publisher_id):
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(publisher_id, str) or not PUBLISHER_ID.fullmatch(publisher_id):
        raise ValidationError("Invalid publisher id.")
    result = agent_client().remove_publisher(publisher_id, actor_id=user.pk)
    security_event("deployment.publisher_removed", reason_code=publisher_id)
    return result


def restore_update_publishers(*, user):
    """Bring back the last valid list of app publishers the agent kept (#1235)."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().restore_publishers(actor_id=user.pk)
    security_event("deployment.publishers_restored")
    return result


# The agent's rescue console (#1228, #1230): what the administrator reaches at /deployment-rescue/
# while an update keeps the site in maintenance. The agent keeps the codes and decides who enters;
# the platform only asks for a code (shown once), lists them without their values and revokes them.
RESCUE_COOKIE = "skeleton_rescue"
RESCUE_PATH = "/deployment-rescue/"
RESCUE_CODE_ID = re.compile(r"[0-9a-f]{8}\Z")
RESCUE_TICKET = re.compile(r"[A-Za-z0-9_-]{1,900}\.[A-Za-z0-9_-]{1,100}\Z")
RESCUE_TICKET_MAX_AGE = 24 * 3600


def rescue_codes(*, user):
    """The rescue codes still valid, never their values, and the console's last events."""
    require_release_operator(user)
    return agent_client().rescue_codes()


def add_rescue_code(*, user):
    """A new rescue code, in the answer this once; only its short id is ever logged."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().add_rescue_code(actor_id=user.pk)
    code_id = result.get("id") if isinstance(result, dict) else None
    if not isinstance(code_id, str) or not RESCUE_CODE_ID.fullmatch(code_id) or not isinstance(result.get("code"), str):
        raise DeploymentUnavailable("Invalid rescue code answer.")
    security_event("deployment.rescue_code_added", reason_code=code_id)
    return result


def revoke_rescue_code(*, user, code_id):
    from skeleton.common.logging import security_event

    require_release_operator(user)
    if not isinstance(code_id, str) or not RESCUE_CODE_ID.fullmatch(code_id):
        raise ValidationError("Invalid rescue code id.")
    result = agent_client().revoke_rescue_code(code_id, actor_id=user.pk)
    security_event("deployment.rescue_code_revoked", reason_code=code_id)
    return result


def revoke_rescue_sessions(*, user):
    """End every session of the rescue console at once (a session someone else may hold)."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().revoke_rescue_sessions(actor_id=user.pk)
    security_event("deployment.rescue_sessions_revoked")
    return result


def approver_rescue_ticket(*, user, operation_id):
    """The console's cookie for who has just approved ``operation_id`` (#1230), or None.

    Asked for with the approval, so the person who approved reaches the console without a code if
    the update leaves the site in maintenance. It is a convenience: an agent that does not offer
    the console, is down or answers anything unexpected only means no cookie, never a failed
    approval. The value goes to the browser and nowhere else: never to the session, a log or the database.
    """
    from skeleton.common.logging import security_event

    require_release_operator(user)
    try:
        ticket = agent_client().rescue_ticket(operation_id, actor_id=user.pk)
    except (ValueError, RuntimeError, OSError):
        return None
    if (
        not isinstance(ticket, dict)
        or ticket.get("name") != RESCUE_COOKIE
        or ticket.get("path") != RESCUE_PATH
        or not isinstance(ticket.get("value"), str)
        or not RESCUE_TICKET.fullmatch(ticket["value"])
        or type(ticket.get("max_age")) is not int
        or not 0 < ticket["max_age"] <= RESCUE_TICKET_MAX_AGE
    ):
        return None
    security_event("deployment.rescue_ticket_issued", target_sysid=str(operation_id))
    return {"value": ticket["value"], "max_age": ticket["max_age"]}


def restart_agent(*, user):
    """Restart this node's agent (#1231); accepted also while a failed update keeps the maintenance on."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().agent_restart()
    security_event("deployment.agent_restart_requested")
    return result


def rollback_agent(*, user):
    """Put this node's agent back on the version it had before its last update (#1231)."""
    from skeleton.common.logging import security_event

    require_release_operator(user)
    result = agent_client().agent_rollback()
    security_event("deployment.agent_rollback_requested")
    return result


NOTICE_CACHE_KEY = "skeleton:update-notice:agent"
NOTICE_INTERVAL = timedelta(minutes=5)  # The system.update_notice job (#1165).
NOTICE_TTL = 900  # seconds: three runs of the job, so one missed run never drops the notice.
NOTICE_FAILURE_TTL = 60


def _notice_from_status(status):
    paths = status.get("paths") if isinstance(status, dict) else None
    if not isinstance(paths, list):
        raise ValueError("Invalid agent update status.")
    core, apps = None, 0
    for path in paths:
        if not isinstance(path, dict) or not isinstance(path.get("steps"), list) or not path["steps"]:
            continue
        if path.get("component_id") == "django-skeleton":
            core = path.get("latest") if isinstance(path.get("latest"), str) else None
        else:
            apps += 1
    if core is None and not apps:
        return {"mode": None}
    checked = status.get("checked_at")
    return {"mode": "agent", "core": core, "apps": apps, "checked_at": checked if isinstance(checked, str) else None}


def _notice_key():
    """The notice of the running deployment generation (#739).

    Whoever reconciles an operation may not share this cache (the agent's ``sync_deployment_state``
    runs with the migration profile), so a new release must never depend on an invalidation to
    stop reading the previous release's notice.
    """
    generation = getattr(getattr(settings, "SKELETON_DEPLOYMENT_STATE", None), "generation", 0)
    return f"{NOTICE_CACHE_KEY}:{generation}"


def _running_versions():
    """``{component_id: version}`` of what this process runs: the core and the loaded apps."""
    from skeleton.versioning import core_version

    state = getattr(settings, "SKELETON_DEPLOYMENT_STATE", None)
    running = {
        item["manifest"]["app_id"]: item["manifest"]["version"]
        for item in getattr(state, "apps", ())
        if item.get("state") == "installed"
    }
    core = core_version()["version"]
    if core:
        running["django-skeleton"] = core
    return running


def _same_version(left, right):
    from packaging.version import InvalidVersion, Version

    from skeleton.versioning import normalize_version

    try:
        return Version(normalize_version(left)) == Version(normalize_version(right))
    except (InvalidVersion, TypeError, ValueError):
        return left == right


def _agent_sees_running(status):
    """Whether the agent evaluated the versions this process runs (#739).

    Between a switch of workers and the agent recording the new release (or on a node still
    rolling), the agent answers for the previous release: that answer is not cached as the notice.
    """
    running = _running_versions()
    for path in status["paths"]:
        if not isinstance(path, dict) or path.get("installed") is None:
            continue
        expected = running.get(path.get("component_id"))
        if expected is not None and not _same_version(path["installed"], expected):
            return False
    return True


def update_notice():
    """Summary of pending updates for the platform banner, or None (#501). Never raises.

    Only reads the cache (#1165): no page waits for the agent to draw its menu. The notice is
    written outside the request by the ``system.update_notice`` job and by the update panels,
    which read the agent anyway (:func:`remember_update_notice`).
    """
    from django.core.cache import cache

    if not getattr(settings, "SKELETON_AGENT_SOCKET", None):
        return _informative_notice(cache)
    try:
        cached = cache.get(_notice_key())
    except Exception:  # noqa: BLE001 - a cache outage means no notice, never a broken page
        return None
    if isinstance(cached, dict):
        return cached if cached.get("mode") else None
    return None


def remember_update_notice(status):
    """Keep the notice of an update status already read from the agent (#1165); never raises."""
    from django.core.cache import cache

    try:
        notice, ttl = _notice_from_status(status), NOTICE_TTL
        if not _agent_sees_running(status):
            notice, ttl = {"mode": None}, NOTICE_FAILURE_TTL  # The release is still settling.
    except Exception:  # noqa: BLE001 - an answer out of shape: no notice
        notice, ttl = {"mode": None}, NOTICE_FAILURE_TTL
    with contextlib.suppress(Exception):  # A cache outage only drops the hint.
        cache.set(_notice_key(), notice, ttl)
    return notice if notice.get("mode") else None


def refresh_update_notice():
    """Ask the agent and keep the notice (#1165): the ``system.update_notice`` job, never a page."""
    if not getattr(settings, "SKELETON_AGENT_SOCKET", None):
        return None
    try:
        status = agent_client().update_status()
    except Exception:  # noqa: BLE001 - agent down, slow or answering out of shape: no notice
        status = None
    return remember_update_notice(status)


def _informative_notice(cache):
    """Without agent (#502): the cached result of the system.update_check job, only informative."""
    from .jobs import GITHUB_NOTICE_KEY

    try:
        cached = cache.get(GITHUB_NOTICE_KEY)
    except Exception:  # noqa: BLE001 - no notice, never a broken page
        return None
    if not isinstance(cached, dict) or cached.get("newer") is not True:
        return None
    return {
        "mode": "informative",
        "core": cached.get("latest"),
        "url": cached.get("url"),
        "checked_at": cached.get("checked_at"),
    }


def invalidate_update_notice():
    from django.core.cache import cache

    with contextlib.suppress(Exception):  # The notice is only a hint.
        cache.delete(_notice_key())


def _plan_id(value):
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError):
        raise DeploymentUnavailable("Invalid agent preview response.") from None


def request_preview(*, user, action, artifacts=(), app_ids=()):
    """Ask the agent to prepare a plan (#298) and return its id; nothing is written to the database.

    Dependency problems still arrive synchronously, as AgentError with details.
    """
    require_release_operator(user)
    if action not in {"install", "update", "uninstall", "reinstall", "core_update"}:
        raise ValidationError("Unsupported deployment operation.")
    summary = agent_client().preview(action, artifacts=list(artifacts), app_ids=list(app_ids))
    if "state" not in summary:
        # An agent from before #298 answers with the whole plan: never guess.
        raise DeploymentUnavailable("Deployment agent is older than this core.")
    if summary["state"] not in PLAN_STATES:
        raise DeploymentUnavailable("Invalid agent preview response.")
    return _plan_id(summary.get("id"))


SET_KINDS = {
    "core_step": ("version", "source_id", "scope"),
    "app_install": ("component_id", "version", "source_id"),
    "apps_update_all": (),
    "suite_install": ("suite_id", "version", "source_id"),
    "suite_update": ("suite_id", "version", "source_id"),
    "suite_uninstall": ("suite_id",),
}
# Lists of app ids a suite plan may carry (#1140): optional members chosen, dropped members kept.
SET_LISTS = {"suite_install": ("optional",), "suite_update": ("optional", "keep")}
SET_SCOPES = ("required", "all")


def request_set_preview(*, user, kind, accept_digests=None, **fields):
    """Ask the agent for a plan chosen from the catalogue (#1091); the plan id.

    Only the kind and its identifiers go to the agent, which computes the set from its verified
    indexes and downloads the packages while it prepares the plan. ``accept_digests`` (#1139)
    names the divergent digests the administrator accepted: ``[{component_id, version, digest}]``.
    """
    require_release_operator(user)
    extra = {}
    if accept_digests:
        if not isinstance(accept_digests, list | tuple) or len(accept_digests) > 32:
            raise ValidationError("Invalid accepted digests.")
        for value in accept_digests:
            if (
                not isinstance(value, dict)
                or set(value) != {"component_id", "version", "digest"}
                or not all(isinstance(value[key], str) and 0 < len(value[key]) <= 128 for key in value)
                or not DIGEST_PATTERN.fullmatch(value["digest"])
            ):
                raise ValidationError("Invalid accepted digests.")
        extra = {"accept_digests": [dict(value) for value in accept_digests], "actor_id": str(user.pk)}
    names = SET_KINDS.get(kind)
    lists = SET_LISTS.get(kind, ())
    if names is None or not set(names) <= set(fields) <= {*names, *lists}:
        raise ValidationError("Unsupported plan selection.")
    if not all(isinstance(fields[name], str) and 0 < len(fields[name]) <= 128 for name in names):
        raise ValidationError("Invalid plan selection.")
    for name in lists:
        values = fields.get(name)
        if values is not None and (
            not isinstance(values, list | tuple)
            or len(values) > 64
            or not all(isinstance(value, str) and 0 < len(value) <= 128 for value in values)
        ):
            raise ValidationError("Invalid plan selection.")
        if values is not None:
            fields[name] = sorted(set(values))
    if "scope" in fields and fields["scope"] not in SET_SCOPES:
        raise ValidationError("Invalid plan selection.")
    summary = agent_client().preview_set(kind=kind, **fields, **extra)
    if summary.get("state") not in PLAN_STATES:
        raise DeploymentUnavailable("Invalid agent preview response.")
    plan_id = _plan_id(summary.get("id"))
    for value in extra.get("accept_digests", ()):
        announce_digest_acceptance(component_id=value["component_id"], version=value["version"], digest=value["digest"])
    return plan_id


def preview_status(*, user, plan_id):
    """``{id, state, ...}`` of a plan in the agent; read only."""
    require_release_operator(user)
    status = agent_client().plan(_plan_id(plan_id))
    if status.get("state") not in PLAN_STATES or status.get("id") != str(plan_id):
        raise DeploymentUnavailable("Invalid agent plan response.")
    return status


def record_preview(*, user, plan_id, expected_digest=None):
    """Mirror a ready plan as a DeploymentOperation in ``preview``; the same plan yields one row.

    ``expected_digest`` binds the record to the plan the person was shown (#1492): any other plan
    raises ``ConcurrentUpdate`` and nothing is recorded.
    """
    status = preview_status(user=user, plan_id=plan_id)
    if status["state"] != "ready":
        raise DeploymentUnavailable("The deployment plan is not ready.")
    plan = status.get("plan")
    if (
        not isinstance(plan, dict)
        or plan.get("id") != str(plan_id)
        or not isinstance(plan.get("generation"), int)
        or not isinstance(plan.get("digest"), str)
        or len(plan["digest"]) != 64
    ):
        raise DeploymentUnavailable("Invalid agent preview response.")
    action = plan.get("action")
    if action not in {"install", "update", "uninstall", "reinstall", "core_update"}:
        raise DeploymentUnavailable("Invalid agent preview response.")
    if expected_digest is not None and plan["digest"] != expected_digest:
        raise ConcurrentUpdate("The deployment plan is not the one that was shown.")
    existing = DeploymentOperation.objects.filter(plan_digest=plan["digest"]).first()
    if existing is not None:
        return existing
    operation = DeploymentOperation(
        operation=action,
        expected_generation=plan["generation"],
        plan_digest=plan["digest"],
        plan=plan,
    )
    operation.save()
    operation.replaced = _close_open_previews(operation)
    return operation


# A preview that will never run (#821): the operator discarded it, a newer plan for the same
# components replaced it, or the installation changed since it was prepared.
DISCARDED, SUPERSEDED, STALE = "discarded", "superseded", "stale"
CLOSED_PREVIEW_STATES = frozenset({DISCARDED, SUPERSEDED, STALE})


def plan_scope(plan):
    """The components a plan changes: those of the packages it was asked for, and the apps it removes.

    ``plan["components"]`` is the whole target inventory, so only the requested artifacts say
    what the plan is about. A core package counts as the core component.
    """
    if not isinstance(plan, dict):
        return frozenset()

    def items(name):
        value = plan.get(name)
        return value if isinstance(value, list) else ()

    artifacts = {value for value in items("artifacts") if isinstance(value, str)}
    scope = {
        component["component_id"]
        for component in items("components")
        if isinstance(component, dict)
        and isinstance(component.get("component_id"), str)
        and component.get("digest") in artifacts
    }
    if plan.get("action") == "core_update":
        scope.add("django-skeleton")
    scope.update(value for value in items("app_ids") if isinstance(value, str))
    return frozenset(scope)


def _close_preview(row, state):
    row.state = state
    row.stage = state
    row.save(update_fields={"state", "stage"})


def _close_open_previews(operation):
    """Close the open previews a newly recorded one makes useless; returns how many were replaced.

    Same components: replaced (``superseded``). Prepared at an older generation: the
    installation changed since, so the agent would refuse it anyway (``stale``).
    """
    scope = plan_scope(operation.plan)
    replaced = 0
    rows = DeploymentOperation.objects.select_for_update().filter(state="preview").exclude(pk=operation.pk)
    for row in rows.order_by("created_at"):
        if row.expected_generation < operation.expected_generation:
            _close_preview(row, STALE)
        elif scope & plan_scope(row.plan):
            _close_preview(row, SUPERSEDED)
            replaced += 1
    return replaced


def expire_previews(generation):
    """Mark ``stale`` every open preview prepared before ``generation`` (#821)."""
    rows = DeploymentOperation.objects.select_for_update().filter(state="preview", expected_generation__lt=generation)
    for row in rows.order_by("created_at"):
        _close_preview(row, STALE)


def preview_is_stale(row, generation):
    """Whether an open preview can no longer be approved: the installation changed since (#821)."""
    return row.state == "preview" and isinstance(generation, int) and generation != row.expected_generation


def discard_preview(*, user, operation_id, revision):
    """The operator drops a plan awaiting approval (#821); nothing was sent to the agent yet."""
    require_release_operator(user)
    row = DeploymentOperation.objects.select_for_update().get(pk=operation_id)
    if row.revision != revision:
        raise ConcurrentUpdate("Deployment preview changed.")
    if row.state != "preview":
        raise ConcurrentUpdate("Deployment preview has already been submitted or closed.")
    _close_preview(row, DISCARDED)
    return row


RECOVERY_ACTIONS = ("abort", "restore", "complete")
RECOVERABLE_STATES = ("failed", "interrupted")


def request_recovery(*, user, operation_id, revision, action, acknowledge_new_writes=False):
    """The operator asks the agent to recover a failed operation (#1005), as weighty as an approval.

    The agent checks it at once and runs it in a thread; the row records who asked for which
    recovery (``stage = recovery_requested``, audited), and the page follows the journal after that.
    A refusal of the agent raises before anything is written.
    """
    require_release_operator(user)
    if action not in RECOVERY_ACTIONS:
        raise ValueError("invalid_recovery_action")
    row = DeploymentOperation.objects.select_for_update().get(pk=operation_id)
    if row.revision != revision:
        raise ConcurrentUpdate("Deployment operation changed.")
    if row.state not in RECOVERABLE_STATES:
        raise ConcurrentUpdate("Deployment operation is not waiting for a recovery.")
    agent_client().recover(str(row.pk), action, acknowledge_new_writes=bool(acknowledge_new_writes))
    row.stage = "recovery_requested"
    row.save(update_fields={"stage"})
    return row


def confirm_operation(*, user, operation_id, revision, force_window=False):
    require_release_operator(user)
    operation = DeploymentOperation.objects.select_for_update().get(pk=operation_id)
    if operation.revision != revision:
        raise ConcurrentUpdate("Deployment preview changed.")
    if operation.state != "preview":
        raise ConcurrentUpdate("Deployment preview has already been submitted.")
    inventory = agent_client().inventory()
    if inventory["generation"] != operation.expected_generation:
        raise ConcurrentUpdate("Deployment generation changed; create a new preview.")
    ctx = current_context()
    values = dict(
        plan_id=operation.plan["id"],
        plan_digest=operation.plan_digest,
        generation=operation.expected_generation,
        operation_id=str(operation.pk),
        actor_id=str(user.pk),
        request_id=str(ctx.request_id or uuid4()),
    )
    if force_window:
        values["mode"] = "window"  # A rolling-eligible plan run with the maintenance window anyway (#682).
    operation.state = "approved"
    operation.stage = "awaiting_agent"
    # Keep approval identity until the journal acknowledges delivery. HTTP retries
    # have their own audit IDs, but must resend this exact logical request.
    operation.result = {"submission": values}
    operation.save(update_fields={"state", "stage", "result"})
    _schedule_submission(user=user, values=values)
    return operation


SUBMISSION_STALE_AFTER = timedelta(minutes=2)  # Well above SUBMIT_TIMEOUT (#250).


def submission_can_retry(row, *, now=None):
    """Delivery failed, or it was approved and the delivery callback never reported back (#250)."""
    if row.state == "submission_failed":
        return True
    return (
        row.state == "approved"
        and row.stage == "awaiting_agent"
        and (now or timezone.now()) - row.updated_at >= SUBMISSION_STALE_AFTER
    )


def _schedule_submission(*, user, values):
    values = deepcopy(values)
    request_id = current_context().request_id

    def submit():
        # Values are materialized; never inherit a tenant query after commit.
        try:
            status = agent_client().submit(**values)
            from skeleton.tenancy.context import request_context

            with request_context(actor=user, request_id=request_id, source="deployment:submit"):
                row = DeploymentOperation.objects.select_for_update().get(pk=values["operation_id"])
                reconcile_operation(row, status)
        except Exception as exc:  # noqa: BLE001 - on_commit boundary: any failure must be recorded as submission_failed
            from skeleton.common.logging import security_event
            from skeleton.tenancy.context import request_context

            code = submission_error_code(exc)

            # Identifiers only (#250): never the plan, the result or the agent token.
            security_event(
                "deployment.submission_failed",
                level=logging.ERROR,
                request_id=request_id,
                source="deployment:submit",
                exc_info=True,
                model_label="sk_system.deploymentoperation",
                target_sysid=values["operation_id"],
                error_class=type(exc).__name__,
                reason_code=code,
                outcome="submission_failed",
            )
            with request_context(actor=user, request_id=request_id, source="deployment:submit"):
                row = DeploymentOperation.objects.select_for_update().get(pk=values["operation_id"])
                if row.state == "approved":
                    row.state = "submission_failed"
                    row.stage = "awaiting_agent"
                    row.error_code = code
                    row.save(update_fields={"state", "stage", "error_code"})

    transaction.on_commit(submit)


def submission_error_code(exc):
    """What a refused delivery records (#1338): the agent's own code, else the exception's class.

    The agent answers a refusal with a code of its closed vocabulary (``recovery_or_operation_pending``,
    ``stale_approval``...), checked by the client; that code, never a message, is what the operator
    and the support need to know why the operation never started.
    """
    from skeleton.system.deployment_client import AgentError

    code = exc.code if isinstance(exc, AgentError) else None
    if isinstance(code, str) and code and code.replace("_", "").isalnum():
        return code[:100]
    return type(exc).__name__[:100]


def retry_submission(*, user, operation_id, revision):
    """Explicit retry of delivery only; the agent UUID remains idempotent."""
    require_release_operator(user)
    row = DeploymentOperation.objects.select_for_update().get(pk=operation_id)
    if row.revision != revision or not submission_can_retry(row):
        raise ConcurrentUpdate("Deployment submission changed.")
    values = row.result.get("submission") if isinstance(row.result, dict) else None
    expected = {
        "plan_id": row.plan["id"],
        "plan_digest": row.plan_digest,
        "generation": row.expected_generation,
        "operation_id": str(row.pk),
    }
    allowed = {*expected, "actor_id", "request_id"}
    extra = set(values) - allowed if isinstance(values, dict) else set()
    if (
        not isinstance(values, dict)
        or not allowed <= set(values)
        or not (not extra or (extra == {"mode"} and values.get("mode") == "window"))
        or any(values.get(name) != value for name, value in expected.items())
    ):
        raise DeploymentUnavailable("Original approval is unavailable; reconcile the agent journal.")
    try:
        UUID(values["actor_id"])
        UUID(values["request_id"])
    except (ValueError, TypeError, AttributeError):
        raise DeploymentUnavailable("Invalid original approval identity.") from None
    # Delivery is not a fresh approval: the agent checks the original generation
    # for a new operation and returns an existing UUID before checking live state.
    row.state = "approved"
    row.stage = "awaiting_agent"
    row.error_code = ""
    row.save(update_fields={"state", "stage", "error_code"})
    _schedule_submission(user=user, values=values)
    return row


def reconcile_operation(row, status):
    try:
        operation_id = UUID(str(status["id"]))
        state = status["state"]
        stage = status["stage"]
        if (
            state not in {"queued", "running", "succeeded", "failed", "interrupted", "restored", "cancelled"}
            or not isinstance(stage, str)
            or not 0 < len(stage) <= 64
            or type(status["generation"]) is not int
            or status["generation"] < 0
            or type(status["expected_generation"]) is not int
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise DeploymentUnavailable("Invalid agent operation response.") from None
    if (
        operation_id != row.pk
        or status["expected_generation"] != row.expected_generation
        or status.get("plan_digest") != row.plan_digest
        or status.get("operation") != row.operation
        or status.get("action") != row.operation
        or "plan" in status
        and status["plan"] != row.plan
    ):
        raise DeploymentUnavailable("Agent operation approval mismatch.")
    if state == "succeeded" and row.state != "succeeded":
        invalidate_update_notice()  # The installed versions changed: recompute the banner (#501).
        expire_previews(status["generation"])  # The plans prepared before can no longer run (#821).
    result = deepcopy(status)
    # Status tickets are short-lived credentials, not durable operation evidence.
    result.pop("status_url", None)
    changes = set()
    values = {
        "state": status["state"],
        "stage": status.get("stage", status["state"]),
        "error_code": str(status.get("error") or "")[:100],
        "result": result,
    }
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
            changes.add(name)
    if changes:
        row.save(update_fields=changes)
    return row


def _close_new_app(app_label, *, using="default"):
    """A newly installed app starts ``selected`` with no grant: installing makes nothing available (#22)."""
    from .models import AppAvailability

    if not AppAvailability.all_objects.using(using).filter(app_label=app_label).exists():
        AppAvailability(
            app_label=app_label, mode=AppAvailability.Mode.SELECTED, upgrade_state=AppAvailability.UPGRADE_DONE
        ).save(using=using)
        return True
    return False


def synchronize_inventory(inventory, *, using="default"):
    generation = inventory["generation"]
    components = []
    core = inventory.get("core")
    if core:
        components.append({**core, "component_id": core.get("component_id", "django-skeleton"), "kind": "core"})
    for entry in inventory.get("apps", []):
        manifest = entry.get("manifest", entry)
        components.append(
            {
                **manifest,
                **{key: entry[key] for key in ("state", "digest", "activation_policy") if key in entry},
                "component_id": manifest.get("app_id", manifest.get("component_id")),
                "kind": "app",
                "suite_id": entry.get("suite_id") or "",
            }
        )
    # The suites installed as one unit (#1149): one row each, never an app of their own.
    suites = inventory.get("suites") or {}
    for suite_id, record in sorted(suites.items()):
        components.append(
            {
                "component_id": suite_id,
                "kind": "suite",
                "version": record["version"],
                "digest": record.get("digest", ""),
                "publisher": record.get("publisher", ""),
                "state": "installed",
            }
        )
    for row in ComponentInstallation.objects.using(using).filter(kind="suite").exclude(state="removed"):
        if row.component_id not in suites:
            row.state = "removed"
            row.generation = generation
            row.save(using=using, update_fields={"state", "generation"})
    # The members each suite had before this inventory (#1142), to spread a change of composition.
    previous: dict[str, set[str]] = {}
    for row in ComponentInstallation.objects.using(using).filter(kind="app", state="installed").exclude(suite_id=""):
        previous.setdefault(row.suite_id, set()).add(row.app_label)
    fresh = set()
    for data in components:
        identifier = data["component_id"]
        if not identifier:
            raise DeploymentUnavailable("Agent component has no stable identity.")
        row = ComponentInstallation.objects.using(using).filter(component_id=identifier).first()
        values = {
            "kind": data["kind"],
            "app_label": data.get("app_label", ""),
            "package_name": data.get("package_name", ""),
            "version": data["version"],
            "digest": data.get("digest", ""),
            "publisher": data.get("publisher", ""),
            "generation": generation,
            "suite_id": data.get("suite_id", ""),
            "state": data.get("state", "installed"),
            "inventory_reference": str(data.get("inventory_reference", data.get("digest", "")))[:200],
        }
        if row is None:
            ComponentInstallation(component_id=identifier, **values).save(using=using)
            if data["kind"] == "app" and values["app_label"] and values["state"] == "installed":
                if _close_new_app(values["app_label"], using=using):
                    fresh.add(values["app_label"])
        else:
            changes = {name for name, value in values.items() if getattr(row, name) != value}
            for name in changes:
                setattr(row, name, values[name])
            if changes:
                row.save(using=using, update_fields=changes)
    _consolidate_suites(components, fresh, using=using)
    _composition_changes(components, previous, generation)
    return components


def _composition_changes(components, previous, generation):
    """Enqueue ``system.suite_composition`` for each suite whose members changed (#1142).

    In the sync's own transaction: the job carries only the suite id and app labels, and spreads
    the change to the organizations whose packages cite the suite, one transaction each. One job
    with the whole lists, never one per part: the members that leave go dependents first, and an app
    withdrawn before the ones that need it would be refused and stay (#1549).
    """
    from skeleton.jobs.services import enqueue

    from .jobs import SUITE_COMPOSITION_JOB

    current: dict[str, set[str]] = {}
    for data in components:
        if (
            data["kind"] == "app"
            and data.get("suite_id")
            and data.get("app_label")
            and data.get("state") == "installed"
        ):
            current.setdefault(data["suite_id"], set()).add(data["app_label"])
    for suite_id in sorted(set(previous) | set(current)):
        entering = current.get(suite_id, set()) - previous.get(suite_id, set())
        leaving = previous.get(suite_id, set()) - current.get(suite_id, set())
        if entering or leaving:
            enqueue(
                SUITE_COMPOSITION_JOB,
                payload={
                    "suite_id": suite_id,
                    "entering": " ".join(sorted(entering)),
                    "leaving": " ".join(sorted(leaving)),
                },
                idempotency_key=f"suite-composition:{suite_id}:{generation}"[:200],
            )


def _consolidate_suites(components, fresh, *, using):
    """The members of each installed suite share one availability, the most restrictive (#1150)."""
    from .suites import consolidate_availability

    members = {}
    for data in components:
        if (
            data["kind"] == "app"
            and data.get("suite_id")
            and data.get("app_label")
            and data.get("state") == "installed"
        ):
            members.setdefault(data["suite_id"], []).append(data["app_label"])
    for suite_id in sorted(members):
        consolidate_availability(sorted(members[suite_id]), fresh=fresh, using=using)
