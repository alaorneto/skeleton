"""Unix-socket control transport. No deployment commands or owner credentials in web."""

import http.client
import json
import re
import socket
from pathlib import Path
from uuid import UUID


class AgentError(ValueError):
    def __init__(self, code, status=None, details=()):
        self.code = code
        self.status = status
        self.details = tuple(details)
        super().__init__(code)


_DETAIL_FIELDS = (
    "code",
    "component",
    "dependency",
    "required",
    "found",
    # A divergent catalogue digest (#1139): the release, both digests and the source.
    "version",
    "publisher",
    "expected_digest",
    "found_digest",
    "source_id",
    # A deployment protocol the agent does not run (#1145): the release's and the agent's.
    "required_protocol",
    "supported",
    # The run whose command logs explain the failure (#1232): read with ``operation_logs``.
    "log_id",
    # Why an agent build failed (#1236): a closed vocabulary, never the command's text.
    "cause",
    # What the instance lacks (#1542, #1546): the setting, what would do, and how the agent sees it.
    "setting",
    "suggested",
    "kind",
    "level",
    "state",
)
_CAUSE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_LOG_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
# Longer sentences (#1545, #1546): the reason an app gives, the text and the hint of a check.
_TEXT_FIELDS = ("reason", "message", "hint")
MAX_DETAIL_TEXT = 600
_SUGGESTION_FIELDS = ("source_id", "component_id", "version", "digest")


def _bounded_text(value, maximum=200):
    return value if isinstance(value, str) and 0 < len(value) <= maximum and value.isprintable() else None


_NODE_FIELDS = (
    "node_id",
    "role",
    "release",
    "generation",
    "phase",
    "heartbeat_age_s",
    "agent_version",
    "agent_protocol",  # The deployment protocol the node's agent runs (#1145).
    "alive",
    "config_revision",  # The revision of the node's copy of the configuration (#1528).
)
# A closed code and the 64-hex digest of the agent target it refers to (#937); anything else is dropped.
PROBLEM_CODE = re.compile(r"[a-z0-9_]{1,64}")
DIGEST = re.compile(r"[0-9a-f]{64}")
# The steps of a rotation of the master key across the nodes (#1531).
ROTATION_STEPS = ("distribute", "reencrypt", "retire")
_PRIMARY_FIELDS = ("node_id", "epoch", "renewed_age_s")
# The services of a node and their states (#933, #939): any other key or state is dropped.
SERVICE_NAMES = ("web", "worker", "scheduler")
SERVICE_STATES = frozenset({"running", "stopped", "waiting", "failed"})
RELEASE_NAME = re.compile(r"[A-Za-z0-9._-]{1,120}")


def _closed(raw, fields):
    """Only the named fields, and only text, numbers or booleans of a bounded size (#684)."""
    result = {}
    for key in fields:
        value = raw.get(key)
        if isinstance(value, bool) or (isinstance(value, int | float) and not isinstance(value, bool)):
            result[key] = value
        elif _bounded_text(value, 120) is not None:
            result[key] = value
    return result


def sanitize_cluster(raw):
    """The closed shape of ``GET /cluster``: no path, URL or secret ever reaches the page."""
    if not isinstance(raw, dict) or raw.get("mode") != "cluster":
        return {"mode": "single"}
    primary = raw.get("primary")
    nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    clean_nodes = [_node(node) for node in nodes[:64] if isinstance(node, dict)]
    versions = {node.get("agent_version") for node in clean_nodes if node.get("alive") and node.get("agent_version")}
    return {
        "mode": "cluster",
        "agent_versions_differ": len(versions) > 1,
        "node_id": raw.get("node_id") if _bounded_text(raw.get("node_id"), 40) else "",
        "is_primary": raw.get("is_primary") is True,
        "primary": _closed(primary, _PRIMARY_FIELDS) if isinstance(primary, dict) else None,
        "nodes": clean_nodes,
        "problem": raw.get("problem") if _bounded_text(raw.get("problem"), 100) else None,
        # Each node has a copy of one configuration (#1528), changed on the page of any node.
        "replicated": raw.get("configuration") == "replicated",
        "agent_target": _target(raw.get("agent_target")),
        # When the agent's coordination loop built this answer (#1164); None before its first tick.
        "checked_at": raw.get("checked_at") if _bounded_text(raw.get("checked_at"), 40) else None,
    }


def _number(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def sanitize_instance_config(raw):
    """The closed shape of ``GET /instance/config`` (#1528): catalog keys, numbers, node names and codes."""
    from skeleton_protocol.instance.schema import CATALOG

    raw = raw if isinstance(raw, dict) else {}
    settings = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    pending = raw.get("pending") if isinstance(raw.get("pending"), list) else []
    result = {
        "revision": _number(raw.get("revision")),
        "applied": _number(raw.get("applied")),
        "pending": [key for key in pending if isinstance(key, str) and key in CATALOG],
        "settings": {
            key: None if CATALOG[key].secret else str(value)
            for key, value in settings.items()
            if key in CATALOG and (value is None or isinstance(value, str))
        },
        "failure": None,
        "applying": None,
        "rotation": raw.get("rotation") if raw.get("rotation") in ROTATION_STEPS else None,
        "rotation_waiting": [
            node
            for node in (raw.get("rotation_waiting") if isinstance(raw.get("rotation_waiting"), list) else [])[:64]
            if _bounded_text(node, 40)
        ],
        "rotated_at": _bounded_text(raw.get("rotated_at"), 40),
        "nodes": [
            {
                "node_id": node["node_id"],
                "revision": _number(node.get("revision")),
                "alive": node.get("alive") is True,
            }
            for node in (raw.get("nodes") if isinstance(raw.get("nodes"), list) else [])[:64]
            if isinstance(node, dict) and _bounded_text(node.get("node_id"), 40)
        ],
    }
    failure = raw.get("failure")
    if isinstance(failure, dict) and isinstance(failure.get("code"), str) and PROBLEM_CODE.fullmatch(failure["code"]):
        result["failure"] = {
            "revision": _number(failure.get("revision")),
            "node": _bounded_text(failure.get("node"), 40) or "",
            "code": failure["code"],
            "at": _bounded_text(failure.get("at"), 40),
        }
    applying = raw.get("applying")
    if isinstance(applying, dict):
        result["applying"] = {
            "revision": _number(applying.get("revision")),
            "node": _bounded_text(applying.get("node"), 40) or "",
        }
    return result


PREPARATION_ITEMS = ("mode", "database", "cache", "files", "agents", "key", "credential")
JOIN_STATES = ("open", "requested", "approved", "delivered", "joined", "failed", "cancelled", "expired")
_FINGERPRINT = re.compile(r"[0-9A-Z]{4}(-[0-9A-Z]{4}){2}")


def _code(value):
    return value if isinstance(value, str) and PROBLEM_CODE.fullmatch(value) else None


def sanitize_preparation(raw):
    """The closed shape of ``GET /nodes/preparation`` (#1529): known items and a code each, or None in order."""
    raw = raw if isinstance(raw, dict) else {}
    checks = [
        {"name": item["name"], "code": None if item.get("code") is None else _code(item["code"]) or "invalid_state"}
        for item in (raw.get("checks") if isinstance(raw.get("checks"), list) else [])
        if isinstance(item, dict) and item.get("name") in PREPARATION_ITEMS
    ]
    ready = raw.get("ready") is True and bool(checks) and all(item["code"] is None for item in checks)
    return {"ready": ready, "checks": checks}


def sanitize_joins(raw):
    """The closed shape of ``GET /nodes/joins`` (#1530): never a proof, a digest or a sealed package."""
    from skeleton_protocol.joining import SELECTOR, STAGES

    raw = raw if isinstance(raw, dict) else {}
    result = []
    for item in (raw.get("joins") if isinstance(raw.get("joins"), list) else [])[:20]:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("selector"), str)
            or not SELECTOR.fullmatch(item["selector"])
            or not _bounded_text(item.get("node_id"), 40)
            or item.get("state") not in JOIN_STATES
        ):
            continue
        fingerprint = item.get("fingerprint")
        result.append(
            {
                "selector": item["selector"],
                "node_id": item["node_id"],
                "state": item["state"],
                "fingerprint": fingerprint
                if isinstance(fingerprint, str) and _FINGERPRINT.fullmatch(fingerprint)
                else None,
                "agent_version": _bounded_text(item.get("agent_version"), 32) or "",
                "stage": item.get("stage") if item.get("stage") in STAGES else "",
                "error": _code(item.get("error")),
                "cancellable": item.get("cancellable") is True,
                **{name: _bounded_text(item.get(name), 40) for name in ("created_at", "expires_at", "changed_at")},
            }
        )
    return result


def _node(raw):
    node = _closed(raw, _NODE_FIELDS)
    if not isinstance(node.get("heartbeat_age_s"), int | float) or isinstance(node.get("heartbeat_age_s"), bool):
        node.pop("heartbeat_age_s", None)
    problem, target = raw.get("problem"), raw.get("problem_target")
    if isinstance(problem, str) and PROBLEM_CODE.fullmatch(problem):
        node["problem"] = problem
        if isinstance(target, str) and DIGEST.fullmatch(target):
            node["problem_target"] = target  # The agent target the problem refers to (#937).
    node["services"] = sanitize_services(raw.get("services"))
    return node


def sanitize_services(raw):
    """``{service: {"state", "release"}}`` of web, worker and scheduler only, states of a closed set."""
    result = {}
    for name in SERVICE_NAMES:
        item = raw.get(name) if isinstance(raw, dict) else None
        if isinstance(item, dict) and item.get("state") in SERVICE_STATES:
            release = item.get("release")
            result[name] = {
                "state": item["state"],
                "release": release if isinstance(release, str) and RELEASE_NAME.fullmatch(release) else "",
            }
    return result


def _target(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("release"), str) or not DIGEST.fullmatch(raw["release"]):
        return None
    version = raw.get("version")
    return {"release": raw["release"], "version": version if _bounded_text(version, 64) else ""}


def sanitize_details(raw):
    """Keep only the closed problem shape the agent emits; drop anything else."""
    if not isinstance(raw, list):
        return ()
    details = []
    for item in raw[:64]:
        if not isinstance(item, dict) or _bounded_text(item.get("code"), 100) is None:
            continue
        detail = {key: item[key] for key in _DETAIL_FIELDS if _bounded_text(item.get(key)) is not None}
        detail.update(
            {key: item[key] for key in _TEXT_FIELDS if _bounded_text(item.get(key), MAX_DETAIL_TEXT) is not None}
        )
        for key in ("expected_digest", "found_digest"):
            if key in detail and not DIGEST.fullmatch(detail[key]):
                del detail[key]
        if "log_id" in detail and not _LOG_ID.fullmatch(detail["log_id"]):
            del detail["log_id"]
        if "cause" in detail and not _CAUSE.fullmatch(detail["cause"]):
            del detail["cause"]
        if isinstance(item.get("overridable"), bool):
            detail["overridable"] = item["overridable"]
        if type(item.get("size")) is int and 0 <= item["size"] <= 2**40:
            detail["size"] = item["size"]
        path = item.get("path")
        if isinstance(path, list) and all(_bounded_text(step) for step in path[:32]):
            detail["path"] = path[:32]
        suggestions = []
        for suggestion in item.get("suggestions", [])[:8] if isinstance(item.get("suggestions"), list) else []:
            if isinstance(suggestion, dict) and all(_bounded_text(suggestion.get(key)) for key in _SUGGESTION_FIELDS):
                suggestions.append({key: suggestion[key] for key in _SUGGESTION_FIELDS})
        if suggestions:
            detail["suggestions"] = suggestions
        details.append(detail)
    return tuple(details)


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


# Deadlines per kind of call (#250, #921): reads of the agent journal are short, and nothing the
# web process asks waits more than WEB_TIMEOUT, so a web worker is never held for minutes. The
# long work runs in the agent anyway: a preview is prepared in a thread (#298), a cluster restart
# runs in the background (#682), and a fetched or uploaded package stays in the agent's store, so
# asking again after ``agent_busy`` finds it there.
STATUS_TIMEOUT = 10
SUBMIT_TIMEOUT = 30
WEB_TIMEOUT = 30


class AgentClient:
    def __init__(self, socket_path, token_file, *, timeout=WEB_TIMEOUT, max_upload_bytes=128 * 1024 * 1024):
        if (
            not socket_path
            or not token_file
            or not Path(socket_path).is_absolute()
            or not Path(token_file).is_absolute()
        ):
            raise AgentError("agent_not_configured")
        self.socket_path = str(socket_path)
        self.token_file = Path(token_file)
        self.timeout = timeout
        self.max_upload_bytes = max_upload_bytes

    def _request(self, method, path, body=None, *, upload=False, timeout=None):
        try:
            token = self.token_file.read_text().strip()
            if not token or len(token) < 32:
                raise AgentError("invalid_agent_token")
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if method == "POST":
                if upload:
                    headers["Content-Type"] = "application/octet-stream"
                    encoded = body
                else:
                    headers["Content-Type"] = "application/json"
                    encoded = json.dumps(body or {}, separators=(",", ":")).encode()
            else:
                encoded = None
            connection = UnixConnection(self.socket_path, min(self.timeout, timeout) if timeout else self.timeout)
            try:
                connection.request(method, path, body=encoded, headers=headers)
                response = connection.getresponse()
                payload = response.read(16 * 1024 * 1024 + 1)
                if len(payload) > 16 * 1024 * 1024:
                    raise AgentError("agent_response_too_large")
                result = json.loads(payload)
                if not isinstance(result, dict):
                    raise AgentError("invalid_agent_response")
                if response.status >= 400:
                    code = result.get("error", "agent_request_failed")
                    if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
                        code = "agent_request_failed"
                    raise AgentError(code, response.status, sanitize_details(result.get("details")))
                return result
            finally:
                connection.close()
        except AgentError:
            raise
        except TimeoutError:
            # The agent is still at it (#921): the web gives up waiting, the agent does not.
            raise AgentError("agent_busy") from None
        except (OSError, ValueError, http.client.HTTPException):
            raise AgentError("agent_unavailable") from None

    def upload(self, path_or_bytes):
        if isinstance(path_or_bytes, bytes):
            data = path_or_bytes
        else:
            path = Path(path_or_bytes)
            if not path.is_file() or path.stat().st_size > self.max_upload_bytes:
                raise AgentError("invalid_upload_size")
            data = path.read_bytes()
        if not data or len(data) > self.max_upload_bytes:
            raise AgentError("invalid_upload_size")
        return self._request("POST", "/uploads", data, upload=True, timeout=WEB_TIMEOUT)

    def inventory(self):
        return self._request("GET", "/inventory", timeout=STATUS_TIMEOUT)

    def preview(self, action, artifacts=None, app_ids=None):
        return self._request(
            "POST",
            "/preview",
            {"action": action, "artifacts": artifacts or [], "app_ids": app_ids or []},
            timeout=WEB_TIMEOUT,
        )

    def preview_set(self, **body):
        """A plan chosen from the catalogue (#1091): ``kind`` and identifiers only; the agent builds the set."""
        return self._request("POST", "/plan-set", body, timeout=WEB_TIMEOUT)

    def submit(self, plan_id, plan_digest, generation, operation_id, actor_id, request_id, mode=None):
        body = {
            "plan_id": str(plan_id),
            "plan_digest": plan_digest,
            "generation": generation,
            "operation_id": str(operation_id),
            "actor_id": str(actor_id),
            "request_id": str(request_id),
        }
        if mode is not None:
            body["mode"] = mode  # "window" forces the maintenance window on a rolling-eligible plan (#682).
        return self._request("POST", "/submit", body, timeout=SUBMIT_TIMEOUT)

    def operation(self, operation_id):
        try:
            operation_id = str(UUID(str(operation_id)))
        except (ValueError, TypeError):
            raise AgentError("invalid_uuid") from None
        return self._request("GET", f"/operations/{operation_id}", timeout=STATUS_TIMEOUT)

    def plan(self, plan_id):
        """State of a preview in preparation (#298): preparing, ready (with the plan) or failed."""
        try:
            plan_id = str(UUID(str(plan_id)))
        except (ValueError, TypeError):
            raise AgentError("invalid_uuid") from None
        return self._request("GET", f"/plans/{plan_id}", timeout=STATUS_TIMEOUT)

    def status_ticket(self, operation_id):
        return self._request(
            "POST", "/status-ticket", {"operation_id": str(UUID(str(operation_id)))}, timeout=STATUS_TIMEOUT
        )

    def check_updates(self):
        return self._request("POST", "/catalog/check", timeout=WEB_TIMEOUT)

    def start_update_check(self):
        """Start the consultation of the sources in the agent and return at once (#1163): ``{"check"}``."""
        return self._request("POST", "/catalog/check", {"background": True}, timeout=STATUS_TIMEOUT)

    def update_agent(self, digest, *, actor_id):
        """Ask the agent to replace itself with the agent of an uploaded release package (#497)."""
        return self._request(
            "POST", "/agent/update", {"release": digest, "actor_id": str(actor_id)}, timeout=SUBMIT_TIMEOUT
        )

    def sources(self):
        """Release sources (#499): ids, repositories and approved publisher ids, never keys or URLs."""
        return self._request("GET", "/sources", timeout=STATUS_TIMEOUT)

    def set_source(
        self,
        *,
        id,  # noqa: A002 - the source field
        github,
        publisher,
        channels,
        private,
        actor_id,
        token=None,
        remove_token=False,
    ):
        """Register or replace a source; ``token`` (#1043) goes once, write-only, and never comes back."""
        body = {
            "id": id,
            "github": github,
            "publisher": publisher,
            "channels": list(channels),
            "private": bool(private),
            "actor_id": str(actor_id),
        }
        if token:
            body["token"] = token
        if remove_token:
            body["remove_token"] = True
        return self._request("POST", "/sources/set", body, timeout=STATUS_TIMEOUT)

    def probe_source(self, source_id):
        """Whether the agent reads a source now, with its token (#1043): ``{id, state, error_code}``."""
        return self._request("POST", "/sources/probe", {"id": source_id}, timeout=WEB_TIMEOUT)

    def remove_source(self, source_id, *, actor_id):
        return self._request(
            "POST", "/sources/remove", {"id": source_id, "actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT
        )

    def cluster_forget(self, *, node_id, actor_id):
        """Take a node without a heartbeat off the cluster (#1239)."""
        body = {"node_id": str(node_id), "actor_id": str(actor_id)}
        return self._request("POST", "/cluster/forget", body, timeout=STATUS_TIMEOUT)

    def cluster_handover(self, *, node_id, actor_id):
        """Ask the idle primary to give its role to ``node_id`` (#1239)."""
        body = {"node_id": str(node_id), "actor_id": str(actor_id)}
        return self._request("POST", "/cluster/handover", body, timeout=STATUS_TIMEOUT)

    def agent_settings(self):
        """The agent's operational settings (#1238): ``{revision, settings: [{key, value, origin}], history}``."""
        return self._request("GET", "/settings", timeout=STATUS_TIMEOUT)

    def set_agent_setting(self, *, key, value, revision, actor_id):
        """Change one setting with the revision read (CAS); ``value=None`` gives the key back to the file."""
        body = {"key": key, "value": value, "revision": revision, "actor_id": str(actor_id)}
        return self._request("POST", "/settings/set", body, timeout=STATUS_TIMEOUT)

    def diagnostics(self):
        """The checks of this node (#1233): ``{"checked_at", "checks": [{check, code, severity, remedy, data}]}``."""
        return self._request("GET", "/diagnostics", timeout=WEB_TIMEOUT)

    def repairs(self):
        """The latest repairs (#1234): kind, who asked, when and the result code."""
        return self._request("GET", "/repairs", timeout=STATUS_TIMEOUT)

    def prune_listing(self):
        """What a prune would remove (#1234): names and sizes, never paths."""
        return self._request("GET", "/repairs/prune", timeout=WEB_TIMEOUT)

    def repair(self, kind, *, actor_id, plan_id=None):
        """Run one repair (#1234): ``prune``, ``cancel_preparation``, ``restart_services``, ``repair_release``."""
        routes = {
            "prune": "/repairs/prune",
            "cancel_preparation": "/repairs/cancel-preparation",
            "restart_services": "/repairs/restart-services",
            "repair_release": "/repairs/release",
        }
        body = {"actor_id": str(actor_id)}
        if kind == "cancel_preparation" and plan_id is not None:
            body["plan_id"] = str(UUID(str(plan_id)))
        return self._request("POST", routes[kind], body, timeout=WEB_TIMEOUT)

    def restore_sources(self, *, actor_id):
        """Bring back the last valid list of sources (#1235); ``managed_sources_valid`` if nothing is wrong."""
        return self._request("POST", "/sources/restore", {"actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT)

    def publishers(self):
        """Trusted publishers (#1042): ids, origins, fingerprints and history, never a key path."""
        return self._request("GET", "/publishers", timeout=STATUS_TIMEOUT)

    def add_publisher(self, *, id, public_key, fingerprint, actor_id):  # noqa: A002 - the publisher field
        body = {"id": id, "public_key": public_key, "fingerprint": fingerprint, "actor_id": str(actor_id)}
        return self._request("POST", "/publishers/add", body, timeout=STATUS_TIMEOUT)

    def remove_publisher(self, publisher_id, *, actor_id):
        return self._request(
            "POST", "/publishers/remove", {"id": publisher_id, "actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT
        )

    def restore_publishers(self, *, actor_id):
        """Bring back the last valid list of app publishers (#1235); refused while the list validates."""
        return self._request("POST", "/publishers/restore", {"actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT)

    def operation_logs(self, run_id, step=None):
        """The steps of a run with logs and the redacted tail of one (#1232): an operation, a plan or an agent build.

        ``step`` is ``"NN"``; without it, the last step. An agent from before #1232 answers ``not_found``.
        """
        run_id = str(UUID(str(run_id)))
        if step is not None and not re.fullmatch(r"\d{2}", str(step)):
            raise ValueError("Invalid log step.")
        path = f"/operations/{run_id}/logs" + (f"/{step}" if step is not None else "")
        return self._request("GET", path, timeout=STATUS_TIMEOUT)

    def update_status(self, *, timeout=STATUS_TIMEOUT):
        """Last check of the sources and the update paths, recalculated; the agent stays offline (#493)."""
        return self._request("GET", "/updates/status", timeout=timeout)

    def advice(self, *, timeout=STATUS_TIMEOUT):
        """What can be done about updates now (#1242); an older agent answers ``not_found``."""
        return self._request("GET", "/updates/advice", timeout=timeout)

    def cluster(self):
        """The cluster of agents (#678), sanitized: ``{"mode": "single"}`` on one node."""
        return sanitize_cluster(self._request("GET", "/cluster", timeout=5))

    def recover(self, operation_id, action, *, acknowledge_new_writes=False, external_restored=False):
        """The recovery of a failed operation, run by the daemon in a thread (#1005)."""
        body = {"operation_id": str(operation_id), "action": action}
        if acknowledge_new_writes:
            body["acknowledge_new_writes"] = True
        if external_restored:
            body["external_restored"] = True
        return self._request("POST", "/recover", body, timeout=SUBMIT_TIMEOUT)

    def journal(self):
        return self._request("GET", "/journal", timeout=STATUS_TIMEOUT)

    def prune(self, *, plan_days=7, backup_days=None, apply=False):
        body = {"plan_days": plan_days, "apply": bool(apply)}
        if backup_days is not None:
            body["backup_days"] = backup_days
        return self._request("POST", "/prune", body, timeout=WEB_TIMEOUT)

    def agent_rollback(self):
        return self._request("POST", "/agent/rollback", {}, timeout=WEB_TIMEOUT)

    def agent_restart(self):
        """Restart this node's agent (#1231); the new start reconciles and rolls back again."""
        return self._request("POST", "/agent/restart", {}, timeout=STATUS_TIMEOUT)

    def rescue_exchange(self, *, method, path, form=None, cookie="", secure=False):
        """One browser request of the rescue console (#1228): ``{status, headers, html}``, never interpreted."""
        body = {"method": method, "path": path, "form": form or {}, "cookie": cookie or "", "secure": bool(secure)}
        return self._request("POST", "/rescue/exchange", body, timeout=WEB_TIMEOUT)

    def rescue_ticket(self, operation_id, *, actor_id):
        """The console's cookie of who approved ``operation_id``: ``{name, value, path, max_age}``."""
        body = {"operation_id": str(UUID(str(operation_id))), "actor_id": str(actor_id)}
        return self._request("POST", "/rescue/ticket", body, timeout=STATUS_TIMEOUT)

    def rescue_codes(self):
        """The rescue codes still valid, without their values, and the console's last events."""
        return self._request("GET", "/rescue/codes", timeout=STATUS_TIMEOUT)

    def add_rescue_code(self, *, actor_id):
        """A new rescue code, in the answer this once: ``{id, code, created_at, expires_at}``."""
        return self._request("POST", "/rescue/codes/add", {"actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT)

    def revoke_rescue_code(self, code_id, *, actor_id):
        body = {"id": str(code_id), "actor_id": str(actor_id)}
        return self._request("POST", "/rescue/codes/revoke", body, timeout=STATUS_TIMEOUT)

    def revoke_rescue_sessions(self, *, actor_id):
        """End every session of the rescue console at once; the codes still unused keep working."""
        return self._request("POST", "/rescue/sessions/revoke", {"actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT)

    def instance_config(self, *, timeout=STATUS_TIMEOUT):
        """The configuration of a ``replicated`` instance (#1528), sanitized: never a secret's token."""
        return sanitize_instance_config(self._request("GET", "/instance/config", timeout=timeout))

    def set_instance_config(self, changes, *, expected_revision, actor_id):
        """A new revision; ``changes`` is ``{key: value or None}``, a secret already encrypted by this node."""
        body = {"changes": changes, "expected_revision": expected_revision, "actor_id": str(actor_id)}
        return self._request("POST", "/instance/config/set", body, timeout=STATUS_TIMEOUT)

    def discard_instance_config(self, *, expected_revision, actor_id):
        body = {"expected_revision": expected_revision, "actor_id": str(actor_id)}
        return self._request("POST", "/instance/config/discard", body, timeout=STATUS_TIMEOUT)

    def rotate_instance_key(self, *, actor_id):
        """Start the rotation of the master key on every node (#1531); ``instance_config`` says how it goes."""
        return self._request("POST", "/instance/key/rotate", {"actor_id": str(actor_id)}, timeout=STATUS_TIMEOUT)

    def node_preparation(self):
        """What the instance still needs to take another node (#1529): ``{ready, checks: [{name, code}]}``."""
        return sanitize_preparation(self._request("GET", "/nodes/preparation", timeout=STATUS_TIMEOUT))

    def set_node_credential(self, password, *, actor_id):
        """The password of ``skeleton_agent`` (#1529): goes once, write-only, and never comes back."""
        body = {"password": password, "actor_id": str(actor_id)}
        return self._request("POST", "/nodes/credential", body, timeout=WEB_TIMEOUT)

    def node_joins(self):
        """The inclusions in progress and of the last day (#1530), newest first."""
        return sanitize_joins(self._request("GET", "/nodes/joins", timeout=STATUS_TIMEOUT))

    def issue_node_join(self, *, node_id, selector, digest, actor_id):
        """Open an inclusion for a code this process made: the agent never sees the code."""
        body = {"node_id": node_id, "selector": selector, "digest": digest, "actor_id": str(actor_id)}
        return self._request("POST", "/nodes/join/issue", body, timeout=WEB_TIMEOUT)

    def approve_node_join(self, *, selector, fingerprint, actor_id):
        body = {"selector": selector, "fingerprint": fingerprint, "actor_id": str(actor_id)}
        return self._request("POST", "/nodes/join/approve", body, timeout=WEB_TIMEOUT)

    def cancel_node_join(self, *, selector, actor_id):
        body = {"selector": selector, "actor_id": str(actor_id)}
        return self._request("POST", "/nodes/join/cancel", body, timeout=STATUS_TIMEOUT)

    def node_join_exchange(self, body):
        """One step of a new server, relayed: the agent checks its proof and every field."""
        return self._request("POST", "/nodes/join/exchange", body, timeout=WEB_TIMEOUT)

    def cluster_restart(self, **revision):
        """Restart every node with the same release, one at a time (#682).

        In ``replicated`` (#1528), ``revision`` is the configuration the person saw and applies; ``None``
        keeps the one in use; without it the agent applies the latest.
        """
        if set(revision) - {"revision"}:
            raise TypeError("cluster_restart() takes only revision.")
        return self._request("POST", "/cluster/restart", revision, timeout=WEB_TIMEOUT)

    def fetch_release(self, component_id, version, source_id, *, accept_digest=None, actor_id=None):
        """Fetch one catalogue release; ``accept_digest`` only after the administrator accepted it (#1139)."""
        body = {"component_id": component_id, "version": version, "source_id": source_id}
        if accept_digest is not None:
            body.update(accept_digest=accept_digest, actor_id=str(actor_id))
        return self._request("POST", "/catalog/fetch", body, timeout=WEB_TIMEOUT)
