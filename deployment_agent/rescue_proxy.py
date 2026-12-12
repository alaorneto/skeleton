"""The web container's side of the rescue console (#1229): relay one request to the agent's socket.

While the web service is stopped, the launcher's maintenance server answers its port; this module
lets it hand ``/deployment-rescue/`` to the agent, which draws the pages and decides who may act
(``deployment_agent/rescue.py``). Nothing is interpreted here. It only bounds what goes in (``GET``
and form ``POST`` of the prefix, 64 KiB, the console's own cookie, whether the proxy said https) and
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

Answer = tuple[int, list[tuple[str, str]], bytes]


def is_rescue(target: str) -> bool:
    """Whether a request target belongs to the console: the prefix, with or without the last slash."""
    path = target.split("?", 1)[0]
    return path.startswith(PREFIX) or path == PREFIX.rstrip("/")


def _headers(extra: Mapping[str, str]) -> list[tuple[str, str]]:
    fixed = {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    return [*fixed.items(), *extra.items()]


def notice(status: int) -> Answer:
    """A page of this relay, when the agent was not asked or did not answer."""
    text = html.escape(TEXTS.get(status, TEXTS[503]))
    page = (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>Console de resgate</title></head><body><main><h1>Console de resgate</h1><p>{text}</p>"
        f'<p><a href="{PREFIX}">Tentar de novo</a></p></main></body></html>'
    )
    return status, _headers({"Content-Security-Policy": NOTICE_POLICY}), page.encode()


def console_cookie(header: str | None) -> str:
    """The value of the console's cookie in a ``Cookie`` header; any other cookie is left behind."""
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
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


def exchange(body: dict[str, object], *, socket_path: str, token_file: str) -> tuple[int, object]:
    """``POST /rescue/exchange`` on the agent's control socket: ``(HTTP status, decoded JSON)``."""
    token = Path(token_file).read_text().strip()
    if len(token) < 32:
        raise OSError("agent token")
    connection = _UnixConnection(socket_path)
    try:
        connection.request(
            "POST",
            "/rescue/exchange",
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


def checked(status: int, value: object) -> Answer:
    """The agent's answer as an HTTP answer; anything outside its closed shape becomes a notice."""
    if status != 200:
        code = value.get("error") if isinstance(value, dict) else None
        return notice({"not_found": 404, "invalid_rescue_request": 400}.get(str(code), 503))
    if not isinstance(value, dict) or set(value) != {"status", "headers", "html"}:
        return notice(503)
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
        return notice(503)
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
    """One request of the prefix, start to end; ``read(n)`` gives the body. Never raises."""
    if target.split("?", 1)[0] == PREFIX.rstrip("/"):
        return 302, _headers({"Location": PREFIX}), b""
    if method not in ("GET", "POST"):
        return notice(405)
    form: dict[str, str] = {}
    if method == "POST":
        try:
            size = int(headers.get("Content-Length") or "")
        except ValueError:
            return notice(400)
        if size < 0 or size > MAX_FORM_BYTES or headers.get("Transfer-Encoding"):
            return notice(413)
        if (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != FORM_TYPE:
            return notice(415)
        body = read(size)
        fields = form_fields(headers.get("Content-Type"), body) if len(body) == size else None
        if fields is None:
            return notice(400)
        form = fields
    socket_path = socket_path or os.environ.get("SKELETON_AGENT_SOCKET")
    token_file = token_file or os.environ.get("SKELETON_AGENT_TOKEN_FILE")
    if not socket_path or not token_file:
        return notice(503)
    secure = (headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower() == "https"
    request = {
        "method": method,
        "path": target,
        "form": form,
        "cookie": console_cookie(headers.get("Cookie")),
        "secure": secure,
    }
    try:
        status, value = exchange(request, socket_path=socket_path, token_file=token_file)
    except (OSError, ValueError, http.client.HTTPException):
        return notice(503)
    return checked(status, value)
