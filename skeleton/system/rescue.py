"""The deployment agent's rescue console, relayed while the deployment gate is closed (#1229).

When an update fails with the gate closed, every request gets the maintenance answer, so the
platform's recovery page is out of reach. The agent draws a console of its own and decides who may
use it (its codes and sessions never reach this process). This module only carries one browser
request of ``/deployment-rescue/`` to the agent's control socket and the answer back: it bounds
what goes in (``GET`` and simple form ``POST``, 64 KiB, the console's own cookie) and what comes out
(a status, three headers, HTML).

It runs inside ``MaintenanceMiddleware``, before sessions, authentication and the database: nothing
here touches the ORM or the site's session, and nothing is logged with the path, a field or the
cookie. With the gate open the console is not served: the address leads to the platform's pages.
The launcher relays the same prefix while the web service is stopped
(``deployment_agent/rescue_proxy.py``); both speak the same exchange.
"""

from __future__ import annotations

from urllib.parse import parse_qsl

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import gettext

PREFIX = "/deployment-rescue/"
COOKIE = "skeleton_rescue"
OPEN_GATE_URL = "/platform/updates/"
MAX_FORM_BYTES = 64 * 1024
FORM_TYPE = "application/x-www-form-urlencoded"
STATUSES = frozenset({200, 303, 403, 404, 503})
PASSED_HEADERS = ("Location", "Set-Cookie", "Content-Security-Policy")
NOTICES = {
    400: "O pedido não pôde ser lido. Volte ao console de resgate e tente de novo.",
    404: "O agente instalado ainda não oferece o console de resgate.",
    405: "O console de resgate só aceita leitura e envio de formulário.",
    413: "O formulário enviado é grande demais.",
    415: "O console de resgate só aceita formulários simples.",
    503: "O console de resgate não está disponível agora: o agente de atualização não respondeu. "
    "Tente de novo em instantes.",
}


def is_rescue(path: str) -> bool:
    """Whether a path belongs to the console: the prefix, with or without its last slash."""
    return path.startswith(PREFIX) or path == PREFIX.rstrip("/")


def _finish(request: HttpRequest, response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "DENY"
    if request.method == "HEAD":
        response.content = b""
    # One fixed label in metrics and logs, never the path (skeleton.common.routes).
    request.skeleton_maintenance_response = True  # type: ignore[attr-defined]
    return response


def notice(request: HttpRequest, status: int) -> HttpResponse:
    """A page of this relay, when the agent was not asked or did not answer."""
    language = translation.get_language_from_request(request)
    with translation.override(language):
        context = {"language": language, "detail": gettext(NOTICES.get(status, NOTICES[503])), "rescue_retry": PREFIX}
        page = render_to_string("skeleton/maintenance.html", context)
    return _finish(request, HttpResponse(page, status=status, content_type="text/html; charset=utf-8"))


def _form(request: HttpRequest) -> dict[str, str] | int:
    """The fields of a simple form, or the status of the refusal; the body is read only when it fits."""
    try:
        size = int(request.META.get("CONTENT_LENGTH") or "")
    except ValueError:
        return 400
    if size < 0 or size > MAX_FORM_BYTES:
        return 413
    if (request.content_type or "").lower() != FORM_TYPE:
        return 415
    try:
        pairs = parse_qsl(request.body.decode("utf-8"), keep_blank_values=True, max_num_fields=16)
    except ValueError:  # Also UnicodeDecodeError.
        return 400
    fields = dict(pairs)
    return fields if len(fields) == len(pairs) else 400  # A repeated field is not a console form.


def _checked(request: HttpRequest, value: object) -> HttpResponse:
    """The agent's answer as a response; anything outside its closed shape becomes a notice."""
    if not isinstance(value, dict) or set(value) != {"status", "headers", "html"}:
        return notice(request, 503)
    headers = value["headers"]
    if (
        type(value["status"]) is not int
        or value["status"] not in STATUSES
        or not isinstance(value["html"], str)
        or not isinstance(headers, dict)
        or set(headers) - set(PASSED_HEADERS)
        or any(
            not isinstance(item, str) or len(item) > 4096 or "\r" in item or "\n" in item for item in headers.values()
        )
    ):
        return notice(request, 503)
    response = HttpResponse(value["html"], status=value["status"], content_type="text/html; charset=utf-8")
    for name, item in headers.items():
        response[name] = item
    return _finish(request, response)


def rescue_response(request: HttpRequest, *, closed: bool) -> HttpResponse:
    """Answer one request of the console's prefix; ``closed`` says whether the deployment gate is."""
    from .deployment_client import AgentClient, AgentError

    request.get_host()  # An unknown Host is refused (400) before anything else.
    if not closed:
        return _finish(request, HttpResponseRedirect(OPEN_GATE_URL))  # The platform's pages work: use them.
    if request.path_info == PREFIX.rstrip("/"):
        return _finish(request, HttpResponseRedirect(PREFIX))
    if request.method not in ("GET", "HEAD", "POST"):
        return notice(request, 405)
    form: dict[str, str] = {}
    if request.method == "POST":
        fields = _form(request)
        if isinstance(fields, int):
            return notice(request, fields)
        form = fields
    query = request.META.get("QUERY_STRING") or ""
    try:
        client = AgentClient(
            getattr(settings, "SKELETON_AGENT_SOCKET", None), getattr(settings, "SKELETON_AGENT_TOKEN_FILE", None)
        )
        value = client.rescue_exchange(
            method="POST" if request.method == "POST" else "GET",
            path=request.path_info + (f"?{query}" if query else ""),
            form=form,
            cookie=request.COOKIES.get(COOKIE, "")[:2048],
            secure=request.is_secure(),
        )
    except AgentError as error:
        return notice(request, {"not_found": 404, "invalid_rescue_request": 400}.get(error.code, 503))
    return _checked(request, value)
