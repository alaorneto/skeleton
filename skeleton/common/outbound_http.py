"""The only way the core makes HTTP requests to addresses chosen by third parties (#49).

Webhook and push endpoints are URLs typed by tenants, so a naive client is an SSRF primitive:
it could reach the internal network, the cloud metadata service or the database. This client:

- accepts only ``https`` on allowed ports (``SKELETON_OUTBOUND_HTTP_PORTS``, default 443) and
  refuses credentials in the URL;
- resolves the name **once**, refuses the host if **any** address is not public (private,
  loopback, link-local, CGNAT, reserved, multicast, unspecified, IPv4-mapped/translated forms);
- connects to the address it validated, sending SNI and ``Host`` with the name, so a resolver
  that answers differently a second time (DNS rebinding) is never consulted again;
- never follows redirects and ignores proxy environment variables (``http.client`` reads
  none); resolves the name in 5 s, connects in 5 s and reads in 10 s per operation, ends the
  whole exchange within 20 s however slowly the destination answers (#224), and keeps at most
  64 KB of the response body. A job's caller may ask for a longer exchange, up to 240 s (#1480).

``SKELETON_OUTBOUND_HTTP_DEVELOPMENT_OVERRIDE`` lets a development instance (``DEBUG=True``)
call ``http://`` and private addresses, such as a local receiver; with ``DEBUG=False`` it is
refused at the first request.
"""

from __future__ import annotations

import concurrent.futures
import functools
import http.client
import ipaddress
import os
import shutil
import socket
import ssl
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.utils.translation import gettext

CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
DNS_TIMEOUT = 5.0
TOTAL_TIMEOUT = 20.0
TOTAL_TIMEOUT_CEILING = 240.0  # A job's long call (#1480), below the default limit of a job (300 s).
MAX_RESPONSE_BYTES = 64 * 1024
MAX_RESPONSE_BYTES_CEILING = 16 * 1024 * 1024  # The files a job takes (#1463).
DEFAULT_PORTS = (443,)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[..., Sequence[tuple[Any, ...]]]


class ClientCertificateRejected(Exception):  # noqa: N818 - named after what happened
    """``ssl`` refused the client certificate or its key (#1450); never carries their content."""


class OutboundRequestRefused(Exception):
    """The destination is not allowed; ``code`` says why (never retry the same URL)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class OutboundRequestFailed(Exception):
    """The allowed destination did not answer in time or broke the connection (retryable)."""

    def __init__(self, message: str, *, code: str = ""):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class OutboundResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes
    truncated: bool


@functools.lru_cache(maxsize=1)
def _tls_context() -> ssl.SSLContext:
    """The default client context (system CAs, hostname check), built once per process."""
    return ssl.create_default_context()


def _client_context(chain_pem: bytes, key_pem: bytes, base: ssl.SSLContext | None = None) -> ssl.SSLContext:
    """A context of its own for one request with a client certificate (#1450).

    ``ssl`` loads a certificate chain only from a file: the chain and the key go to owner-only
    files of a private temporary directory, are read and removed in this block, before any
    connection; nothing of them is logged or raised. ``base`` is for tests (a local CA).
    """
    context = base if base is not None else ssl.create_default_context()
    folder = tempfile.mkdtemp(prefix="skeleton-tls-")
    try:
        os.chmod(folder, 0o700)
        paths = []
        for name, data in (("chain.pem", chain_pem), ("key.pem", key_pem)):
            path = os.path.join(folder, name)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
            paths.append(path)
        try:
            context.load_cert_chain(certfile=paths[0], keyfile=paths[1])
        except (ssl.SSLError, ValueError, OSError):
            raise ClientCertificateRejected() from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return context


class _AbortableConnection:
    """Lets the deadline timer end a request that is stuck in the handshake, a send or a read.

    ``abort()`` runs in the timer thread. It only shuts the transport down, which makes the
    blocked call in the request thread fail or read end of stream; the request thread closes the
    socket (closing it here could hand its file descriptor to another connection while the
    request thread still uses it).
    """

    _abortable: Any = None
    aborted = False

    def abort(self) -> None:
        self.aborted = True
        sock = self._abortable
        if sock is not None:
            try:
                # The base-class call leaves an ``SSLSocket`` wrapped: only the transport goes down.
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except (OSError, TypeError, ValueError):
                pass


def blocked_address(address: Address) -> bool:
    """True for every address that is not a public unicast destination."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return blocked_address(address.ipv4_mapped)
        if address in _NAT64 or address.sixtofour is not None or address.teredo is not None:
            return True
    if isinstance(address, ipaddress.IPv4Address) and address in _CGNAT:
        return True
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    )


def _settings() -> tuple[tuple[int, ...], bool]:
    from django.conf import settings
    from django.core.exceptions import ImproperlyConfigured

    ports = tuple(getattr(settings, "SKELETON_OUTBOUND_HTTP_PORTS", DEFAULT_PORTS))
    override = bool(getattr(settings, "SKELETON_OUTBOUND_HTTP_DEVELOPMENT_OVERRIDE", False))
    if override and not settings.DEBUG:
        raise ImproperlyConfigured("SKELETON_OUTBOUND_HTTP_DEVELOPMENT_OVERRIDE is only for DEBUG instances.")
    return ports, override


DNS_MAX_WORKERS = 8
_dns_pool_lock = threading.Lock()
_dns_pool: concurrent.futures.ThreadPoolExecutor | None = None


def _dns_executor() -> concurrent.futures.ThreadPoolExecutor:
    """Bounded thread pool for ``getaddrinfo`` calls so slow resolvers cannot spawn unbounded threads (#899)."""
    global _dns_pool
    with _dns_pool_lock:
        if _dns_pool is None:
            _dns_pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=DNS_MAX_WORKERS, thread_name_prefix="outbound-dns"
            )
        return _dns_pool


def _resolve(host: str, port: int, resolver: Resolver, timeout: float) -> Sequence[tuple[Any, ...]]:
    """Run the resolver in a bounded worker pool: ``getaddrinfo`` has no timeout of its own (#224, #899)."""
    future = _dns_executor().submit(resolver, host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    try:
        answers: Sequence[tuple[Any, ...]] = future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise OutboundRequestFailed(gettext("O nome do destino não resolveu a tempo."), code="dns_timeout") from None
    except (OSError, UnicodeError) as exc:
        raise OutboundRequestRefused("unresolvable", gettext("O nome do destino não resolve.")) from exc
    return answers


def _addresses(host: str, port: int, resolver: Resolver, timeout: float = DNS_TIMEOUT) -> list[Address]:
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        return [literal]
    answers = _resolve(host, port, resolver, timeout)
    addresses = list(dict.fromkeys(ipaddress.ip_address(answer[4][0].split("%")[0]) for answer in answers))
    if not addresses:
        raise OutboundRequestRefused("unresolvable", gettext("O nome do destino não resolve."))
    return addresses


@dataclass(frozen=True)
class Destination:
    scheme: str
    host: str
    port: int
    target: str  # path and query sent on the request line
    address: Address  # first validated address (kept for callers inspecting a single IP)
    addresses: tuple[Address, ...] = ()  # all validated addresses tried in order (#899)


def validate_url(url: str, *, resolver: Resolver | None = None, timeout: float = DNS_TIMEOUT) -> Destination:
    """Parse, resolve and validate a URL; refuses before any connection is attempted."""
    ports, override = _settings()
    try:
        parts = urlsplit(url)
        raw_port = parts.port
    except ValueError as exc:
        raise OutboundRequestRefused("invalid_url", gettext("URL inválida.")) from exc
    allowed_schemes = {"https", "http"} if override else {"https"}
    if parts.scheme not in allowed_schemes:
        raise OutboundRequestRefused("scheme", gettext("Somente HTTPS é permitido."))
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise OutboundRequestRefused("invalid_url", gettext("A URL precisa de um host e não pode ter credenciais."))
    if raw_port == 0:
        raise OutboundRequestRefused("port", gettext("Porta de destino não permitida."))
    port = raw_port if raw_port is not None else (443 if parts.scheme == "https" else 80)
    if port not in ports and not override:
        raise OutboundRequestRefused("port", gettext("Porta de destino não permitida."))
    # Looked up at call time, so tests and callers may replace the module-level resolver.
    addresses = _addresses(parts.hostname, port, resolver or socket.getaddrinfo, timeout)
    if not override and any(blocked_address(address) for address in addresses):
        raise OutboundRequestRefused(
            "blocked_address", gettext("O destino aponta para um endereço interno ou reservado.")
        )
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return Destination(parts.scheme, parts.hostname, port, target, addresses[0], tuple(addresses))


def _connect_any(destination: Destination, port: int, connection: _AbortableConnection) -> socket.socket:
    """Try every validated address in order until one accepts the TCP connection (#899)."""
    candidates = destination.addresses or (destination.address,)
    last_error: OSError | None = None
    for address in candidates:
        if connection.aborted:
            raise OutboundRequestFailed(gettext("Prazo total da requisição excedido."))
        try:
            return socket.create_connection((str(address), port), timeout=CONNECT_TIMEOUT)
        except OSError as exc:
            last_error = exc
    assert last_error is not None  # noqa: S101 - candidates is non-empty
    raise last_error


class _PinnedHTTPSConnection(_AbortableConnection, http.client.HTTPSConnection):
    """HTTPS to a pre-validated address; SNI, certificate name and ``Host`` stay the URL's name."""

    def __init__(self, destination: Destination, context: ssl.SSLContext, read_timeout: float | None = None):
        super().__init__(destination.host, destination.port, timeout=CONNECT_TIMEOUT, context=context)
        self._destination = destination
        self._read_timeout = read_timeout
        self._context = context

    def connect(self) -> None:
        raw = _connect_any(self._destination, self.port, self)
        try:
            # The handshake is a separate step so the deadline timer can reach the socket during it.
            secured = self._context.wrap_socket(raw, server_hostname=self.host, do_handshake_on_connect=False)
            self._abortable = secured
            if self.aborted:
                raise OutboundRequestFailed(gettext("Prazo total da requisição excedido."))
            secured.do_handshake()
        except BaseException:
            raw.close()
            if self._abortable is not None:
                self._abortable.close()
            raise
        self.sock = secured
        self.sock.settimeout(self._read_timeout or READ_TIMEOUT)


class _PinnedHTTPConnection(_AbortableConnection, http.client.HTTPConnection):
    """Development override only: plain HTTP to the validated address."""

    def __init__(self, destination: Destination, read_timeout: float | None = None):
        super().__init__(destination.host, destination.port, timeout=CONNECT_TIMEOUT)
        self._destination = destination
        self._read_timeout = read_timeout

    def connect(self) -> None:
        self.sock = _connect_any(self._destination, self.port, self)
        self._abortable = self.sock
        self.sock.settimeout(self._read_timeout or READ_TIMEOUT)


def request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    resolver: Resolver | None = None,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
    client_certificate: tuple[bytes, bytes] | None = None,
    total_timeout: float | None = None,
) -> OutboundResponse:
    """Send one request to a validated destination; redirects come back as plain 3xx responses.

    ``client_certificate`` is ``(chain_pem, key_pem)`` for a destination that asks for mutual TLS
    (#1450); ``ClientCertificateRejected`` when ``ssl`` refuses the pair, before any connection.

    The exchange after name resolution (connection, TLS handshake, request, response headers and
    body) ends within ``TOTAL_TIMEOUT`` seconds, however slowly the destination answers; past it
    the request fails with ``OutboundRequestFailed``. Name resolution has ``DNS_TIMEOUT`` of its own.
    ``max_response_bytes`` (at most ``MAX_RESPONSE_BYTES_CEILING``) lets a caller with a fixed,
    trusted destination, such as a payment provider (#400), keep a larger body.
    ``total_timeout`` (at most ``TOTAL_TIMEOUT_CEILING``) replaces ``TOTAL_TIMEOUT`` for a destination
    that answers only after a long work, such as a language model (#1480); past the default, one
    read or send may take the whole of it.
    """
    if not 0 < max_response_bytes <= MAX_RESPONSE_BYTES_CEILING:
        raise ValueError("max_response_bytes out of range.")
    if total_timeout is not None and not 0 < total_timeout <= TOTAL_TIMEOUT_CEILING:
        raise ValueError("total_timeout out of range.")
    deadline = TOTAL_TIMEOUT if total_timeout is None else total_timeout
    read_timeout = deadline if deadline > TOTAL_TIMEOUT else READ_TIMEOUT
    destination = validate_url(url, resolver=resolver)
    connection: _PinnedHTTPSConnection | _PinnedHTTPConnection
    if destination.scheme == "https":
        context = _client_context(*client_certificate) if client_certificate is not None else _tls_context()
        connection = _PinnedHTTPSConnection(destination, context, read_timeout)
    else:
        connection = _PinnedHTTPConnection(destination, read_timeout)
    # ``CONNECT_TIMEOUT``/``READ_TIMEOUT`` bound each socket operation; this timer bounds their sum.
    timer = threading.Timer(deadline, connection.abort)
    timer.daemon = True
    timer.start()
    try:
        connection.request(method, destination.target, body=body, headers=dict(headers or {}))
        response = connection.getresponse()
        data = response.read(max_response_bytes + 1)
        if connection.aborted:
            # A shut down socket reads as end of stream: never report a cut answer as complete.
            raise OutboundRequestFailed(gettext("Prazo total da requisição excedido."))
        return OutboundResponse(
            status=response.status,
            headers={name.lower(): value for name, value in response.getheaders()},
            body=data[:max_response_bytes],
            truncated=len(data) > max_response_bytes,
        )
    except (OSError, http.client.HTTPException) as exc:
        if connection.aborted:
            raise OutboundRequestFailed(gettext("Prazo total da requisição excedido.")) from exc
        raise OutboundRequestFailed(
            gettext("Falha de rede com o destino: %(__name__)s.") % {"__name__": type(exc).__name__}
        ) from exc
    finally:
        timer.cancel()
        connection.close()


DOWNLOAD_TOTAL_TIMEOUT = 600.0
DOWNLOAD_CHUNK = 64 * 1024


@dataclass(frozen=True)
class OutboundDownload:
    status: int
    headers: Mapping[str, str]
    size: int  # bytes written to the sink (none for a non-200 answer)
    truncated: bool  # the body passed ``max_bytes``: the sink holds a partial copy, discard it


def download(
    url: str,
    sink: Any,
    *,
    headers: Mapping[str, str] | None = None,
    max_bytes: int,
    resolver: Resolver | None = None,
    total_timeout: float = DOWNLOAD_TOTAL_TIMEOUT,
) -> OutboundDownload:
    """Stream a large body (an installer, #606) into ``sink.write`` under the same destination rules.

    The same validation, pinning and refusal of redirects as ``request``; only the body bound
    (``max_bytes``) and the deadline of the whole exchange (``total_timeout``) are larger, because
    a release file is megabytes. Only a 200 answer is written; the caller verifies the hash.
    """
    if max_bytes <= 0 or total_timeout <= 0:
        raise ValueError("max_bytes and total_timeout must be positive.")
    destination = validate_url(url, resolver=resolver)
    connection: _PinnedHTTPSConnection | _PinnedHTTPConnection
    if destination.scheme == "https":
        connection = _PinnedHTTPSConnection(destination, _tls_context())
    else:
        connection = _PinnedHTTPConnection(destination)
    timer = threading.Timer(total_timeout, connection.abort)
    timer.daemon = True
    timer.start()
    try:
        connection.request("GET", destination.target, headers=dict(headers or {}))
        response = connection.getresponse()
        received = {name.lower(): value for name, value in response.getheaders()}
        size, truncated = 0, False
        if response.status == 200:
            while True:
                chunk = response.read(DOWNLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    truncated = True
                    break
                sink.write(chunk)
        if connection.aborted:
            raise OutboundRequestFailed(gettext("Prazo total da requisição excedido."))
        return OutboundDownload(status=response.status, headers=received, size=size, truncated=truncated)
    except (OSError, http.client.HTTPException) as exc:
        if connection.aborted:
            raise OutboundRequestFailed(gettext("Prazo total da requisição excedido.")) from exc
        raise OutboundRequestFailed(
            gettext("Falha de rede com o destino: %(__name__)s.") % {"__name__": type(exc).__name__}
        ) from exc
    finally:
        timer.cancel()
        connection.close()
