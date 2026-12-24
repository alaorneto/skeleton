"""Bounded Unix-socket HTTP control API and independent scoped read-only status UI."""

import hmac
import html
import json
import os
import secrets
import signal
import socket
import sys
import threading
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn, UnixStreamServer
from types import FrameType
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode, urlsplit

from .storage import (
    AgentError,
    artifact_id,
    atomic_bytes,
    canonical,
    identifier,
    log_internal_error,
    log_request,
    private_file,
)
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService


class StatusTickets:
    def __init__(self, service: "DeploymentService") -> None:
        self.service = service
        self.key_path = service.store.root / "status-signing.key"
        if not self.key_path.exists():
            atomic_bytes(self.key_path, secrets.token_bytes(32))
        self.key = private_file(self.key_path).read_bytes()
        self.epoch_path = service.store.root / "status-epoch"
        if not self.epoch_path.exists():
            atomic_bytes(self.epoch_path, b"0")

    def issue(self, operation_id: str) -> str | None:
        status = self.service.config.get("status_http")
        if not status:
            return None
        body = {
            "operation": identifier(operation_id),
            "expires": int(time.time()) + 300,
            "epoch": int(self.epoch_path.read_text()),
            "nonce": secrets.token_hex(12),
        }
        payload = urlsafe_b64encode(canonical(body)).rstrip(b"=")
        signature = urlsafe_b64encode(hmac.digest(self.key, payload, "sha256")).rstrip(b"=")
        ticket = (payload + b"." + signature).decode("ascii")
        return status["public_url"].rstrip("/") + "/" + operation_id + "/?" + urlencode({"ticket": ticket})

    def verify(self, operation_id: str, ticket: str) -> None:
        try:
            if len(ticket) > 1024:
                raise ValueError
            payload, signature = ticket.encode("ascii").split(b".")
            supplied = urlsafe_b64decode(signature + b"=" * (-len(signature) % 4))
            if not hmac.compare_digest(supplied, hmac.digest(self.key, payload, "sha256")):
                raise ValueError
            body = json.loads(urlsafe_b64decode(payload + b"=" * (-len(payload) % 4)))
            if (
                body["operation"] != identifier(operation_id)
                or type(body["expires"]) is not int
                or not int(time.time()) < body["expires"] <= int(time.time()) + 300
                or body["epoch"] != int(self.epoch_path.read_text())
            ):
                raise ValueError
        except (ValueError, TypeError, KeyError, UnicodeError, AgentError):
            raise AgentError("invalid_status_ticket", 403) from None

    def revoke(self) -> None:
        atomic_bytes(self.epoch_path, str(int(self.epoch_path.read_text()) + 1).encode())


class QuietHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # The control UnixHTTPServer or the status ThreadingHTTPServer; serve() gives both
    # ``service`` and ``tickets``.
    server: Any

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, format: str, *arguments: Any) -> None:
        # Never log request URL, bearer control token, scoped ticket, body or subprocess output.
        pass

    def send_json(self, value: object, status: int = 200) -> None:
        body = canonical(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)


def agent_changeable(service: Any) -> None:
    """Nothing in flight on this node (#1231): a failed or interrupted operation never blocks it."""
    check = getattr(service, "ensure_agent_changeable", None)
    if callable(check):
        check()


def _repair(kind: str, fields: frozenset[str] = frozenset()) -> Callable[["ControlHandler", JSON], JSON]:
    """A repair of #1234: only ``actor_id`` and the repair's own fields, checked closed."""

    def route(self: "ControlHandler", body: JSON) -> JSON:
        if set(body) - {"actor_id", *fields}:
            raise AgentError("unknown_fields")
        plan_id = identifier(body["plan_id"]) if body.get("plan_id") is not None else None
        actor = body.get("actor_id")
        return self.server.service.repair(
            kind, actor_id=identifier(actor) if actor is not None else None, plan_id=plan_id
        )

    return route


class ControlHandler(QuietHandler):
    def authenticate(self) -> None:
        expected = private_file(self.server.service.config["token_file"]).read_text().strip()
        supplied = self.headers.get("Authorization", "")
        # Bytes, not str: compare_digest refuses non-ASCII text with TypeError, which became a 500 (#280).
        if (
            not expected
            or len(expected) < 32
            or not hmac.compare_digest(supplied.encode("utf-8", "replace"), ("Bearer " + expected).encode("utf-8"))
        ):
            raise AgentError("unauthorized", 401)

    def body(self, *, upload: bool = False) -> Any:
        if self.headers.get("Transfer-Encoding"):
            raise AgentError("unsupported_transfer_encoding")
        try:
            size = int(self.headers["Content-Length"])
        except (ValueError, TypeError):
            raise AgentError("content_length_required", 411) from None
        maximum = self.server.service.config.get("max_upload_bytes", 128 * 1024 * 1024) if upload else 1024 * 1024
        if size < 0 or size > maximum:
            raise AgentError("request_too_large", 413)
        value = self.rfile.read(size)
        if len(value) != size:
            raise AgentError("incomplete_request")
        if upload:
            if self.headers.get_content_type() != "application/octet-stream":
                raise AgentError("invalid_content_type", 415)
            return value
        if self.headers.get_content_type() != "application/json":
            raise AgentError("invalid_content_type", 415)
        try:
            body = json.loads(value)
        except ValueError:
            raise AgentError("invalid_json") from None
        if not isinstance(body, dict):
            raise AgentError("invalid_json")
        return body

    def operation(self, operation_id: str) -> JSON:
        result = self.server.service.operation(operation_id)
        url = self.server.tickets.issue(result["id"])
        if url:
            result["status_url"] = url
        return result

    def dispatch(self) -> Any:
        self.authenticate()
        path = urlsplit(self.path)
        if path.query or path.fragment:
            raise AgentError("invalid_control_path")
        bus = getattr(self.server.service, "bus", None)
        if bus is not None and bus.should_forward(self.command, path.path):
            # A follower (#680, #933): the primary runs the request over the bus; this node keeps only its own state.
            forwarded = (
                self.body(upload=True) if path.path == "/uploads" else self.body() if self.command == "POST" else None
            )
            from .source_tokens import seal_forwarded

            # A source's token never goes on the bus in clear text: sealed to the primary's key (#1043).
            forwarded = seal_forwarded(self.server.service, path.path, forwarded)
            return bus.forward(self.command, path.path, forwarded)
        if self.command == "GET":
            return self._get(path.path)
        if self.command == "POST":
            if path.path == "/uploads":
                return self.server.service.upload(self.body(upload=True))
            body = self.body()  # Read and validated before the route, as for any POST.
            route = self.POST_ROUTES.get(path.path)
            if route:
                return route(self, body)
        raise AgentError("not_found", 404)

    def _get(self, path: str) -> Any:
        if path == "/inventory":
            return self.server.service.inventory()
        parts = path.removeprefix("/operations/").split("/") if path.startswith("/operations/") else []
        if parts[1:2] == ["logs"]:
            # /operations/<run>/logs[/<NN>] (#1232): the redacted tail of a run's command logs.
            if len(parts) > 3:
                raise AgentError("not_found", 404)
            return self.server.service.operation_logs(parts[0], parts[2] if len(parts) == 3 else None)
        if path.startswith("/operations/"):
            return self.operation(identifier(path.removeprefix("/operations/")))
        if path.startswith("/plans/"):
            return self.server.service.plan_status(identifier(path.removeprefix("/plans/")))
        if path == "/updates/status":
            return self.server.service.update_status()
        if path == "/updates/advice":
            # What can be done now (#1242): the screen draws it, the agent decides it.
            from .advice import advice

            return advice(self.server.service)
        if path == "/sources":
            return self.server.service.sources()
        if path == "/publishers":
            return self.server.service.publishers()
        if path == "/cluster":
            return self.server.service.cluster_status()
        if path == "/instance/config":
            from . import instance_config

            return instance_config.overview(self.server.service)
        if path == "/nodes/preparation":
            from . import prepare

            return prepare.preparation(self.server.service)
        if path == "/nodes/joins":
            from . import joins

            return joins.listing(self.server.service)
        if path == "/journal":
            return self.server.service.journal()
        if path == "/rescue/codes":
            from .rescue import console

            return console(self.server.service).listing()
        if path == "/diagnostics":
            return self.server.service.diagnostics()
        if path == "/settings":
            from . import settings

            return settings.listing(self.server.service)
        if path == "/repairs":
            return self.server.service.repairs()
        if path == "/repairs/prune":
            return self.server.service.prune_listing()
        raise AgentError("not_found", 404)

    def _status_ticket(self, body: JSON) -> JSON:
        if set(body) != {"operation_id"}:
            raise AgentError("invalid_status_ticket_fields")
        return {"status_url": self.server.tickets.issue(identifier(body["operation_id"]))}

    def _preview(self, body: JSON) -> JSON:
        if set(body) - {"action", "artifacts", "app_ids"}:
            raise AgentError("unknown_fields")
        return self.server.service.preview(body.get("action"), body.get("artifacts", []), body.get("app_ids", []))

    def _plan_set(self, body: JSON) -> JSON:
        """A plan chosen from the catalogue (#1091): only a kind and identifiers, checked closed."""
        return self.server.service.preview_set(body)

    def _submit(self, body: JSON) -> JSON:
        required = {"plan_id", "plan_digest", "generation", "operation_id", "actor_id", "request_id"}
        if not required <= set(body) <= required | {"mode"}:
            raise AgentError("invalid_submit_fields")
        source = getattr(self, "source", None)  # The node that forwarded it (#680), never from the body.
        result = self.server.service.submit(**body, **({"source": source} if source else {}))
        url = self.server.tickets.issue(result["id"]) if self.server.tickets is not None else None
        if url:
            result["status_url"] = url
        return result

    def _catalog_check(self, body: JSON) -> JSON:
        if body == {"background": True}:
            return self.server.service.start_catalogue_check()  # Answers at once (#1163).
        if body:
            raise AgentError("unknown_fields")
        return self.server.service.check_updates()

    def _agent_update(self, body: JSON) -> JSON:
        if not {"release"} <= set(body) <= {"release", "actor_id"}:
            raise AgentError("invalid_agent_update_fields")
        actor = body.get("actor_id")
        result = self.server.service.update_agent(
            artifact_id(body["release"]), actor_id=identifier(actor) if actor is not None else None
        )
        # The new version is started by the supervisor (#497); in a cluster the primary restarts
        # later, after the other nodes (#689).
        self.restart_after_response = result.get("state") == "restarting"
        return result

    def _sources_set(self, body: JSON) -> JSON:
        """``token`` (#1043) is write-only: as typed on the page, or sealed by a follower; never returned."""
        if set(body) - {"id", "github", "publisher", "channels", "private", "actor_id", "token", "remove_token"}:
            raise AgentError("unknown_fields")
        from .source_tokens import received_token

        token = received_token(self.server.service, body)
        payload = {key: value for key, value in body.items() if key not in ("actor_id", "token", "remove_token")}
        options: JSON = {}
        if token is not None:
            options["token"] = token
        if "remove_token" in body:
            options["remove_token"] = body["remove_token"]
        return self.server.service.set_source(payload, actor_id=body.get("actor_id"), **options)

    def _sources_probe(self, body: JSON) -> JSON:
        if set(body) != {"id"}:
            raise AgentError("unknown_fields")
        return self.server.service.probe_source(body["id"])

    def _sources_remove(self, body: JSON) -> JSON:
        if set(body) - {"id", "actor_id"} or "id" not in body:
            raise AgentError("unknown_fields")
        return self.server.service.remove_source(body["id"], actor_id=body.get("actor_id"))

    def _publishers_add(self, body: JSON) -> JSON:
        """Register an app publisher (#1042): its id, public key and the fingerprint the page showed."""
        if set(body) - {"id", "public_key", "fingerprint", "actor_id"}:
            raise AgentError("unknown_fields")
        payload = {key: value for key, value in body.items() if key != "actor_id"}
        return self.server.service.add_publisher(payload, actor_id=body.get("actor_id"))

    def _sources_restore(self, body: JSON) -> JSON:
        """Bring back the last valid list of sources (#1235); refused while the current one validates."""
        if set(body) - {"actor_id"}:
            raise AgentError("unknown_fields")
        return self.server.service.restore_sources(actor_id=body.get("actor_id"))

    def _publishers_restore(self, body: JSON) -> JSON:
        """Bring back the last valid list of app publishers (#1235); refused while the current one validates."""
        if set(body) - {"actor_id"}:
            raise AgentError("unknown_fields")
        return self.server.service.restore_publishers(actor_id=body.get("actor_id"))

    def _settings_set(self, body: JSON) -> JSON:
        """One operational setting from the screen (#1238): the key is checked against the closed list."""
        from . import settings

        if set(body) - {"key", "value", "revision", "actor_id"} or not isinstance(body.get("key"), str):
            raise AgentError("unknown_fields")
        return settings.update(
            self.server.service,
            body["key"],
            body.get("value"),
            revision=body.get("revision"),
            actor_id=body.get("actor_id"),
        )

    _repair_prune = _repair("prune")
    _repair_cancel = _repair("cancel_preparation", frozenset({"plan_id"}))
    _repair_restart = _repair("restart_services")
    _repair_release = _repair("repair_release")

    def _publishers_remove(self, body: JSON) -> JSON:
        if set(body) - {"id", "actor_id"} or "id" not in body:
            raise AgentError("unknown_fields")
        return self.server.service.remove_publisher(body["id"], actor_id=body.get("actor_id"))

    def _catalog_fetch(self, body: JSON) -> JSON:
        required = {"component_id", "version", "source_id"}
        if not required <= set(body) <= {*required, "accept_digest", "actor_id"}:
            raise AgentError("invalid_catalogue_selection")
        if "accept_digest" in body and "actor_id" not in body:
            raise AgentError("invalid_catalogue_selection")  # An accepted digest always names who accepted it.
        actor = body.get("actor_id")
        return self.server.service.fetch_release(
            body["component_id"],
            body["version"],
            body["source_id"],
            accept_digest=body.get("accept_digest"),
            actor_id=identifier(actor) if actor is not None else None,
        )

    def _release_archive(self, body: JSON) -> JSON:
        """A joining node's request over the bus only (#935): the tar of a frozen release, in a blob."""
        if getattr(self, "source", None) is None or set(body) != {"release"} or not isinstance(body["release"], str):
            raise AgentError("not_found", 404)
        from .assembly import release_archive_blob

        return release_archive_blob(self.server.service, body["release"])

    def _recover(self, body: JSON) -> JSON:
        """``recover`` with the daemon up (#1005): checked now, run in a thread like an execution."""
        flags = ("acknowledge_new_writes", "external_restored")
        if not {"operation_id", "action"} <= set(body) <= {"operation_id", "action", *flags}:
            raise AgentError("invalid_recover_fields")
        if any(not isinstance(body.get(flag, False), bool) for flag in flags):
            raise AgentError("invalid_recover_fields")
        return self.server.service.recover_online(
            identifier(body["operation_id"]),
            body["action"],
            acknowledge_new_writes=body.get("acknowledge_new_writes", False),
            external_restored=body.get("external_restored", False),
        )

    def _prune(self, body: JSON) -> JSON:
        if set(body) - {"plan_days", "backup_days", "apply"}:
            raise AgentError("unknown_fields")

        def days(name: str, default: float | None) -> float | None:
            value = body.get(name, default)
            if value is None and default is None:
                return None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise AgentError("invalid_prune_fields")
            return float(value)

        if not isinstance(body.get("apply", False), bool):
            raise AgentError("invalid_prune_fields")
        return self.server.service.prune(
            plan_days=days("plan_days", 7) or 7, backup_days=days("backup_days", None), apply=body.get("apply", False)
        )

    def _agent_rollback(self, body: JSON) -> JSON:
        """``agent-rollback`` with the daemon up (#1005): ``current`` back, then exit 75 to run it."""
        if body:
            raise AgentError("unknown_fields")
        from .selfupdate import rollback

        agent_changeable(self.server.service)
        result = rollback(self.server.service.config)
        result["next_steps"] = []  # The agent restarts on the previous version by itself.
        self.restart_after_response = True
        return result

    def _agent_restart(self, body: JSON) -> JSON:
        """Restart this node's agent (#1231): exit 75 after the answer; the new start reconciles again."""
        if body:
            raise AgentError("unknown_fields")
        agent_changeable(self.server.service)
        self.restart_after_response = True
        return {"state": "restarting"}

    def _rescue_exchange(self, body: JSON) -> JSON:
        """One browser request of the rescue console (#1228), relayed by the web container."""
        from .rescue import console

        response, restart = console(self.server.service).exchange(body)
        if restart:
            self.restart_after_response = True
        return response

    def _rescue_ticket(self, body: JSON) -> JSON:
        if not {"operation_id"} <= set(body) <= {"operation_id", "actor_id"}:
            raise AgentError("unknown_fields")
        from .rescue import console

        actor = body.get("actor_id")
        return console(self.server.service).ticket(
            identifier(body["operation_id"]), actor_id=identifier(actor) if actor is not None else None
        )

    def _rescue_codes_add(self, body: JSON) -> JSON:
        if set(body) - {"actor_id"}:
            raise AgentError("unknown_fields")
        from .rescue import console

        actor = body.get("actor_id")
        found = console(self.server.service)
        found.require_here()
        return found.codes.add(actor_id=identifier(actor) if actor is not None else None)

    def _rescue_sessions_revoke(self, body: JSON) -> JSON:
        if set(body) - {"actor_id"}:
            raise AgentError("unknown_fields")
        from .rescue import console

        actor = body.get("actor_id")
        return console(self.server.service).revoke_sessions(actor_id=identifier(actor) if actor is not None else None)

    def _rescue_codes_revoke(self, body: JSON) -> JSON:
        if not {"id"} <= set(body) <= {"id", "actor_id"} or not isinstance(body["id"], str):
            raise AgentError("unknown_fields")
        from .rescue import console

        actor = body.get("actor_id")
        found = console(self.server.service)
        found.require_here()
        found.codes.revoke(body["id"], actor_id=identifier(actor) if actor is not None else None)
        return {"state": "revoked"}

    def _cluster_forget(self, body: JSON) -> JSON:
        if set(body) - {"node_id", "actor_id"}:
            raise AgentError("unknown_fields")
        return self.server.service.cluster_forget(body.get("node_id"), actor_id=body.get("actor_id"))

    def _cluster_handover(self, body: JSON) -> JSON:
        if set(body) - {"node_id", "actor_id"}:
            raise AgentError("unknown_fields")
        return self.server.service.cluster_handover(body.get("node_id"), actor_id=body.get("actor_id"))

    def _instance_set(self, body: JSON) -> JSON:
        from . import instance_config

        return instance_config.change(self.server.service, body)

    def _instance_discard(self, body: JSON) -> JSON:
        from . import instance_config

        return instance_config.discard(self.server.service, body)

    def _instance_rotate(self, body: JSON) -> JSON:
        from . import rotation

        return rotation.start(self.server.service, body)

    def _nodes_credential(self, body: JSON) -> JSON:
        from . import prepare

        return prepare.set_credential(self.server.service, body)

    def _join_issue(self, body: JSON) -> JSON:
        from . import joins

        return joins.issue(self.server.service, body)

    def _join_approve(self, body: JSON) -> JSON:
        from . import joins

        return joins.approve(self.server.service, body)

    def _join_cancel(self, body: JSON) -> JSON:
        from . import joins

        return joins.cancel(self.server.service, body)

    def _join_exchange(self, body: JSON) -> JSON:
        """One step of a new server (#1530), relayed by the public route of the web."""
        from . import joins

        return joins.exchange(self.server.service, body)

    def _node_entry(self, body: JSON) -> JSON:
        from . import node_entry

        return node_entry.joined_exchange(self.server.service, body)

    def _cluster_restart(self, body: JSON) -> JSON:
        if set(body) - {"revision"}:
            raise AgentError("unknown_fields")
        return self.server.service.cluster_restart(**body)

    POST_ROUTES: dict[str, Callable[["ControlHandler", JSON], JSON]] = {
        "/status-ticket": _status_ticket,
        "/preview": _preview,
        "/plan-set": _plan_set,
        "/submit": _submit,
        "/catalog/check": _catalog_check,
        "/catalog/fetch": _catalog_fetch,
        "/agent/update": _agent_update,
        "/sources/set": _sources_set,
        "/sources/remove": _sources_remove,
        "/sources/probe": _sources_probe,
        "/sources/restore": _sources_restore,
        "/publishers/add": _publishers_add,
        "/publishers/remove": _publishers_remove,
        "/publishers/restore": _publishers_restore,
        "/cluster/restart": _cluster_restart,
        "/cluster/forget": _cluster_forget,
        "/cluster/handover": _cluster_handover,
        "/instance/config/set": _instance_set,
        "/instance/config/discard": _instance_discard,
        "/instance/key/rotate": _instance_rotate,
        "/nodes/credential": _nodes_credential,
        "/nodes/join/issue": _join_issue,
        "/nodes/join/approve": _join_approve,
        "/nodes/join/cancel": _join_cancel,
        "/nodes/join/exchange": _join_exchange,
        "/node-entry/exchange": _node_entry,
        "/recover": _recover,
        "/prune": _prune,
        "/agent/rollback": _agent_rollback,
        "/agent/restart": _agent_restart,
        "/cluster/release-archive": _release_archive,
        "/rescue/exchange": _rescue_exchange,
        "/rescue/ticket": _rescue_ticket,
        "/rescue/codes/add": _rescue_codes_add,
        "/rescue/codes/revoke": _rescue_codes_revoke,
        "/rescue/sessions/revoke": _rescue_sessions_revoke,
        "/repairs/prune": _repair_prune,
        "/repairs/cancel-preparation": _repair_cancel,
        "/repairs/restart-services": _repair_restart,
        "/repairs/release": _repair_release,
        "/settings/set": _settings_set,
    }

    restart_after_response = False

    def handle_request(self) -> None:
        started = time.monotonic()
        try:
            self.send_json(self.dispatch())
        except AgentError as error:
            body = {"error": error.code}
            if error.details:
                body["details"] = error.details
            self.send_json(body, error.status)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as error:  # noqa: BLE001 - unexpected errors become a 500 with class and stack only
            log_internal_error(error)
            self.send_json({"error": "agent_internal_error"}, 500)
        finally:
            if getattr(self, "command", None) == "GET":
                log_request("GET", urlsplit(self.path).path, (time.monotonic() - started) * 1000)
            self.close_connection = True
            restart = getattr(self.server, "request_restart", None)
            if self.restart_after_response and restart is not None:
                restart()

    do_GET = handle_request
    do_POST = handle_request


class StatusHandler(QuietHandler):
    def do_GET(self) -> None:
        try:
            path = urlsplit(self.path)
            base = urlsplit(self.server.service.config["status_http"]["public_url"]).path.rstrip("/")
            prefix = base + "/"
            if not path.path.startswith(prefix):
                raise AgentError("not_found", 404)
            operation_id = identifier(path.path[len(prefix) :].strip("/"))
            query = parse_qs(path.query, strict_parsing=True)
            if set(query) - {"ticket", "format"} or len(query.get("ticket", [])) != 1:
                raise AgentError("invalid_status_ticket", 403)
            self.server.tickets.verify(operation_id, query["ticket"][0])
            keys = ("id", "state", "stage", "generation", "error", "created_at", "updated_at")
            if self.server.service.store.path("operations", operation_id).exists():
                operation = self.server.service.operation(operation_id)
                summary = {key: operation[key] for key in keys}
            else:
                # A valid preview ticket may precede submission of the approved plan.
                summary = dict.fromkeys(keys)
                summary.update(id=operation_id, state="awaiting_submission", stage="awaiting_submission")
            if query.get("format") == ["json"]:
                self.send_json(summary)
                return
            rows = "".join(
                f"<tr><th>{html.escape(key)}</th><td>{html.escape('—' if value is None else str(value))}</td></tr>"
                for key, value in summary.items()
            )
            body = f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="refresh" content="3"><title>Operação de deployment</title><h1>Operação de deployment</h1><p>Canal independente, somente leitura. Atualização a cada 3 segundos; autorização expira em cinco minutos.</p><table>{rows}</table></html>'.encode()
            self.send_response(200)
            for key, value in (
                ("Content-Type", "text/html; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                (
                    "Content-Security-Policy",
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                ),
                ("Referrer-Policy", "no-referrer"),
                ("X-Content-Type-Options", "nosniff"),
            ):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (AgentError, ValueError) as error:
            self.send_json(
                {"error": error.code if isinstance(error, AgentError) else "invalid_request"},
                error.status if isinstance(error, AgentError) else 400,
            )
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as error:  # noqa: BLE001 - unexpected errors become a JSON 500 with class and stack only
            # Class and stack only, never the raw traceback with its message (#280).
            log_internal_error(error)
            self.send_json({"error": "agent_internal_error"}, 500)
        finally:
            self.close_connection = True


UPDATE_CHECK_FIRST_DELAY = 120  # An agent restarting in a loop never hammers the sources.
UPDATE_CHECK_IDLE = 600  # Seconds between looks at a turned-off update check (#1238).


def run_update_checks(
    service: "DeploymentService",
    stop: threading.Event,
    *,
    interval: float,
    first_delay: float = UPDATE_CHECK_FIRST_DELAY,
) -> None:
    """Check the sources every ``interval`` seconds until ``stop`` is set (#501); waits never block shutdown.

    The interval is read again at each round: a change on the screen (#1238) counts from the next one,
    and 0 turns the checks off without stopping the thread.
    """
    from .catalogue import scheduled_check

    delay = first_delay
    while not stop.wait(delay):
        config = getattr(service, "config", None)
        current = config.get("update_check_interval", interval) if config is not None else interval
        if current and current > 0:
            scheduled_check(service)
            delay = current
        else:
            delay = UPDATE_CHECK_IDLE  # Off: look at the setting again later.


def run_drift_checks(service: "DeploymentService", stop: threading.Event) -> None:
    """Keep the drift result of the active release fresh (#1164): inventory() only reads it.

    Runs at once, then at 40% of ``drift_check_interval`` (renewing at 80%), and whenever the
    active release changes or an inventory finds the result missing or old (``drift_wake``).
    """
    wake = threading.Event()
    service.drift_wake = wake
    delay = 0.0
    while not stop.is_set():
        wake.wait(delay)
        wake.clear()
        if stop.is_set():
            return
        try:
            service.refresh_drift()
        except Exception as error:  # noqa: BLE001 - the loop must survive anything
            log_internal_error(error)
        delay = max(1.0, float(service.config.get("drift_check_interval", 300) or 300) * 0.4)


ROLLBACK_RETRY_S = 60.0


def run_coordination(service: "DeploymentService", stop: threading.Event, *, interval: float = 5.0) -> None:
    """Heartbeat, renewal and the primary's lock (#678); a database outage only waits for the next tick."""
    coordinator = service.coordinator
    if coordinator is None:
        return
    try:
        coordinator.ensure_schema()
    except Exception as error:  # noqa: BLE001 - the loop below retries; never stop serving
        log_internal_error(error)
    from .rollout import Follower

    follower = Follower(service)

    rollback_thread: list[threading.Thread] = []
    last_rollback = [0.0]

    def roll_back_interrupted() -> None:
        """The primary's automatic rollback of an interrupted operation (#999, #1001), in a thread.

        The candidates share ``storage_root``: the journal and the backup of a lost primary are here.
        Tried at the acquisition and again every ``ROLLBACK_RETRY_S`` while one stays interrupted
        (a lost primary's migration still open, say), so the heartbeat never waits for it.
        """
        rollback = getattr(service, "rollback_interrupted", None)
        if not callable(rollback) or any(thread.is_alive() for thread in rollback_thread):
            return
        last_rollback[0] = time.monotonic()
        thread = threading.Thread(target=rollback, name="deployment-rollback", daemon=True)
        rollback_thread[:] = [thread]
        thread.start()

    def acquired() -> None:
        service.reconcile_interrupted()
        service.publish_cluster_release()
        from .publishers import publish_mirror
        from .source_tokens import publish_transport_key

        publish_mirror(service)  # The app publishers registered on the page, for the followers (#1042).
        publish_transport_key(service)  # The key a follower seals a source's token to (#1043).
        roll_back_interrupted()

    seeded: list[int | None] = [None]

    def replicated_primary() -> None:
        """The primary's part of the replicated instance: its copy, the inclusions and the key rotation."""
        from . import instance_config, joins, rotation
        from .storage import deployment_lock

        if instance_config.local_copy(service.config) is None:
            return
        if seeded[0] != coordinator.epoch:
            instance_config.seed(service)
            seeded[0] = coordinator.epoch
        if coordinator.transport_key() is None:
            from .source_tokens import publish_transport_key

            publish_transport_key(service)  # Without it no follower can prove a request (#1531).
        joins.settle(service)
        rotation.follow(service)
        rotation.advance(service)
        if not instance_config.behind(service) and not follower.config_problem:
            return  # The lock at every tick would refuse, by chance, what a person asks at that moment.
        try:
            with deployment_lock(service.store.root):  # Never in the middle of an operation or a restart.
                instance_config.converge(service, follower)
        except AgentError as error:
            if error.code != "deployment_busy":
                raise

    def belongs() -> bool:
        """In ``replicated``, only an admitted node reports and serves (#1531); the others always do."""
        if getattr(coordinator, "copy", None) is None:
            return True
        from . import joins

        if joins.may_serve(service):
            return True
        joins.leave(service)
        return False

    def replicated_follower() -> None:
        if getattr(coordinator, "copy", None) is None:
            return
        from . import joins, rotation

        joins.take_credential(service)
        rotation.follow(service)

    bus = getattr(service, "bus", None)
    while not stop.is_set():
        try:
            belonging = belongs()
            if belonging:
                coordinator.tick(describe=service.describe_node, on_acquired=acquired)
            if not belonging:
                pass  # Its services are stopped, and the next start is the entry screen.
            elif coordinator.is_primary:
                from .rollout import adopt

                if time.monotonic() - last_rollback[0] >= ROLLBACK_RETRY_S and any(
                    operation["state"] == "interrupted" for operation in service.store.operations()
                ):
                    roll_back_interrupted()
                adopt(service, follower)  # A lost primary's update, settled by this one (#1001).
                replicated_primary()
                follower.ensure_started()
                if bus is not None:
                    bus.cleanup()
                    from .assembly import referenced_artifacts

                    bus.prune_artifacts(referenced_artifacts(service))  # Origins and blobs nothing needs (#935).
            else:
                from .publishers import sync_mirror

                sync_mirror(service)  # The app publishers registered on the primary (#1042).
                replicated_follower()
                follower.tick()  # Answer the primary's phases, or join the cluster's release (#681).
        except Exception as error:  # noqa: BLE001 - one failed tick never stops the agent
            log_internal_error(error)
        try:
            coordinator.refresh_snapshot()  # What GET /cluster answers until the next tick (#1164).
        except Exception as error:  # noqa: BLE001 - a database outage keeps the last snapshot
            log_internal_error(error)
        if bus is not None:
            bus.wait(interval)  # Wakes at a notice of the bus (#933); the interval stays the ceiling.
        else:
            stop.wait(interval)
    if bus is not None:
        bus.close()
    coordinator.close()


class ShutdownRequest:
    """SIGTERM/SIGINT handler that also covers a signal received before the server exists (#616).

    serve() installs it before the control socket is created and attaches the server right after: a
    signal in between is remembered and stops the server as soon as it is attached, so the agent
    never dies by the default action with the socket left on disk. The handler and attach() both run
    in the main thread (Python runs signal handlers there), so no lock is needed; a signal between
    the two steps of attach() only asks for shutdown() twice, which is harmless.
    """

    def __init__(self, server: Any = None) -> None:
        self.server = server
        self.requested = False

    def __call__(self, signum: int, frame: FrameType | None) -> None:
        self.requested = True
        if self.server is not None:
            self._shutdown()

    def attach(self, server: Any) -> None:
        self.server = server
        if self.requested:
            self._shutdown()

    def _shutdown(self) -> None:
        # shutdown() blocks until serve_forever() returns: it must run outside the main thread. Before
        # serve_forever() starts, it only marks the request, and serve_forever() then returns at once.
        threading.Thread(target=self.server.shutdown, daemon=True, name="deployment-shutdown").start()


def install_signal_handlers(server: Any = None) -> ShutdownRequest:
    """SIGTERM/SIGINT stop accepting requests; serve() then waits for the running operation (#280).

    Without a server, the request waits for ShutdownRequest.attach() (#616).
    """
    request_shutdown = ShutdownRequest(server)
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, request_shutdown)
    return request_shutdown


class UnixHTTPServer(ThreadingMixIn, UnixStreamServer):
    daemon_threads = True
    block_on_close = False
    service: "DeploymentService"  # Set by serve().
    entry: Any = None  # Only on a server that has not joined yet (``node_entry``, #1530).
    tickets: StatusTickets
    restart_requested = False

    def request_restart(self) -> None:
        """Stop serving after the current response; serve() then exits with RESTART_EXIT_CODE (#497)."""
        self.restart_requested = True
        # shutdown() blocks until serve_forever() returns: never from the request thread.
        threading.Thread(target=self.shutdown, daemon=True, name="deployment-restart").start()


# The exit code of a start refused because another agent process operates this node (#1002).
REFUSED_EXIT_CODE = 76
REFUSED_CODES = ("agent_running", "agent_already_running", "deployment_busy")


def refused_start(config: Any, error: AgentError) -> int | None:
    """``REFUSED_EXIT_CODE`` for a start another agent process refused, with its boot count taken back.

    None for any other error: a real failure of this agent, which the entrypoint keeps counting.
    """
    if error.code not in REFUSED_CODES:
        return None
    from .selfupdate import release_start

    release_start(config)
    print(json.dumps({"event": "agent.start_refused", "error": error.code}), file=sys.stderr, flush=True)
    return REFUSED_EXIT_CODE


def free_socket(config: Any) -> Path:
    """The path of the control socket, without a dead one; ``agent_already_running`` if it answers."""
    path = Path(config["socket_path"])
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    if path.exists():
        if not path.is_socket():
            raise AgentError("socket_path_collision")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.connect(str(path))
            except (ConnectionRefusedError, FileNotFoundError):
                path.unlink(missing_ok=True)
            else:
                raise AgentError("agent_already_running", 409)
    return path


def bind_control(config: Any, handler: type[ControlHandler], path: Path | None = None) -> UnixHTTPServer:
    """The control socket, already stopping in order at a signal; the caller gives it its service."""
    path = path or free_socket(config)
    # Handlers before the socket exists: a signal from now on stops the agent in order (#616).
    shutdown_request = install_signal_handlers() if threading.current_thread() is threading.main_thread() else None
    previous_umask = os.umask(0o117)  # The socket is born at most 0660 (#280).
    try:
        server = UnixHTTPServer(str(path), handler)
    finally:
        os.umask(previous_umask)
    if shutdown_request is not None:
        shutdown_request.attach(server)
    os.chmod(path, 0o660)
    if config.get("socket_gid") is not None:
        os.chown(path, -1, config["socket_gid"])
    return server


def serve(service: "DeploymentService") -> int:
    """Serve until a signal or a self-update; the process exit code (RESTART_EXIT_CODE after an update)."""
    from .storage import hold_agent_lock

    hold_agent_lock(service.config)  # One daemon per node (#1002): a second one refuses before anything.
    path = free_socket(service.config)
    service.reconcile_interrupted()
    tickets = StatusTickets(service)
    server = bind_control(service.config, ControlHandler, path)
    server.service = service
    server.tickets = tickets
    service.request_restart = server.request_restart  # A restart outside a request: the cluster's agent update (#689).
    from .selfupdate import confirm_start

    confirm_start(service.config)  # The container entrypoint stops counting this version's starts (#772).
    status_server: Any = None  # ThreadingHTTPServer with service and tickets, when configured.
    if service.config.get("status_http"):
        options = service.config["status_http"]
        if options.get("host", "127.0.0.1") not in ("127.0.0.1", "::1") or urlsplit(
            options.get("public_url", "")
        ).scheme not in ("https", "http"):
            raise AgentError("insecure_status_listener")
        status_server = ThreadingHTTPServer((options.get("host", "127.0.0.1"), options["port"]), StatusHandler)
        status_server.service = service
        status_server.tickets = tickets
        threading.Thread(target=status_server.serve_forever, daemon=True, name="deployment-status").start()
    stop_checks = threading.Event()
    if callable(getattr(service, "refresh_drift", None)) and service.config.get("drift_check_interval", 300):
        threading.Thread(
            target=run_drift_checks, args=(service, stop_checks), daemon=True, name="deployment-drift"
        ).start()
    # Always running (#1238): the screen may turn the checks on after a start with them off.
    threading.Thread(
        target=run_update_checks,
        args=(service, stop_checks),
        kwargs={"interval": service.config.get("update_check_interval", 21600)},
        daemon=True,
        name="deployment-update-check",
    ).start()
    coordinator = getattr(service, "coordinator", None)
    if coordinator is not None:
        from .bus import Bus, run_requests

        service.bus = Bus(coordinator, max_upload_bytes=service.config.get("max_upload_bytes", 128 * 1024 * 1024))
        threading.Thread(
            target=run_coordination, args=(service, stop_checks), daemon=True, name="deployment-cluster"
        ).start()
        threading.Thread(
            target=run_requests, args=(service, tickets, service.bus, stop_checks), daemon=True, name="deployment-bus"
        ).start()
    # What an agent crash left in maintenance goes back to its previous release by itself, once the
    # socket answers (#999): the restore of a backup can take minutes, never before serving status.
    rollback: threading.Thread | None = None
    if callable(getattr(service, "rollback_interrupted", None)):
        rollback = threading.Thread(target=service.rollback_interrupted, daemon=False, name="deployment-rollback")
        rollback.start()
    try:
        server.serve_forever()
    finally:
        stop_checks.set()
        if (wake := getattr(service, "drift_wake", None)) is not None:
            wake.set()
        if rollback is not None:
            rollback.join()  # A rollback in progress reaches its final state before the agent exits.
        server.server_close()
        if status_server:
            status_server.shutdown()
            status_server.server_close()
        worker = getattr(service, "worker", None)
        if worker is not None and worker.is_alive():
            worker.join()  # The operation in progress reaches its final state before the agent exits.
        path.unlink(missing_ok=True)
    from .selfupdate import RESTART_EXIT_CODE

    return RESTART_EXIT_CODE if server.restart_requested else 0
