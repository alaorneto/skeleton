"""The rescue console (#1228): what the administrator reaches while the site is in maintenance.

When an update fails with the maintenance gate closed, Django answers 503 to everything and, in the
window, the web service is stopped: the platform's recovery page is out of reach. The agent is the
one process still up, so it draws the console itself, as plain HTML without script, and decides who
may use it. Nothing here needs Django, the database or the site's session.

- **Transport.** The control socket stays JSON. ``POST /rescue/exchange`` takes one browser request
  (method, path, form fields, the value of the console's cookie, whether it came over https) and
  answers ``{status, headers, html}``. The launcher's maintenance server and Django's maintenance
  middleware relay ``/deployment-rescue/`` to it and interpret nothing.
- **Who.** Two proofs, both checked here: a rescue code (150 random bits, shown once on the platform
  page or by ``rescue-code``; single use, valid ``CODE_DAYS`` days, at most ``MAX_CODES`` at a time;
  only its SHA-256 is kept) and the ticket of who approved the operation, issued when the approval
  is delivered and valid while that operation waits for an outcome. Both become a cookie signed with
  HMAC-SHA256 by a key of its own; an epoch file revokes every session at once.
- **What.** A closed set of actions, each a ``POST`` with the session's CSRF value and a confirmation
  page before it: ``recover`` (abort, restore, complete) through the very route of the socket, with
  its guards unchanged, and the ways out of a stuck agent or active state (#1231).
- **Record.** Every entry, refusal and action becomes one file in ``rescue-events/`` (kind of
  session, a short id, the action, its result, when): never a code, a cookie or a secret.

**Cluster.** These routes are answered by the node that received them: the candidates share
``storage_root``, so any of them knows the same codes and sessions and reads the same journal; an
action goes to the primary over the bus like the socket route it reuses. A node that is not a
candidate keeps no code and says so.

A wrong code is counted and recorded but never locks the entry: with 150 bits a guess is not a
risk, and a lock would let anyone keep the administrator out during the incident.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .storage import AgentError, atomic_bytes, atomic_json, canonical, identifier, load_json, log_internal_error
from .types import JSON

try:
    import fcntl
except ImportError:  # Not POSIX: the module still loads; the codes then only lock within the process.
    fcntl = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from .service import DeploymentService

PREFIX = "/deployment-rescue/"
COOKIE = "skeleton_rescue"
FEATURES = ("rescue",)  # What ``inventory.agent.features`` announces to the platform page.
SESSION_SECONDS = {"approver": 24 * 3600, "code": 2 * 3600}
CODE_DAYS = 7
CODE_CHARS = 30  # Base32: 150 bits.
MAX_CODES = 5
MAX_EVENTS = 500
OPEN_STATES = ("queued", "running", "failed", "interrupted")
ACKNOWLEDGE_WORD = "CONFIRMO"
RESULT = re.compile(r"[a-z0-9_]{1,80}")
EVENTS = frozenset(
    {
        "code_added",
        "code_revoked",
        "code_used",
        "code_refused",
        "ticket_issued",
        "sessions_revoked",
        "action_started",
        "action_refused",
        "action_finished",
        "action_failed",
        "logout",
    }
)

STYLE = (
    "body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f6f7f9;color:#1b1f24}"
    "main{max-width:46rem;margin:0 auto;padding:1.5rem}"
    "h1{font-size:1.4rem;margin:0 0 1rem}h2{font-size:1.05rem;margin:0 0 .6rem}"
    "section{background:#fff;border:1px solid #d8dde3;border-radius:.5rem;padding:1rem 1.25rem;margin:1rem 0}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{text-align:left;padding:.3rem .5rem .3rem 0;border-bottom:1px solid #eceff2;vertical-align:top}"
    "th{width:38%;font-weight:600}"
    "button{font:inherit;padding:.5rem .9rem;border-radius:.4rem;border:1px solid #1b1f24;"
    "background:#1b1f24;color:#fff;cursor:pointer}"
    "button.plain{background:#fff;color:#1b1f24}button.danger{background:#b42318;border-color:#b42318}"
    "input[type=text]{font:inherit;padding:.5rem;border:1px solid #9aa4af;border-radius:.4rem;"
    "width:100%;box-sizing:border-box}"
    "label{display:block;margin:.6rem 0 .3rem;font-weight:600}"
    "form{margin:.6rem 0 0}.row{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}"
    ".note{border-left:4px solid #b54708;background:#fffaeb;padding:.6rem .9rem;margin:.6rem 0}"
    ".bad{border-left:4px solid #b42318;background:#fef3f2;padding:.6rem .9rem;margin:.6rem 0}"
    ".good{border-left:4px solid #067647;background:#ecfdf3;padding:.6rem .9rem;margin:.6rem 0}"
    ".dim{color:#5b6672;font-size:.9rem}code{font-size:.9em}"
    "pre{white-space:pre-wrap;word-break:break-word;max-height:24rem;overflow:auto;background:#f4f6f8;"
    "padding:.5rem;font-size:.8rem}"
)
CSP = (
    "default-src 'none'; style-src 'sha256-"
    + base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode("ascii")
    + "'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)

# What the console says for the codes an action can be refused with; any other shows the code itself.
REFUSALS = {
    "recovery_or_operation_pending": "Há uma operação em andamento ou pendente. Aguarde ou recupere-a primeiro.",
    "deployment_busy": "O agente está ocupado com outra tarefa. Tente de novo em instantes.",
    "operation_not_recoverable": "A operação já chegou a um estado final.",
    "operation_superseded": "Esta operação já não corresponde ao que está instalado.",
    "new_writes_require_explicit_reconciliation": (
        "O site já tinha voltado a receber dados depois da troca. Confirme que aceita perder esses dados."
    ),
    "database_restore_required": "A atualização alterou o banco: use “Restaurar o backup”.",
    "backup_not_available": "Esta operação não tem backup do agente para restaurar.",
    "external_backup_required": "Só vale quando o backup é o contínuo da infraestrutura.",
    "external_restore_incomplete": "O banco ainda não está no ponto de restauração desta operação.",
    "cluster_settled_elsewhere": "Outro nó já resolveu esta operação. Recarregue a página.",
    "not_primary": "Esta ação é do nó primário do cluster.",
    "no_primary": "O cluster está sem primário neste momento. Tente de novo em instantes.",
    "primary_upgrading": "O nó primário está sendo atualizado. Tente de novo em instantes.",
    "primary_unreachable": "O nó primário não respondeu. Tente de novo em instantes.",
    "active_pointer_conflict": "O release em uso não é o registrado como ativo. Use “Repor o release ativo”.",
    "local_file_drift": "Arquivos do release ativo foram alterados. O console ainda não os reconstrói.",
    "no_active_state_conflict": "O estado ativo já foi conferido e a manutenção não está presa por isso.",
    "agent_rollback_unavailable": "Não há versão anterior do agente guardada.",
    "agent_self_update_unavailable": "Este agente só é atualizado com a imagem.",
    "agent_update_not_offered": "As fontes verificadas não têm um agente mais novo para esta instalação.",
    "acknowledge_required": f"Digite {ACKNOWLEDGE_WORD} para confirmar que aceita perder os dados novos.",
    "action_unavailable": "Esta ação não está disponível no estado atual.",
    "invalid_csrf": "O pedido expirou. Abra o console de novo.",
}
STARTED = {
    "abort": "Volta à versão anterior iniciada.",
    "restore": "Restauração do backup iniciada.",
    "complete": "Conclusão da atualização iniciada.",
    "recheck": "Estado conferido: a manutenção foi encerrada.",
    "repoint": "Reposição do release ativo iniciada.",
    "agent_restart": "O agente está reiniciando. A página volta em instantes.",
    "agent_rollback": "O agente está voltando à versão anterior. A página volta em instantes.",
    "agent_update": "Atualização do agente iniciada.",
}


def _text(value: object) -> str:
    return html.escape("—" if value is None or value == "" else str(value))


def _when(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")


def _b64(value: bytes) -> bytes:
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def _unb64(value: bytes) -> bytes:
    return base64.urlsafe_b64decode(value + b"=" * (-len(value) % 4))


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    """The lock of the codes file: the daemon and ``rescue-code`` may both write it."""
    with _THREAD_LOCK:
        if fcntl is None:
            yield
            return
        path = root / "rescue.lock"
        with path.open("a+b") as stream:
            path.chmod(0o600)
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


_THREAD_LOCK = threading.Lock()


def record_event(root: Path, event: str, **fields: Any) -> None:
    """One file per event, newest name last; never a code, a cookie or a secret. Never raises."""
    if event not in EVENTS:
        raise AgentError("invalid_rescue_event")
    try:
        directory = root / "rescue-events"
        directory.mkdir(exist_ok=True, mode=0o700)
        value = {"event": event, "at": _when(time.time()), **{key: item for key, item in fields.items() if item}}
        atomic_json(directory / f"{time.time_ns():020d}-{uuid4().hex[:8]}.json", value)
        stale = sorted(directory.glob("*.json"))[:-MAX_EVENTS]
        for path in stale:
            path.unlink(missing_ok=True)
    except OSError as error:
        log_internal_error(error)


def events(root: Path, limit: int = 20) -> list[JSON]:
    """The last events, newest first; an unreadable file is skipped."""
    result: list[JSON] = []
    for path in sorted((root / "rescue-events").glob("*.json"), reverse=True)[:limit]:
        try:
            value = load_json(path)
        except AgentError:
            continue
        if isinstance(value, dict):
            result.append(value)
    return result


class RescueSessions:
    """Signed sessions of the console: ``payload.signature``, both base64url without padding."""

    def __init__(self, root: Path) -> None:
        self.key_path = root / "rescue-signing.key"
        self.epoch_path = root / "rescue-epoch"
        if not self.key_path.exists():
            atomic_bytes(self.key_path, secrets.token_bytes(32))
        if not self.epoch_path.exists():
            atomic_bytes(self.epoch_path, b"0")

    def _key(self) -> bytes:
        from .storage import private_file

        return private_file(self.key_path).read_bytes()  # Read each time: the candidates share it.

    def _epoch(self) -> int:
        return int(self.epoch_path.read_text())

    def issue(self, kind: str, *, operation: str | None = None) -> tuple[str, JSON]:
        if kind not in SESSION_SECONDS or (kind == "approver") != (operation is not None):
            raise AgentError("invalid_rescue_session")
        payload: JSON = {
            "kind": kind,
            "sid": secrets.token_hex(6),
            "csrf": secrets.token_urlsafe(18),
            "expires": int(time.time()) + SESSION_SECONDS[kind],
            "epoch": self._epoch(),
        }
        if operation is not None:
            payload["operation"] = identifier(operation)
        body = _b64(canonical(payload))
        signature = _b64(hmac.digest(self._key(), body, "sha256"))
        return (body + b"." + signature).decode("ascii"), payload

    def verify(self, token: object) -> JSON | None:
        """The session of a cookie value, or None: forged, expired, of a revoked epoch or malformed."""
        try:
            if not isinstance(token, str) or not token or len(token) > 1024:
                return None
            body, signature = token.encode("ascii").split(b".")
            if not hmac.compare_digest(_unb64(signature), hmac.digest(self._key(), body, "sha256")):
                return None
            payload = json.loads(_unb64(body))
            kind = payload["kind"]
            if (
                kind not in SESSION_SECONDS
                or type(payload["expires"]) is not int
                or not int(time.time()) < payload["expires"] <= int(time.time()) + SESSION_SECONDS[kind]
                or payload["epoch"] != self._epoch()
                or not isinstance(payload["csrf"], str)
                or not isinstance(payload["sid"], str)
            ):
                return None
            if kind == "approver":
                payload["operation"] = identifier(payload["operation"])
            return payload
        except (ValueError, TypeError, KeyError, UnicodeError, OSError, AgentError):
            return None

    def revoke(self) -> None:
        atomic_bytes(self.epoch_path, str(self._epoch() + 1).encode())


def normalize_code(value: object) -> str:
    return re.sub(r"[\s-]", "", value).upper() if isinstance(value, str) else ""


class RescueCodes:
    """Single-use codes: ``rescue-codes.json`` keeps a short id, the SHA-256 and the dates."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "rescue-codes.json"

    def _read(self) -> list[JSON]:
        if not self.path.exists():
            return []
        try:
            value = load_json(self.path)
        except AgentError:
            return []  # An unreadable file holds no valid code: new ones can still be made.
        rows = value.get("codes") if isinstance(value, dict) else None
        now = time.time()
        return [
            row
            for row in rows or ()
            if isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and isinstance(row.get("sha256"), str)
            and isinstance(row.get("expires"), (int, float))
            and row["expires"] > now
        ]

    def _write(self, rows: list[JSON]) -> None:
        atomic_json(self.path, {"codes": rows})

    def add(self, *, actor_id: str | None = None) -> JSON:
        """A new code, returned this once: ``{id, code, created_at, expires_at}``."""
        with _locked(self.root):
            rows = self._read()
            if len(rows) >= MAX_CODES:
                raise AgentError("rescue_code_limit", 409)
            raw = base64.b32encode(secrets.token_bytes(20)).decode("ascii")[:CODE_CHARS]
            now = time.time()
            expires = now + CODE_DAYS * 86400
            row = {
                "id": secrets.token_hex(4),
                "sha256": hashlib.sha256(raw.encode()).hexdigest(),
                "created": now,
                "expires": expires,
            }
            self._write([*rows, row])
        record_event(self.root, "code_added", code_id=row["id"], actor_id=actor_id)
        code = "-".join(raw[index : index + 5] for index in range(0, CODE_CHARS, 5))
        return {"id": row["id"], "code": code, "created_at": _when(now), "expires_at": _when(expires)}

    def redeem(self, code: object) -> str | None:
        """The id of the code this value opens, consumed now; None for any other value."""
        candidate = hashlib.sha256(normalize_code(code).encode()).hexdigest()
        with _locked(self.root):
            rows = self._read()
            found = None
            for row in rows:  # Every row is compared: the time never says which one matched.
                if hmac.compare_digest(row["sha256"], candidate):
                    found = row
            if found is None:
                return None
            self._write([row for row in rows if row is not found])
        return str(found["id"])

    def revoke(self, code_id: object, *, actor_id: str | None = None) -> None:
        with _locked(self.root):
            rows = self._read()
            kept = [row for row in rows if row["id"] != code_id]
            if len(kept) == len(rows):
                raise AgentError("not_found", 404)
            self._write(kept)
        record_event(self.root, "code_revoked", code_id=str(code_id), actor_id=actor_id)

    def listing(self) -> list[JSON]:
        return [
            {"id": row["id"], "created_at": _when(row.get("created", 0)), "expires_at": _when(row["expires"])}
            for row in self._read()
        ]


@dataclass(frozen=True)
class Request:
    method: str
    route: str
    result: str
    form: dict[str, str]
    cookie: str
    secure: bool


def parse_request(body: object) -> Request:
    """One relayed browser request, in a closed shape; anything else is ``invalid_rescue_request``."""
    try:
        if not isinstance(body, dict) or set(body) - {"method", "path", "form", "cookie", "secure"}:
            raise ValueError
        method, path = body["method"], body["path"]
        form, cookie, secure = body.get("form") or {}, body.get("cookie") or "", body.get("secure", False)
        if (
            method not in ("GET", "POST")
            or not isinstance(path, str)
            or len(path) > 300
            or not isinstance(form, dict)
            or len(form) > 16
            or not isinstance(cookie, str)
            or len(cookie) > 2048
            or not isinstance(secure, bool)
        ):
            raise ValueError
        for key, value in form.items():
            if not isinstance(key, str) or not isinstance(value, str) or len(key) > 40 or len(value) > 512:
                raise ValueError
        split = urlsplit(path)
        if not split.path.startswith(PREFIX) or split.fragment:
            raise ValueError
        results = parse_qs(split.query).get("r", [])
        result = results[0] if len(results) == 1 and RESULT.fullmatch(results[0]) else ""
        return Request(method, split.path[len(PREFIX) :].strip("/"), result, dict(form), cookie, secure)
    except (ValueError, KeyError, TypeError):
        raise AgentError("invalid_rescue_request") from None


def control_post(service: DeploymentService, path: str, body: JSON) -> tuple[JSON, bool]:
    """A route of the control socket, run here or by the primary over the bus; ``(answer, restart)``."""
    bus = getattr(service, "bus", None)
    if bus is not None and bus.should_forward("POST", path):
        return bus.forward("POST", path, body), False
    from .routes import Routes

    routes = Routes(service, None)
    return routes.call("POST", path, body), routes.restart_after_response


@dataclass(frozen=True)
class Action:
    label: str
    explanation: str
    run: Callable[[Console, JSON, dict[str, str]], bool]
    danger: bool = False


class Console:
    def __init__(self, service: DeploymentService) -> None:
        self.service = service
        self.root = Path(service.store.root)
        self.sessions = RescueSessions(self.root)
        self.codes = RescueCodes(self.root)
        # The start of the action this request runs, recorded once and before a worker can finish it.
        self._starting = threading.local()

    # ------------------------------------------------------------------ what the platform page asks

    def here(self) -> bool:
        """Whether this node keeps the codes: always on one node; in a cluster, the candidates."""
        coordinator = getattr(self.service, "coordinator", None)
        return coordinator is None or bool(coordinator.settings.candidate)

    def require_here(self) -> None:
        if not self.here():
            raise AgentError("rescue_not_on_this_node", 409)

    def listing(self) -> JSON:
        self.require_here()
        return {
            "codes": self.codes.listing(),
            "limit": MAX_CODES,
            "days": CODE_DAYS,
            "path": PREFIX,
            "events": events(self.root),
        }

    def ticket(self, operation_id: str, *, actor_id: str | None = None) -> JSON:
        """The cookie of who approved ``operation_id``, good while that operation waits for an outcome.

        The platform asks for it with the approval, before the plan is delivered: an operation the
        journal does not know yet is accepted, and the session opens nothing until it arrives.
        One that already reached an outcome is refused.
        """
        self.require_here()
        operation_id = identifier(operation_id)
        state = self._operation_state(operation_id)
        if state is not None and state not in OPEN_STATES:
            raise AgentError("rescue_ticket_unavailable", 409)
        token, payload = self.sessions.issue("approver", operation=operation_id)
        record_event(self.root, "ticket_issued", session=payload["sid"], operation=operation_id, actor_id=actor_id)
        return {"name": COOKIE, "value": token, "path": PREFIX, "max_age": SESSION_SECONDS["approver"]}

    def revoke_sessions(self, *, actor_id: str | None = None) -> JSON:
        """End every session of the console at once: codes still unused keep working."""
        self.require_here()
        self.sessions.revoke()
        record_event(self.root, "sessions_revoked", actor_id=actor_id)
        return {"state": "revoked"}

    def _operation_state(self, operation_id: str) -> str | None:
        try:
            return str(self.service.store.get("operations", operation_id)["state"])
        except (AgentError, KeyError, TypeError):
            return None

    # ------------------------------------------------------------------ the browser's requests

    def exchange(self, body: object) -> tuple[JSON, bool]:
        """Answer one relayed request: ``({status, headers, html}, restart the agent afterwards)``."""
        request = parse_request(body)
        if not self.here():
            return self._page(
                503,
                "Console de resgate",
                '<p class="note">Este nó não guarda os códigos de resgate. Recarregue a página para chegar '
                "a outro nó do cluster.</p>",
            ), False
        session = self.sessions.verify(request.cookie)
        settled = None
        if session is not None and session["kind"] == "approver":
            state = self._operation_state(session["operation"])
            if state is None:
                session = None  # Never delivered, or pruned: there is nothing this ticket can act on.
            elif state not in OPEN_STATES:
                session, settled = None, state
        if request.method == "GET":
            if request.route:
                return self._page(404, "Console de resgate", "<p>Página não encontrada.</p>"), False
            if session is None:
                return (self._settled(settled) if settled else self._login(request)), False
            return self._dashboard(session, request), False
        if request.route == "login":
            return self._enter(request), False
        if session is None:
            return self._login(request, status=403, error="Sua sessão terminou. Entre de novo."), False
        if not hmac.compare_digest(request.form.get("csrf", "").encode(), session["csrf"].encode()):
            return self._redirect("refused_invalid_csrf"), False
        if request.route == "logout":
            record_event(self.root, "logout", session=session["sid"], kind=session["kind"])
            return self._redirect("", cookie=self._cookie("", 0, request.secure)), False
        if request.route == "confirm":
            return self._confirm(session, request), False
        if request.route == "run":
            return self._run(session, request)
        return self._page(404, "Console de resgate", "<p>Página não encontrada.</p>"), False

    # ------------------------------------------------------------------ pages

    def _page(self, status: int, title: str, content: str, *, refresh: int = 0, cookie: str = "") -> JSON:
        meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
        document = (
            '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta name="robots" content="noindex">{meta}<title>{html.escape(title)}</title>'
            f"<style>{STYLE}</style></head><body><main><h1>{html.escape(title)}</h1>{content}</main></body></html>"
        )
        headers = {"Content-Security-Policy": CSP}
        if cookie:
            headers["Set-Cookie"] = cookie
        return {"status": status, "headers": headers, "html": document}

    def _redirect(self, result: str, *, cookie: str = "") -> JSON:
        headers = {"Location": PREFIX + (f"?r={result}" if result else "")}
        if cookie:
            headers["Set-Cookie"] = cookie
        return {"status": 303, "headers": headers, "html": ""}

    @staticmethod
    def _cookie(value: str, max_age: int, secure: bool) -> str:
        return f"{COOKIE}={value}; Path={PREFIX}; Max-Age={max_age}; HttpOnly; SameSite=Strict" + (
            "; Secure" if secure else ""
        )

    def _login(self, request: Request, *, status: int = 200, error: str = "") -> JSON:
        notice = f'<p class="bad">{html.escape(error)}</p>' if error else ""
        content = (
            f"{notice}<section><h2>Entrar</h2>"
            "<p>O site está em manutenção. Para ver o que aconteceu e agir, informe um código de resgate. "
            "Os códigos são gerados pelo administrador da plataforma em Atualizações, na aba Resgate.</p>"
            f'<form method="post" action="{PREFIX}login"><label for="code">Código de resgate</label>'
            '<input type="text" id="code" name="code" autocomplete="off" autocapitalize="characters" '
            'spellcheck="false" required><p><button type="submit">Entrar</button></p></form></section>'
            '<p class="dim">Quem aprovou a atualização neste navegador entra sem código enquanto a operação '
            "estiver pendente.</p>"
        )
        return self._page(status, "Console de resgate", content)

    def _settled(self, state: str) -> JSON:
        content = (
            '<p class="good">A operação que você aprovou terminou '
            f"(estado: <code>{_text(state)}</code>). Se o site ainda estiver em manutenção, entre com um "
            'código de resgate.</p><p><a href="/">Abrir o site</a></p>'
            f'<form method="post" action="{PREFIX}login"><label for="code">Código de resgate</label>'
            '<input type="text" id="code" name="code" autocomplete="off" spellcheck="false" required>'
            '<p><button type="submit">Entrar</button></p></form>'
        )
        return self._page(200, "Console de resgate", content)

    def _enter(self, request: Request) -> JSON:
        code_id = self.codes.redeem(request.form.get("code"))
        if code_id is None:
            record_event(self.root, "code_refused")
            return self._login(request, status=403, error="Código inválido, já usado ou vencido.")
        token, payload = self.sessions.issue("code")
        record_event(self.root, "code_used", session=payload["sid"], code_id=code_id)
        return self._redirect("", cookie=self._cookie(token, SESSION_SECONDS["code"], request.secure))

    def situation(self) -> JSON:
        """What the console shows and which actions make sense now; never a path or a secret."""
        from . import recovery, selfupdate

        service = self.service
        marker_path = Path(service.config["maintenance_marker"])
        marker: JSON | None = None
        if marker_path.exists():
            try:
                value = load_json(marker_path)
            except AgentError:
                value = None
            marker = value if isinstance(value, dict) else {}
        try:
            state: Any = service.state()
        except AgentError:
            state = None
        journal_unreadable = False
        operation = None
        try:
            operation = recovery.pending_operation(service, state)
        except (AgentError, KeyError, TypeError):
            journal_unreadable = True
        worker = getattr(service, "worker", None)
        busy = bool(worker is not None and worker.is_alive()) or (
            operation is not None and operation["state"] in ("queued", "running")
        )
        conflict = bool(marker is not None and marker.get("stage") == "active_state_conflict")
        # The operation that closed the gate was set aside as unreadable (#1235): the marker stays.
        unreadable = bool(marker is not None and not conflict and recovery.unreadable_operation(service))
        actions: list[str] = []
        if operation is not None and operation["state"] in ("failed", "interrupted") and not busy:
            actions += ["abort", "restore", "complete"]
        if (conflict or unreadable) and operation is None and not busy:
            actions += ["recheck", "repoint"]
        previous = selfupdate.previous_version(service.config) is not None
        offer = self._agent_offer()
        if not busy:
            actions.append("agent_restart")
            if previous:
                actions.append("agent_rollback")
            if offer is not None:
                actions.append("agent_update")
        return {
            "marker": marker,
            "state": state,
            "operation": operation,
            "journal_unreadable": journal_unreadable,
            "busy": busy,
            "conflict": conflict,
            "unreadable_operation": unreadable,
            "actions": actions,
            "agent_version": selfupdate.agent_version(),
            "agent_offer": offer,
            "background": self._background(),
        }

    def _agent_offer(self) -> JSON | None:
        """The newest agent of this agent's protocol major in the verified indexes, if it can update itself."""
        if not self.service.config.get("agent_root"):
            return None
        try:
            from . import agent_index

            offers = [row for row in agent_index.offers(self.service) if row.get("patch")]
        except Exception as error:  # noqa: BLE001 - an unreadable index never breaks the console
            log_internal_error(error)
            return None
        return offers[0] if offers else None

    def _background(self) -> JSON | None:
        path = self.root / "rescue-action.json"
        if not path.exists():
            return None
        try:
            value = load_json(path)
        except AgentError:
            return None
        return value if isinstance(value, dict) else None

    def _dashboard(self, session: JSON, request: Request) -> JSON:
        situation = self.situation()
        parts = []
        if request.result:
            parts.append(self._result(request.result))
        marker, state, operation = situation["marker"], situation["state"], situation["operation"]
        if marker is None:
            status = "O portão de manutenção está aberto: o site atende normalmente."
        elif situation["conflict"]:
            status = (
                "O site está em manutenção porque o release em uso não confere com o registrado como ativo "
                "(ponteiro diferente ou arquivos alterados)."
            )
        elif situation["unreadable_operation"]:
            status = (
                "O site está em manutenção e o registro da operação que fechou o portão ficou ilegível: "
                "ele foi guardado em quarentena, sem ser apagado. Confira de novo o release ativo ou "
                "reponha o ponteiro; se a operação já tinha migrado o banco, restaure o backup dela."
            )
        else:
            status = "O site está em manutenção."
        rows = [("Situação", html.escape(status))]
        if state is not None:
            inventory = state.get("inventory") or {}
            rows += [
                ("Release ativo", f"<code>{_text(Path(str(state.get('release'))).name)}</code>"),
                ("Geração", _text(inventory.get("generation"))),
                ("Versão do núcleo", _text((inventory.get("core") or {}).get("version"))),
            ]
        rows.append(("Agente", _text(situation["agent_version"])))
        if situation["agent_offer"] is not None:
            rows.append(("Agente disponível", _text(situation["agent_offer"].get("version"))))
        if situation["journal_unreadable"]:
            parts.append(
                '<p class="bad">O registro das operações tem um arquivo ilegível. As ações de recuperação '
                "podem não aparecer.</p>"
            )
        parts.append(self._table("Instalação", rows))
        if operation is not None:
            parts.append(self._operation(operation))
        elif marker is not None and not situation["conflict"] and not situation["unreadable_operation"]:
            parts.append('<p class="note">Não há operação pendente no registro do agente.</p>')
        background = situation["background"]
        if background and background.get("state") == "failed":
            label = ACTIONS[background["action"]].label if background.get("action") in ACTIONS else "ação"
            count = background.get("count")
            differ = f" Arquivos diferentes: {count}." if type(count) is int else ""
            parts.append(
                f'<p class="bad">“{html.escape(label)}” não terminou: '
                f"{html.escape(self._refusal(str(background.get('error'))))}{differ}</p>"
            )
        elif background and background.get("state") == "running":
            label = ACTIONS[background["action"]].label if background.get("action") in ACTIONS else "ação"
            parts.append(f'<p class="note">“{html.escape(label)}” em andamento.</p>')
        parts.append(self._diagnostics())
        parts.append(self._actions(session, situation))
        ends = _when(session["expires"])
        parts.append(
            f'<form method="post" action="{PREFIX}logout" class="row">'
            f'<input type="hidden" name="csrf" value="{html.escape(session["csrf"])}">'
            f'<button type="submit" class="plain">Sair</button><span class="dim">Sessão até {_text(ends)} (UTC).'
            "</span></form>"
        )
        refresh = 5 if situation["busy"] or request.result.startswith("started_agent") else 0
        return self._page(200, "Console de resgate", "".join(parts), refresh=refresh)

    @staticmethod
    def _table(title: str, rows: list[tuple[str, str]]) -> str:
        body = "".join(f"<tr><th>{html.escape(label)}</th><td>{value}</td></tr>" for label, value in rows)
        return f"<section><h2>{html.escape(title)}</h2><table>{body}</table></section>"

    def _operation(self, operation: JSON) -> str:
        rows = [
            ("Operação", f"<code>{_text(str(operation.get('id'))[:8])}</code>"),
            ("Ação", f"<code>{_text(operation.get('action'))}</code>"),
            ("Estado", f"<code>{_text(operation.get('state'))}</code>"),
            ("Etapa", f"<code>{_text(operation.get('stage'))}</code>"),
        ]
        if operation.get("error"):
            rows.append(("Erro", f"<code>{_text(operation.get('error'))}</code>"))
        if operation.get("rollback"):
            rows.append(("Volta automática", f"<code>{_text(operation.get('rollback'))}</code>"))
        if operation.get("rollback_error"):
            rows.append(("Erro na volta automática", f"<code>{_text(operation.get('rollback_error'))}</code>"))
        rows.append(("O site voltou a receber dados", "sim" if operation.get("traffic_released") else "não"))
        trail = [
            event
            for event in (operation.get("events") or [])[-8:]
            if isinstance(event, dict) and isinstance(event.get("stage"), str)
        ]
        steps = "".join(
            f"<tr><td><code>{_text(event['stage'])}</code></td><td>{_text(event.get('at'))}</td></tr>"
            for event in trail
        )
        body = "".join(f"<tr><th>{html.escape(label)}</th><td>{value}</td></tr>" for label, value in rows)
        return (
            f"<section><h2>Operação pendente</h2><table>{body}</table>"
            f'<p class="dim">Últimas etapas</p><table>{steps}</table>{self._log(operation)}</section>'
        )

    def _log(self, operation: JSON) -> str:
        """The redacted tail of the last step's log (#1232), as text; nothing when there is none."""
        from . import oplogs

        try:
            logs = oplogs.listing(self.service, operation.get("id"))
        except AgentError:
            return ""
        except Exception as error:  # noqa: BLE001 - an unreadable log never breaks the console
            log_internal_error(error)
            return ""
        if logs["redaction"] != "ok":
            return '<p class="dim">O log não pode ser mostrado: os segredos a esconder não puderam ser lidos.</p>'
        step = logs.get("step")
        if not step:
            return ""
        cut = " (só o final)" if step["truncated"] else ""
        return (
            f"<details><summary>Log da última etapa: <code>{_text(step['name'])}</code>{cut}</summary>"
            f"<pre>{html.escape(step['text'])}</pre></details>"
        )

    def _diagnostics(self) -> str:
        """The problems the quick checks find (#1233): name and code; the screen has the full list."""
        from . import diagnostics

        try:
            rows = [
                row for row in diagnostics.run(self.service, diagnostics.QUICK)["checks"] if row["severity"] != "ok"
            ]
        except Exception as error:  # noqa: BLE001 - the diagnostics never break the console
            log_internal_error(error)
            return ""
        if not rows:
            return ""
        body = "".join(
            f"<tr><th>{_text(row['check'])}</th><td><code>{_text(row['code'])}</code>"
            f' <span class="dim">({_text(row["severity"])})</span></td></tr>'
            for row in rows
        )
        return f"<section><h2>Diagnóstico</h2><table>{body}</table></section>"

    def _actions(self, session: JSON, situation: JSON) -> str:
        if not situation["actions"]:
            wait = (
                "Há uma tarefa em andamento. Esta página se atualiza sozinha."
                if situation["busy"]
                else "Nenhuma ação disponível."
            )
            return f'<section><h2>Ações</h2><p class="dim">{html.escape(wait)}</p></section>'
        forms = []
        for name in situation["actions"]:
            action = ACTIONS[name]
            forms.append(
                f'<form method="post" action="{PREFIX}confirm">'
                f'<input type="hidden" name="csrf" value="{html.escape(session["csrf"])}">'
                f'<input type="hidden" name="action" value="{name}">'
                f'<p><button type="submit" class="{"danger" if action.danger else "plain"}">'
                f"{html.escape(action.label)}</button><br>"
                f'<span class="dim">{html.escape(action.explanation)}</span></p></form>'
            )
        return f"<section><h2>Ações</h2>{''.join(forms)}</section>"

    def _refusal(self, code: str) -> str:
        return REFUSALS.get(code, f"Recusado pelo agente: {code}.")

    def _result(self, result: str) -> str:
        if result.startswith("started_") and result.removeprefix("started_") in STARTED:
            return f'<p class="good">{html.escape(STARTED[result.removeprefix("started_")])}</p>'
        if result.startswith("refused_"):
            return f'<p class="bad">{html.escape(self._refusal(result.removeprefix("refused_")))}</p>'
        return ""

    def _confirm(self, session: JSON, request: Request) -> JSON:
        name = request.form.get("action", "")
        situation = self.situation()
        if name not in ACTIONS or name not in situation["actions"]:
            return self._redirect("refused_action_unavailable")
        action, operation = ACTIONS[name], situation["operation"]
        extra = ""
        if name in ("abort", "restore") and operation is not None and operation.get("traffic_released"):
            extra += (
                '<p class="bad">O site já tinha voltado a receber dados depois da troca. Voltar à versão '
                "anterior descarta o que foi gravado desde então.</p>"
                f'<label for="acknowledge">Digite {ACKNOWLEDGE_WORD} para continuar</label>'
                '<input type="text" id="acknowledge" name="acknowledge" autocomplete="off" required>'
            )
        if name == "abort" and operation is not None and self._external_backup(operation):
            extra += (
                '<p><label><input type="checkbox" name="external_restored" value="yes"> Já restaurei o banco '
                "para o ponto de restauração desta operação (backup contínuo da infraestrutura).</label></p>"
            )
        content = (
            f"<section><h2>{html.escape(action.label)}</h2><p>{html.escape(action.explanation)}</p>"
            f'<form method="post" action="{PREFIX}run">'
            f'<input type="hidden" name="csrf" value="{html.escape(session["csrf"])}">'
            f'<input type="hidden" name="action" value="{name}">{extra}'
            f'<p class="row"><button type="submit" class="{"danger" if action.danger else ""}">Confirmar</button>'
            f'<a href="{PREFIX}">Cancelar</a></p></form></section>'
        )
        return self._page(200, "Confirmar ação", content)

    @staticmethod
    def _external_backup(operation: JSON) -> bool:
        try:
            return bool(operation.get("backup")) and load_json(operation["backup"]).get("kind") == "external"
        except (AgentError, AttributeError, TypeError):
            return False

    def _run(self, session: JSON, request: Request) -> tuple[JSON, bool]:
        name = request.form.get("action", "")
        situation = self.situation()
        fields = {"session": session["sid"], "kind": session["kind"], "action": name}
        if name not in ACTIONS or name not in situation["actions"]:
            record_event(self.root, "action_refused", result="action_unavailable", **fields)
            return self._redirect("refused_action_unavailable"), False
        self._starting.fields = fields
        try:
            restart = ACTIONS[name].run(self, situation, request.form)
        except AgentError as error:
            self._starting.fields = None
            record_event(self.root, "action_refused", result=error.code, **fields)
            code = error.code if RESULT.fullmatch("refused_" + error.code) else "action_unavailable"
            return self._redirect("refused_" + code), False
        self._started()
        return self._redirect("started_" + name), restart

    def _started(self) -> None:
        """Record the start of this request's action, once: a slow action does it before its worker runs."""
        fields = getattr(self._starting, "fields", None)
        if fields:
            self._starting.fields = None
            record_event(self.root, "action_started", **fields)

    # ------------------------------------------------------------------ actions

    def recover(self, action: str, situation: JSON, form: dict[str, str]) -> bool:
        operation = situation["operation"]
        body: JSON = {"operation_id": operation["id"], "action": action}
        if action in ("abort", "restore") and operation.get("traffic_released"):
            if form.get("acknowledge", "").strip().upper() != ACKNOWLEDGE_WORD:
                raise AgentError("acknowledge_required", 409)
            body["acknowledge_new_writes"] = True
        if action == "abort" and form.get("external_restored") == "yes":
            body["external_restored"] = True
        control_post(self.service, "/recover", body)
        return False

    def background(self, action: str, run: Callable[[], Any]) -> None:
        """Run a slow action in the service's worker thread; its outcome goes to ``rescue-action.json``."""
        worker = getattr(self.service, "worker", None)
        if worker is not None and worker.is_alive():
            raise AgentError("deployment_busy", 409)
        path = self.root / "rescue-action.json"
        atomic_json(path, {"action": action, "state": "running", "at": _when(time.time())})

        def target() -> None:
            try:
                run()
            except Exception as error:  # noqa: BLE001 - journaled as the action's failure, by code only
                if not isinstance(error, AgentError):
                    log_internal_error(error)
                code = error.code if isinstance(error, AgentError) else "agent_internal_error"
                atomic_json(path, {"action": action, "state": "failed", "error": code, "at": _when(time.time())})
                record_event(self.root, "action_failed", action=action, result=code)
                return
            atomic_json(path, {"action": action, "state": "done", "at": _when(time.time())})
            record_event(self.root, "action_finished", action=action)

        self._started()  # The history reads start, then end, however fast the worker is.
        self.service.worker = threading.Thread(target=target, daemon=False, name=f"rescue-{action}")
        self.service.worker.start()

    def update_agent(self, situation: JSON) -> None:
        """Fetch the newest agent of the verified index and switch to it; the agent then restarts.

        Both steps are the socket's own routes (``/catalog/fetch`` and ``/agent/update``), so a
        candidate that is not the primary has the primary run them, as for the platform page.
        """
        from skeleton_protocol.limits import AGENT_DISTRIBUTION

        offer = situation["agent_offer"]
        if offer is None:
            raise AgentError("agent_update_not_offered", 409)
        self.service.ensure_agent_changeable()
        selection = {"component_id": AGENT_DISTRIBUTION, "version": offer["version"], "source_id": offer["source_id"]}

        def run() -> None:
            fetched, _ = control_post(self.service, "/catalog/fetch", selection)
            _, restart = control_post(self.service, "/agent/update", {"release": fetched["digest"]})
            request = getattr(self.service, "request_restart", None)
            # In a cluster the primary restarts by itself, after the other nodes (#689).
            if restart and request is not None:
                request()

        self.background("agent_update", run)


def _recover(action: str) -> Callable[[Console, JSON, dict[str, str]], bool]:
    return lambda console, situation, form: console.recover(action, situation, form)


def _recheck(console: Console, situation: JSON, form: dict[str, str]) -> bool:
    from . import recovery

    try:
        recovery.recheck_active(console.service)
    except AgentError as error:
        # What still differs stays on the dashboard: the code and, for changed files, how many.
        count = error.details.get("count") if isinstance(error.details, dict) else None
        value: JSON = {"action": "recheck", "state": "failed", "error": error.code, "at": _when(time.time())}
        if type(count) is int:
            value["count"] = count
        atomic_json(console.root / "rescue-action.json", value)
        raise
    atomic_json(console.root / "rescue-action.json", {"action": "recheck", "state": "done", "at": _when(time.time())})
    return False


def _repoint(console: Console, situation: JSON, form: dict[str, str]) -> bool:
    from . import recovery

    recovery.repoint_allowed(console.service)
    console.background("repoint", lambda: recovery.repoint_active(console.service))
    return False


def _agent_restart(console: Console, situation: JSON, form: dict[str, str]) -> bool:
    return control_post(console.service, "/agent/restart", {})[1]


def _agent_rollback(console: Console, situation: JSON, form: dict[str, str]) -> bool:
    return control_post(console.service, "/agent/rollback", {})[1]


def _agent_update(console: Console, situation: JSON, form: dict[str, str]) -> bool:
    console.update_agent(situation)
    return False


ACTIONS: dict[str, Action] = {
    "abort": Action(
        "Voltar à versão anterior",
        "Desfaz a atualização sem restaurar o backup. Só vale quando o banco não foi alterado.",
        _recover("abort"),
    ),
    "restore": Action(
        "Restaurar o backup",
        "Restaura o backup feito antes da atualização e volta à versão anterior. Pode levar minutos.",
        _recover("restore"),
        danger=True,
    ),
    "complete": Action(
        "Concluir a atualização",
        "Retoma a atualização de onde parou e termina na versão nova.",
        _recover("complete"),
    ),
    "recheck": Action(
        "Conferir de novo",
        "Confere o release em uso contra o registro ativo. Se estiver tudo certo, encerra a manutenção.",
        _recheck,
    ),
    "repoint": Action(
        "Repor o release ativo",
        "Aponta os serviços de volta para o release registrado como ativo, reinicia-os e confere a saúde.",
        _repoint,
    ),
    "agent_restart": Action(
        "Reiniciar o agente",
        "Reinicia o agente. Ao subir, ele retoma sozinho a volta automática de uma operação interrompida.",
        _agent_restart,
    ),
    "agent_rollback": Action(
        "Voltar o agente à versão anterior",
        "Troca o agente pela versão que ele tinha antes da última atualização e o reinicia.",
        _agent_rollback,
    ),
    "agent_update": Action(
        "Atualizar o agente",
        "Instala o agente mais novo das fontes já verificadas e o reinicia.",
        _agent_update,
    ),
}


def console(service: DeploymentService) -> Console:
    """The console of this service, built once."""
    found = getattr(service, "_rescue_console", None)
    if found is None:
        found = Console(service)
        service._rescue_console = found  # type: ignore[attr-defined]
    return found
