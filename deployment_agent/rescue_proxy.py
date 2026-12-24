"""The web container's side of the agent's own pages (#1229, #1530): relay one request to its socket.

While the web service is stopped, the launcher's maintenance server answers its port; this module
lets it hand to the agent ``/deployment-rescue/`` (the rescue console, ``deployment_agent/rescue.py``)
and ``/node-entry/`` (the entry of a new server, ``deployment_agent/node_entry.py``). The agent draws
the pages and decides who may act. Nothing is interpreted here. It only bounds what goes in (``GET``
and form ``POST`` of the prefix, 64 KiB, the page's own cookie, whether the proxy said https) and
what comes out (a status, three headers, HTML).

Standard library only, like the launcher: it lives in the image, outside the managed releases, so
it is kept small enough not to need to change. The agent's socket and token come from the
environment the web container already has (``SKELETON_AGENT_SOCKET``, ``SKELETON_AGENT_TOKEN_FILE``).
Nothing is logged: never a path, a cookie, a form field or the token.
"""

from __future__ import annotations

import html
import http.client
import json
import os
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl

PREFIX = "/deployment-rescue/"
COOKIE = "skeleton_rescue"
MAX_FORM_BYTES = 64 * 1024
MAX_ANSWER_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 30
FORM_TYPE = "application/x-www-form-urlencoded"
STATUSES = frozenset({200, 303, 403, 404, 503})
PASSED_HEADERS = ("Location", "Set-Cookie", "Content-Security-Policy")
NOTICE_POLICY = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
UNAVAILABLE = "O console de resgate não está disponível agora: o agente de atualização não respondeu."
TEXTS = {
    400: "O pedido não pôde ser lido. Volte ao console e tente de novo.",
    404: "O agente instalado ainda não oferece o console de resgate.",
    405: "O console de resgate só aceita leitura e envio de formulário.",
    413: "O formulário enviado é grande demais.",
    415: "O console de resgate só aceita formulários simples.",
    503: UNAVAILABLE + " Tente de novo em instantes.",
}

ENTRY_TEXTS = {
    400: "O pedido não pôde ser lido. Volte à tela de entrada e tente de novo.",
    404: "O agente deste servidor não tem a tela de entrada. Ela só existe com o arquivo compose.node.yaml.",
    405: "A tela de entrada só aceita leitura e envio de formulário.",
    413: "O formulário enviado é grande demais.",
    415: "O formulário enviado não é aceito aqui.",
    503: "O agente deste servidor está iniciando. Esta página se atualiza sozinha.",
}
Answer = tuple[int, list[tuple[str, str]], bytes]


@dataclass(frozen=True)
class Relay:
    """One set of pages of the agent: where it is, its cookie and its route on the socket."""

    prefix: str
    cookie: str
    route: str
    title: str
    texts: Mapping[int, str]
    refresh: int = 0  # Seconds until the notice of an agent that did not answer loads again.
    local: bool = False  # Whether the agent is told that the browser opened a local address.


RESCUE = Relay(PREFIX, COOKIE, "/rescue/exchange", "Console de resgate", TEXTS)
NODE_ENTRY = Relay(
    "/node-entry/",
    "skeleton_node_entry",
    "/node-entry/exchange",
    "Entrar numa instância",
    ENTRY_TEXTS,
    refresh=5,
    local=True,
)
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})
# A proxy may ask with its own upstream address as the host: with any of these the browser is elsewhere.
PROXIED = ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP", "Forwarded", "Via")


def relay_for(target: str) -> Relay | None:
    """The pages a request target belongs to: a prefix, with or without the last slash."""
    path = target.split("?", 1)[0]
    for relay in (RESCUE, NODE_ENTRY):
        if path.startswith(relay.prefix) or path == relay.prefix.rstrip("/"):
            return relay
    return None


def is_local(host: str | None) -> bool:
    """A browser on this machine, or at the end of an SSH tunnel: the address it opened is its own."""
    name = (host or "").strip().lower()
    return (name if name.endswith("]") else name.rsplit(":", 1)[0]) in LOCAL_HOSTS


def _headers(extra: Mapping[str, str]) -> list[tuple[str, str]]:
    fixed = {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    return [*fixed.items(), *extra.items()]


def notice(status: int, relay: Relay = RESCUE) -> Answer:
    """A page of this relay, when the agent was not asked or did not answer."""
    text, title = html.escape(relay.texts.get(status, relay.texts[503])), html.escape(relay.title)
    refresh = f'<meta http-equiv="refresh" content="{relay.refresh}">' if relay.refresh and status == 503 else ""
    page = (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"{refresh}<title>{title}</title></head><body><main><h1>{title}</h1><p>{text}</p>"
        f'<p><a href="{relay.prefix}">Tentar de novo</a></p></main></body></html>'
    )
    return status, _headers({"Content-Security-Policy": NOTICE_POLICY}), page.encode()


def console_cookie(header: str | None, cookie: str = COOKIE) -> str:
    """The value of the page's cookie in a ``Cookie`` header; any other cookie is left behind."""
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == cookie:
            return value.strip()[:2048]
    return ""


def form_fields(content_type: str | None, body: bytes) -> dict[str, str] | None:
    """The fields of a simple form, or None when it is anything else."""
    if (content_type or "").split(";", 1)[0].strip().lower() != FORM_TYPE:
        return None
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=16)
    except ValueError:  # Also UnicodeDecodeError.
        return None
    fields = dict(pairs)
    return fields if len(fields) == len(pairs) else None  # A repeated field is not a console form.


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost", timeout=TIMEOUT_S)
        self.socket_path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def exchange(
    body: dict[str, object], *, socket_path: str, token_file: str, route: str = RESCUE.route
) -> tuple[int, object]:
    """``POST`` to the route of the pages on the agent's control socket: ``(HTTP status, decoded JSON)``."""
    token = Path(token_file).read_text().strip()
    if len(token) < 32:
        raise OSError("agent token")
    connection = _UnixConnection(socket_path)
    try:
        connection.request(
            "POST",
            route,
            body=json.dumps(body, separators=(",", ":")).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        payload = response.read(MAX_ANSWER_BYTES + 1)
        if len(payload) > MAX_ANSWER_BYTES:
            raise ValueError("agent answer")
        return response.status, json.loads(payload)
    finally:
        connection.close()


def checked(status: int, value: object, relay: Relay = RESCUE) -> Answer:
    """The agent's answer as an HTTP answer; anything outside its closed shape becomes a notice."""
    if status != 200:
        code = value.get("error") if isinstance(value, dict) else None
        return notice({"not_found": 404, "invalid_rescue_request": 400}.get(str(code), 503), relay)
    if not isinstance(value, dict) or set(value) != {"status", "headers", "html"}:
        return notice(503, relay)
    headers = value["headers"]
    if (
        value["status"] not in STATUSES
        or type(value["status"]) is not int
        or not isinstance(value["html"], str)
        or not isinstance(headers, dict)
        or set(headers) - set(PASSED_HEADERS)
        or any(
            not isinstance(item, str) or len(item) > 4096 or "\r" in item or "\n" in item for item in headers.values()
        )
    ):
        return notice(503, relay)
    return value["status"], _headers(headers), value["html"].encode()


def handle(
    method: str,
    target: str,
    headers: Mapping[str, str],
    read: Callable[[int], bytes],
    *,
    socket_path: str | None = None,
    token_file: str | None = None,
) -> Answer:
    """One request of a prefix, start to end; ``read(n)`` gives the body. Never raises."""
    relay = relay_for(target) or RESCUE
    if target.split("?", 1)[0] == relay.prefix.rstrip("/"):
        return 302, _headers({"Location": relay.prefix}), b""
    if method not in ("GET", "POST"):
        return notice(405, relay)
    form: dict[str, str] = {}
    if method == "POST":
        try:
            size = int(headers.get("Content-Length") or "")
        except ValueError:
            return notice(400, relay)
        if size < 0 or size > MAX_FORM_BYTES or headers.get("Transfer-Encoding"):
            return notice(413, relay)
        if (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != FORM_TYPE:
            return notice(415, relay)
        body = read(size)
        fields = form_fields(headers.get("Content-Type"), body) if len(body) == size else None
        if fields is None:
            return notice(400, relay)
        form = fields
    socket_path = socket_path or os.environ.get("SKELETON_AGENT_SOCKET")
    token_file = token_file or os.environ.get("SKELETON_AGENT_TOKEN_FILE")
    if not socket_path or not token_file:
        return notice(503, relay)
    secure = (headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower() == "https"
    request: dict[str, object] = {
        "method": method,
        "path": target,
        "form": form,
        "cookie": console_cookie(headers.get("Cookie"), relay.cookie),
        "secure": secure,
    }
    if relay.local:
        request["local"] = is_local(headers.get("Host")) and not any(headers.get(name) for name in PROXIED)
    options = {} if relay is RESCUE else {"route": relay.route}
    try:
        status, value = exchange(request, socket_path=socket_path, token_file=token_file, **options)
    except (OSError, ValueError, http.client.HTTPException):
        return notice(503, relay)
    return checked(status, value, relay)
