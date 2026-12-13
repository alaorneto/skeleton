"""What the agent can check about this installation, and which action of the screen fixes it (#1233).

``GET /diagnostics`` runs a closed set of checks, each with its own short deadline, and answers only
codes and numbers::

    {"checked_at": ..., "checks": [{"check": "disk_space", "severity": "ok"|"warning"|"error",
                                    "code": "...", "remedy": "...", "data": {"free_mb": 1234}}]}

A check that raises or runs out of time becomes ``error`` with ``check_failed``; it never stops the
others. Texts live in the web (``updates_text.py``) and in the rescue console. Never a path, a
configuration value, a secret or a command's output: ``data`` holds integers only.

The remedies are a closed vocabulary shared with the error codes (#1240): ``rescue_console``,
``prune``, ``repair_release``, ``cancel_preparation``, ``restart_services``, ``agent_update``,
``sources``, ``nodes``, ``retry``, ``upload_package``, ``infrastructure`` and ``none``.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .storage import AgentError, load_json, now

if TYPE_CHECKING:
    from .service import DeploymentService

JSON = dict[str, Any]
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
SEVERITIES = ("ok", "warning", "error")
DEADLINE_S = 5.0
DATABASE_DEADLINE_S = 20.0  # Below the web's 30 s for the whole request.
MB = 1024 * 1024
LOW_SPACE_MB = 2048  # Below: a warning; below minimum_free_bytes: an error.
STUCK_PREPARATION_S = 15 * 60


def _result(code: str = "ok", severity: str = "ok", remedy: str = "none", **data: int) -> JSON:
    return {"code": code, "severity": severity, "remedy": remedy, "data": data}


# ----------------------------------------------------------------------------------- the checks


def disk_space(service: DeploymentService) -> JSON:
    """Free space where backups and releases go."""
    minimum = int(service.config.get("minimum_free_bytes", 512 * MB)) // MB
    free = min(
        shutil.disk_usage(service.config["storage_root"]).free,
        shutil.disk_usage(service.config["releases_root"]).free,
    )
    free_mb = free // MB
    if free_mb < minimum:
        return _result("low_disk_space", "error", "prune", free_mb=free_mb, minimum_mb=minimum)
    if free_mb < max(LOW_SPACE_MB, 2 * minimum):
        return _result("low_disk_space", "warning", "prune", free_mb=free_mb, minimum_mb=minimum)
    return _result(free_mb=free_mb)


def permissions(service: DeploymentService) -> JSON:
    """The agent's private directories and files: its own, and closed to others."""
    uid = os.geteuid() if hasattr(os, "geteuid") else None
    wrong = 0
    private = [Path(service.config["storage_root"])]
    files = [
        service.config.get(key)
        for key in ("runtime_env_file", "migration_env_file", "build_env_file", "backup_env_file")
    ]
    for path in private:
        info = path.stat()
        if stat.S_IMODE(info.st_mode) & 0o077 or (uid is not None and info.st_uid != uid):
            wrong += 1
    for value in files:
        if not value or not Path(value).exists():
            continue
        info = Path(value).stat()
        if stat.S_IMODE(info.st_mode) & 0o077 or (uid is not None and info.st_uid != uid):
            wrong += 1
    if wrong:
        return _result("private_files_exposed", "error", "infrastructure", count=wrong)
    return _result()


def active_pointer(service: DeploymentService) -> JSON:
    try:
        state = service.state()
    except AgentError:
        return _result("not_initialized", "warning", "none")
    if str(service.backend.active()) != state["release"]:
        return _result("active_pointer_conflict", "error", "rescue_console")
    return _result()


def release_drift(service: DeploymentService) -> JSON:
    """The last drift result of the active release (#1164); never hashes it here."""
    try:
        state = service.state()
    except AgentError:
        return _result()
    code, _checked = service.drift_snapshot(state)
    if code == "local_file_drift":
        return _result("local_file_drift", "error", "repair_release")
    if code == "active_pointer_conflict":
        return _result("active_pointer_conflict", "error", "rescue_console")
    return _result()


def maintenance(service: DeploymentService) -> JSON:
    """A maintenance marker with no operation that could still lift it."""
    marker = Path(service.config["maintenance_marker"])
    if not marker.exists():
        return _result()
    pending = [
        row
        for row in service.store.operations(limit=20)
        if row.get("state") in ("queued", "running", "failed", "interrupted")
    ]
    if pending:
        return _result("maintenance_on", "warning", "rescue_console", count=len(pending))
    return _result("maintenance_without_operation", "error", "rescue_console")


def quarantine(service: DeploymentService) -> JSON:
    """State files set aside lately (#1235): kept, never read again."""
    recent = service.store.recent_quarantine()
    if recent:
        return _result("state_quarantined", "warning", "none", count=len(recent))
    return _result()


def preparation(service: DeploymentService) -> JSON:
    """A plan still ``preparing`` long after it started: it holds every other preview."""
    oldest = None
    count = 0
    for _plan_id, record, mtime in service.store.plans():
        if not isinstance(record, dict) or record.get("state") != "preparing":
            continue
        count += 1
        try:
            started = datetime.fromisoformat(str(record.get("created_at"))).timestamp()
        except ValueError:
            started = mtime
        oldest = started if oldest is None else min(oldest, started)
    if oldest is None:
        return _result()
    age = int(time.time() - oldest)
    if age > STUCK_PREPARATION_S:
        return _result("preparation_stuck", "warning", "cancel_preparation", count=count, age_s=age)
    return _result("preparation_running", "ok", "none", count=count, age_s=age)


def services(service: DeploymentService) -> JSON:
    """The application services of this node, as their launchers last wrote (#939)."""
    from .coordination import read_services

    rows = read_services((service.config.get("service_control") or {}).get("state_root"))
    if not rows:
        return _result("services_unknown", "warning", "infrastructure")
    failed = sum(1 for row in rows.values() if row["state"] == "failed")
    stopped = sum(1 for row in rows.values() if row["state"] in ("stopped", "waiting"))
    marker = Path(service.config["maintenance_marker"]).exists()
    if failed:
        return _result("services_failed", "error", "restart_services", count=failed)
    if stopped and not marker:
        return _result("services_stopped", "warning", "restart_services", count=stopped)
    return _result(count=len(rows))


def database(service: DeploymentService) -> JSON:
    """The owner credential, the PostgreSQL client and the space for a backup (#1007), as a plan sees them."""
    if (service.config.get("cluster") or {}).get("role") == "follower":
        return _result("not_on_followers", "ok", "none")
    try:
        state = service.state()
    except AgentError:
        return _result()
    try:
        result = service.backend.database_checks(state["release"])
    except AgentError as error:
        remedy = "prune" if error.code == "insufficient_backup_space" else "infrastructure"
        return _result(error.code, "error", remedy)
    warnings = result.get("warnings") if isinstance(result, dict) else None
    if warnings:
        return _result(str(warnings[0]), "warning", "infrastructure")
    return _result()


def sources(service: DeploymentService) -> JSON:
    """The last consultation of the sources; never online here."""
    path = service.store.root / "catalogue-status.json"
    status = load_json(path) if path.exists() else {}
    rows = status.get("sources") if isinstance(status, dict) else None
    unavailable = sum(1 for row in rows or () if isinstance(row, dict) and row.get("state") == "unavailable")
    if unavailable:
        return _result("sources_unavailable", "warning", "sources", count=unavailable)
    return _result(count=len(rows or ()))


def agent(service: DeploymentService) -> JSON:
    """The node runs the image's agent after a version of the volume did not stay up (#1002, #1236)."""
    from . import selfupdate

    if selfupdate.entry_fallback(service.config) is not None:
        return _result("agent_fallback", "warning", "agent_update")
    if selfupdate.boot_error(service.config) is not None:
        return _result("agent_boot_error", "warning", "agent_update")
    return _result()


def environment(service: DeploymentService) -> JSON:
    """What the last start did with the container's variables (#1237)."""
    from .reconcile import last_reconcile

    value = last_reconcile(service.config)
    if value is None:
        return _result()
    if value["error"]:
        return _result("environment_refused", "error", "infrastructure")
    if value["kept"]:
        return _result("environment_kept", "warning", "none", count=len(value["kept"]))
    return _result()


def cluster(service: DeploymentService) -> JSON:
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None:
        return _result("single_node", "ok", "none")
    problem = getattr(coordinator, "problem", None)
    if problem:
        return _result("cluster_problem", "error", "nodes")
    return _result()


CHECKS: tuple[tuple[str, Callable[[DeploymentService], JSON], float], ...] = (
    ("disk_space", disk_space, DEADLINE_S),
    ("permissions", permissions, DEADLINE_S),
    ("active_pointer", active_pointer, DEADLINE_S),
    ("release_drift", release_drift, DEADLINE_S),
    ("maintenance", maintenance, DEADLINE_S),
    ("quarantine", quarantine, DEADLINE_S),
    ("preparation", preparation, DEADLINE_S),
    ("services", services, DEADLINE_S),
    ("database", database, DATABASE_DEADLINE_S),
    ("sources", sources, DEADLINE_S),
    ("agent", agent, DEADLINE_S),
    ("environment", environment, DEADLINE_S),
    ("cluster", cluster, DEADLINE_S),
)


# What the rescue console runs at each refresh: no database check, two seconds at most.
QUICK = tuple((name, check, 2.0) for name, check, _deadline in CHECKS if name != "database")


def _clean(name: str, value: Any) -> JSON:
    """Only the closed shape: identifiers and integer data."""
    if not isinstance(value, dict):
        raise TypeError("check result")
    code = value.get("code")
    severity = value.get("severity")
    remedy = value.get("remedy")
    if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
        raise TypeError("check code")
    if severity not in SEVERITIES or remedy not in REMEDIES:
        raise TypeError("check severity")
    data = {
        key: number
        for key, number in (value.get("data") or {}).items()
        if isinstance(key, str) and key.replace("_", "").isalnum() and type(number) is int
    }
    return {"check": name, "code": code, "severity": severity, "remedy": remedy, "data": data}


def run(service: DeploymentService, checks: Any = None) -> JSON:
    """Every check at once, each in its own thread with its deadline; the problems first."""
    started = time.monotonic()
    running = []
    for name, check, deadline in checks if checks is not None else CHECKS:
        box: dict[str, Any] = {}

        def target(check: Callable[..., JSON] = check, box: dict[str, Any] = box) -> None:
            try:
                box["value"] = check(service)
            except Exception as error:  # noqa: BLE001 - one failing check never hides the others
                box["error"] = error

        thread = threading.Thread(target=target, daemon=True, name=f"diagnostics-{name}")
        thread.start()
        running.append((name, thread, deadline, box))
    results = []
    for name, thread, deadline, box in running:
        thread.join(max(0.0, deadline - (time.monotonic() - started)))
        try:
            if thread.is_alive():
                raise TimeoutError
            if "error" in box:
                raise box["error"]
            results.append(_clean(name, box.get("value")))
        except Exception as error:  # noqa: BLE001
            if not isinstance(error, (TimeoutError, AgentError, OSError, TypeError, ValueError, KeyError)):
                from .storage import log_internal_error

                log_internal_error(error)
            results.append(
                {
                    "check": name,
                    "code": "check_timeout" if isinstance(error, TimeoutError) else "check_failed",
                    "severity": "error",
                    "remedy": "retry",
                    "data": {},
                }
            )
    order = {"error": 0, "warning": 1, "ok": 2}
    results.sort(key=lambda row: order[row["severity"]])
    return {"checked_at": now(), "checks": results}
