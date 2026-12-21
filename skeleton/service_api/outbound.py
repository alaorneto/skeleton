"""OutboundService: HTTPS from an app to the hosts its manifest declares (#1201).

An app talks to a provider (messaging, payments, a city hall) only through this service, and only
to a host listed in ``runtime.outbound_hosts`` of its own manifest: exact DNS names, never a
wildcard, with the port 443 unless the entry names another. Any other host is refused before
the name is resolved. The request itself goes through ``skeleton.common.outbound_http``, which
keeps every protection it has: HTTPS only on the allowed ports, public addresses only (SSRF),
redirects returned as plain 3xx answers and never followed, bounded time and a bounded body.

The call never runs while a page is drawn: inside an HTTP request it is refused
(``outbound_in_request``), so a provider that takes seconds never holds a page (``skeleton.W062``
already warns statically). Call it from a job, an event consumer or a command; a refused
destination is final (``refused:<code>``), a network failure is ``Unavailable`` and the job retries.
Neither the body nor the headers are ever logged.

Since 0.36.0 (#1450) a request may present a client certificate (``ClientCertificate``) to a host
that asks for mutual TLS, such as the national NFS-e issuer: the app brings the chain and the key
from its own vault; the core keeps neither.

``transport`` is the single seam tests replace (``skeleton.testing.outbound.outbound_double``);
production never changes it.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import Forbidden, InvalidInput, Unavailable

METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
DEFAULT_RESPONSE_BYTES = 64 * 1024
# A job may take a file of a declared host up to 16 MiB (#1463); the default stays small.
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
# A job may send its own file of up to 16 MiB (#1469: a recording to transcribe); before, 1 MiB.
MAX_REQUEST_BYTES = 16 * 1024 * 1024
# The whole exchange, in seconds. A job may wait longer for a provider that works before it answers
# (#1480: a language model); below the default limit of a job (300 s).
DEFAULT_TIMEOUT_SECONDS = 20
MAX_TIMEOUT_SECONDS = 240
# The database keeps the job's transaction this much longer than the call.
IDLE_MARGIN_SECONDS = 30
MAX_HEADERS = 50
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}\Z")
MAX_PEM_CHARS = 64 * 1024


@dataclass(frozen=True, slots=True)
class ClientCertificate:
    """A client certificate for mutual TLS (#1450): the PEM chain (the entity's certificate first) and its key.

    The key is PEM, not encrypted. It lives only in the caller's memory and, for the handshake, in
    an owner-only temporary file removed before the connection; its ``repr`` never shows it.
    """

    certificate_chain_pem: str
    private_key_pem: str

    def __repr__(self) -> str:
        return "ClientCertificate(certificate_chain_pem=..., private_key_pem=<hidden>)"


def _client_certificate(value: Any) -> tuple[bytes, bytes] | None:
    if value is None:
        return None
    invalid = InvalidInput({"client_certificate": [gettext("Certificado de cliente inválido.")]})
    if not isinstance(value, ClientCertificate):
        raise invalid
    chain, key = value.certificate_chain_pem, value.private_key_pem
    if (
        not isinstance(chain, str)
        or not isinstance(key, str)
        or not 0 < len(chain) <= MAX_PEM_CHARS
        or not 0 < len(key) <= MAX_PEM_CHARS
        or "-----BEGIN CERTIFICATE-----" not in chain
        or not re.search(r"-----BEGIN (RSA |EC )?PRIVATE KEY-----", key)
        or "ENCRYPTED" in key
    ):
        raise invalid
    try:
        return chain.encode("ascii"), key.encode("ascii")
    except UnicodeEncodeError:
        raise invalid from None


@dataclass(frozen=True, slots=True)
class OutboundResponse:
    """The provider's answer: status, headers (lowercase names) and the body, possibly cut at the limit.

    The body crosses the boundary in base64 (bytes are not a service type); ``content()``,
    ``text()`` and ``json()`` read it. A 3xx is returned as it came: redirects are never followed.
    """

    status: int
    headers: tuple[tuple[str, str], ...]
    body_base64: str
    truncated: bool

    def header(self, name: str) -> str:
        wanted = name.lower()
        return next((value for key, value in self.headers if key == wanted), "")

    def content(self) -> bytes:
        return base64.b64decode(self.body_base64)

    def text(self) -> str:
        return self.content().decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content() or b"null")


def _default_transport(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    body: bytes | None,
    max_response_bytes: int,
    client_certificate: tuple[bytes, bytes] | None = None,
    timeout_seconds: int | None = None,
) -> Any:
    from skeleton.common import outbound_http

    return outbound_http.request(
        method,
        url,
        headers=headers,
        body=body,
        max_response_bytes=max_response_bytes,
        client_certificate=client_certificate,
        total_timeout=timeout_seconds,
    )


transport = _default_transport


def _caller_app() -> str:
    from .applications import calling_app_label

    caller = calling_app_label()
    if caller is None:
        raise Forbidden(gettext("Só uma app registrada chama serviços externos."), code="caller_not_app")
    return caller


def _require_enabled(app_label: str) -> None:
    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        raise Unavailable() from None


def _destination(url: Any, declared: tuple[tuple[str, int], ...]) -> str:
    """The URL when its host and port are declared; refused before any name resolution."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise InvalidInput({"url": [gettext("Informe a URL do serviço.")]})
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise Forbidden(gettext("URL inválida."), code="refused:invalid_url") from None
    host = (parts.hostname or "").lower()
    default = 80 if parts.scheme == "http" else 443
    if not host or (host, port if port is not None else default) not in declared:
        raise Forbidden(
            gettext("O host não está em runtime.outbound_hosts do manifesto da app."), code="refused:host_not_declared"
        )
    return url


def _headers(value: Any) -> dict[str, str]:
    items = list(value.items()) if isinstance(value, Mapping) else list(value or ())
    if len(items) > MAX_HEADERS:
        raise InvalidInput({"headers": [gettext("Cabeçalhos demais.")]})
    result = {}
    for item in items:
        if not isinstance(item, tuple | list) or len(item) != 2:
            raise InvalidInput({"headers": [gettext("Use pares de nome e valor.")]})
        name, text = item
        if (
            not isinstance(name, str)
            or not _HEADER_NAME.fullmatch(name)
            or not isinstance(text, str)
            or len(text) > 8192
            or any(character in text for character in "\r\n\x00")
        ):
            raise InvalidInput({"headers": [gettext("Cabeçalho inválido.")]})
        result[name] = text
    return result


def _body(value: Any) -> bytes | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.encode("utf-8")
    if not isinstance(value, bytes) or len(value) > MAX_REQUEST_BYTES:
        raise InvalidInput({"body": [gettext("Corpo inválido ou acima de 16 MiB.")]})
    return value


class OutboundService(ServiceAPI):
    """HTTPS requests of the calling app to the hosts its manifest declares."""

    @service_method(read_only=False, since="0.22.0", allow_system=True)
    def request(
        self,
        *,
        actor: AbstractBaseUser | None,
        method: str,
        url: str,
        headers: Mapping[str, str] | tuple[tuple[str, str], ...] = (),
        body: bytes | str | None = None,
        max_response_bytes: int = DEFAULT_RESPONSE_BYTES,
        client_certificate: ClientCertificate | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> OutboundResponse:
        """Send one request of the calling app to a host of its ``runtime.outbound_hosts``.

        ``max_response_bytes`` vai até 16 MiB (desde 0.40.0, #1463; antes, 1 MiB), para o arquivo que
        um job baixa; o padrão continua 64 KiB. O corpo enviado vai até 16 MiB (desde 0.40.0, #1469;
        antes, 1 MiB), para o arquivo da app que um job manda ao provedor.
        ``client_certificate`` (desde 0.36.0, #1450) apresenta o certificado de cliente no handshake
        TLS de um host que pede TLS mútuo; a chave nunca é gravada nem registrada.
        ``timeout_seconds`` (desde 0.40.0, #1480) é o prazo da troca inteira, de 1 a 240 segundos, para
        o provedor que só responde depois de um trabalho longo; o padrão continua 20. Numa chamada
        longa, a transação do job segue aberta no banco até a resposta.

        Autorização: a app chamadora, ativa na organização, e só os hosts (e portas) que o
        manifesto dela declara; recusada durante uma requisição HTTP (chame de um job, consumidor
        ou comando). Em ``system_context``, ``actor=None``.
        Erros: Forbidden ``refused:host_not_declared`` para host fora da lista (antes do DNS),
        ``refused:<código>`` para destino recusado pelo cliente de saída (``scheme``, ``port``,
        ``blocked_address``, ``unresolvable``, ``invalid_url``), ``outbound_in_request`` dentro de
        uma requisição e ``caller_not_app`` fora de uma app; InvalidInput para método, cabeçalho,
        corpo, limite, prazo ou certificado de cliente inválidos (o ``ssl`` recusou o par: sem detalhe);
        Unavailable com app desativada ou falha de rede
        (``network_error``, com nova tentativa do job).
        Efeitos: uma requisição HTTPS ao provedor (efeito externo, pelo menos uma vez quando o job
        repete); nada é gravado e nada do corpo ou dos cabeçalhos vai para o log.
        """
        from skeleton.common import outbound_http
        from skeleton.common.db import idle_transactions_allowed
        from skeleton.common.request_timing import current_timing
        from skeleton.system.app_registry import get_app

        if current_timing() is not None:
            raise Forbidden(
                gettext("Serviços externos são chamados por um job, nunca durante uma requisição."),
                code="outbound_in_request",
            )
        caller = _caller_app()
        _require_enabled(caller)
        if not isinstance(method, str) or method.upper() not in METHODS:
            raise InvalidInput({"method": [gettext("Método HTTP não permitido.")]})
        if type(max_response_bytes) is not int or not 0 < max_response_bytes <= MAX_RESPONSE_BYTES:
            raise InvalidInput({"max_response_bytes": [gettext("Use de 1 byte a 16 MiB.")]})
        if type(timeout_seconds) is not int or not 0 < timeout_seconds <= MAX_TIMEOUT_SECONDS:
            raise InvalidInput({"timeout_seconds": [gettext("Use de 1 a 240 segundos.")]})
        destination = _destination(url, get_app(caller).outbound_hosts)
        sent_headers, sent_body = _headers(headers), _body(body)
        identity = _client_certificate(client_certificate)
        extra: dict[str, Any] = {"client_certificate": identity} if identity is not None else {}
        waiting: Any = nullcontext()
        if timeout_seconds != DEFAULT_TIMEOUT_SECONDS:
            extra["timeout_seconds"] = timeout_seconds
        if timeout_seconds > DEFAULT_TIMEOUT_SECONDS:
            waiting = idle_transactions_allowed(milliseconds=(timeout_seconds + IDLE_MARGIN_SECONDS) * 1000)
        try:
            with waiting:
                response = transport(
                    method.upper(),
                    destination,
                    headers=sent_headers,
                    body=sent_body,
                    max_response_bytes=max_response_bytes,
                    **extra,
                )
        except outbound_http.ClientCertificateRejected:
            raise InvalidInput({"client_certificate": [gettext("Certificado de cliente inválido.")]}) from None
        except outbound_http.OutboundRequestRefused as exc:
            raise Forbidden(gettext("Destino recusado."), code=f"refused:{exc.code}") from None
        except outbound_http.OutboundRequestFailed:
            raise Unavailable(gettext("O serviço externo não respondeu."), code="network_error") from None
        return OutboundResponse(
            status=int(response.status),
            headers=tuple(sorted((str(name).lower(), str(value)) for name, value in dict(response.headers).items())),
            body_base64=base64.b64encode(bytes(response.body)).decode("ascii"),
            truncated=bool(response.truncated),
        )
