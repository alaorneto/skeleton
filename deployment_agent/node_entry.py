"""The entry of a new server (#1530, ADR 0002): what the agent serves before it belongs to an instance.

With ``compose.node.yaml`` and no variable, the agent has no database, no release and no configuration.
It answers only ``POST /node-entry/exchange`` on its control socket: the pages of ``/node-entry/``, which
the launcher relays from the web port, as it does with the rescue console. They ask for:

1. The **first-access token**, printed in this agent's log at the start, as in the setup: whoever reads
   the server's log owns the server. It opens one browser session, kept in memory only.
2. The **address** of the instance and the **code** shown on its Nós page. The agent makes a key pair and
   asks to join over HTTPS, with the certificate checked and no redirect followed. The code never leaves
   this process: only its selector and a digest of it go out.
3. Both screens show the **fingerprint** of the new key. After the approval, the agent opens the sealed
   package, tests the database, Redis and the attachments **from this server**, writes everything in
   its private files and says that it arrived. It then starts again as a follower
   (``joined_environment``), and installs the release the instance runs.

The code is worth every secret of the instance, so the pages only take it over HTTPS or from a local
address (an SSH tunnel). Nothing received is logged, shown or kept when the entry fails.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import secrets
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from skeleton_protocol import joining

from . import joins, prepare, probes, rescue, sealing
from .instance_config import LocalCopy, Values
from .server import ControlHandler
from .storage import AgentError, atomic_bytes, atomic_json, log_internal_error
from .types import JSON

PREFIX = "/node-entry/"
COOKIE = "skeleton_node_entry"
TITLE = "Entrar numa instância"
TOKEN_TTL_S = 24 * 3600
POLL_S = 3.0
REQUEST_TIMEOUT_S = 15.0
CONFIRM_ATTEMPTS = 10
MAX_ANSWER_BYTES = 1024 * 1024
PUBLISHER_FILE = "node-publisher.pub.pem"
STEPS = ("Entrada aprovada", "Banco de dados", "Redis", "Anexos", "Instalação da versão", "Site no ar")
# Where each stage of ``joining.STAGES`` is in STEPS.
POSITION = {"received": 1, "database": 1, "cache": 2, "files": 3, "configuration": 4, "release": 4}
SENTENCES = {
    "join_refused": (
        "A instância não aceitou o pedido: o código está errado, venceu, já foi usado ou foi cancelado. "
        "Gere outro código na página Nós."
    ),
    "join_address": "Informe o endereço da instância com https://, só com o nome do site, como aparece na página Nós.",
    "join_redirected": "O endereço leva a outro. Informe o endereço final da instância, como aparece na página Nós.",
    "join_certificate": (
        "O certificado da instância não foi reconhecido por este servidor. Se ele é de uma CA privada, informe o "
        "arquivo dela em SKELETON_NODE_ENTRY_CA_FILE."
    ),
    "join_ca_file": (
        "O arquivo de SKELETON_NODE_ENTRY_CA_FILE não pôde ser lido como certificado. Confira se ele está no formato "
        "PEM e se todos podem lê-lo (chmod 644)."
    ),
    "join_unreachable": "Este servidor não alcançou a instância. Confira o endereço e a saída HTTPS deste servidor.",
    "join_rate_limited": "Muitas tentativas a partir deste endereço. Aguarde um minuto e tente de novo.",
    "join_code": "O código tem cinco grupos de quatro caracteres. Copie-o de novo da página Nós.",
    "node_join_package_invalid": (
        "Os dados recebidos não puderam ser lidos. Confira se este servidor usa a imagem mais nova e gere outro código."
    ),
    "node_join_database_unreachable": (
        "Este servidor não alcançou o banco de dados da instância. Libere a rede entre os dois e gere outro código."
    ),
    "node_join_cache_unreachable": (
        "Este servidor não alcançou o Redis da instância. Libere a rede entre os dois e gere outro código."
    ),
    "node_join_files_unreachable": (
        "Este servidor não alcançou o serviço S3 dos anexos. Libere a saída para ele e gere outro código."
    ),
    "node_join_files_local": (
        "Este servidor não vê a pasta de anexos da instância. Monte o volume compartilhado em SKELETON_FILES_SOURCE, "
        "suba os containers de novo e gere outro código."
    ),
    "node_join_configuration_unreadable": (
        "A configuração recebida não pôde ser aberta com a chave da instância. Gere outro código."
    ),
    "node_join_write_failed": (
        "Este servidor não conseguiu gravar a configuração. Confira o espaço e as permissões dos volumes."
    ),
    "node_join_failed": "A entrada parou por um erro inesperado. O log do serviço agent diz a classe do erro.",
}


class EntryRefused(AgentError):
    """Said only on this server's own screen (``SENTENCES``): the platform's pages never see these codes."""


# --------------------------------------------------------------------------- the instance, over HTTPS


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # The code was typed for one address: no other gets anything.


class Instance:
    """The public address of the instance: four JSON routes under ``/node-join/``."""

    def __init__(self, address: str, ca_file: str | None = None) -> None:
        text = address.strip()
        text = text if "://" in text else f"https://{text}"
        try:
            parts = urlsplit(text)
            host, port = parts.hostname or "", parts.port
        except ValueError:
            raise EntryRefused("join_address") from None
        if (
            parts.scheme != "https"
            or not host
            or not host.isascii()
            or parts.username is not None
            or parts.query
            or parts.fragment
            or parts.path.strip("/")
        ):
            raise EntryRefused("join_address")
        name = f"[{host}]" if ":" in host else host
        self.host = name if port in (None, 443) else f"{name}:{port}"
        context = ssl.create_default_context()
        try:
            if ca_file and Path(ca_file).is_file() and Path(ca_file).read_bytes().strip():
                context.load_verify_locations(cafile=ca_file)
        except OSError:  # Not readable by the agent's user, or not a certificate (ssl.SSLError).
            raise EntryRefused("join_ca_file") from None
        self._open = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=context)).open

    def call(self, action: str, body: JSON) -> JSON:
        request = urllib.request.Request(  # noqa: S310 - always https (checked in __init__)
            f"https://{self.host}/node-join/{action}/",
            data=json.dumps({"v": joining.VERSION, **body}).encode("ascii"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._open(request, timeout=REQUEST_TIMEOUT_S) as response:
                payload = response.read(MAX_ANSWER_BYTES + 1)
            value = json.loads(payload) if len(payload) <= MAX_ANSWER_BYTES else None
        except urllib.error.HTTPError as error:
            error.close()
            if 300 <= error.code < 400:
                raise EntryRefused("join_redirected") from None
            codes = {403: "join_refused", 404: "join_refused", 429: "join_rate_limited"}
            raise EntryRefused(codes.get(error.code, "join_unreachable")) from None
        except urllib.error.URLError as error:
            untrusted = isinstance(error.reason, ssl.SSLCertVerificationError)
            raise EntryRefused("join_certificate" if untrusted else "join_unreachable") from None
        except (OSError, ValueError):
            raise EntryRefused("join_unreachable") from None
        if not isinstance(value, dict) or not isinstance(value.get("state"), str):
            raise EntryRefused("join_unreachable")
        return value


# --------------------------------------------------------------------------- the package


def _text(value: Any, *, empty: bool = True, limit: int = 65536) -> str:
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or (not empty and not value):
        raise AgentError("node_join_package_invalid")
    return value


def checked_package(raw: bytes) -> JSON:
    """The package in a closed shape: a different version of it, or anything odd, is refused whole."""
    from .bootstrap import APP_VARIABLES
    from .coordination import NODE_ID

    try:
        value = json.loads(raw)
        if set(value) != {
            "v", "node_id", "keys", "coordination_url", "ca", "features", "public_host", "publisher", "revision",
            "settings", "files_marker",
        } or value["v"] != joins.PACKAGE_VERSION:  # fmt: skip
            raise ValueError
        if not NODE_ID.fullmatch(value["node_id"]) or not value["keys"] or type(value["revision"]) is not int:
            raise ValueError
        if set(value["features"]) != set(APP_VARIABLES) or set(value["publisher"]) != {"id", "key_pem", "source"}:
            raise ValueError
        for item in (*value["keys"], value["coordination_url"], *value["publisher"].values()):
            _text(item, empty=False)
        for item in (value["ca"], value["public_host"], value["files_marker"], *value["features"].values()):
            _text(item)
        if "PRIVATE KEY" in value["ca"] or "PRIVATE KEY" in value["publisher"]["key_pem"]:
            raise ValueError
        for key, item in value["settings"].items():
            _text(key, empty=False, limit=100)
            _text(item[0])
            if len(item) != 2 or not isinstance(item[1], bool):
                raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        raise AgentError("node_join_package_invalid") from None
    return dict(value)


@dataclass
class Place:
    """Where a joined server keeps what it received: its private volume and the instance volume."""

    private: Path
    copy: LocalCopy
    files_root: Path

    @classmethod
    def of(cls, environ: Mapping[str, str]) -> Place:
        return cls(
            Path(environ.get("SKELETON_AGENT_PRIVATE") or "/agent/private"),
            LocalCopy(Path(environ["SKELETON_INSTANCE_DB"]), Path(environ["SKELETON_INSTANCE_KEY_FILE"])),
            Path(environ.get("SKELETON_FILES_ROOT") or "/files"),
        )

    def receive(self, package: JSON, stage: Callable[[str], None]) -> None:
        """Test from here everything the node will use, then keep it. The caller erases it on a failure."""
        from skeleton_protocol.instance import crypto

        try:
            # Before the key: a crash from here on is an entry to do again, not a first node (``pending``).
            atomic_json(self.private / joins.JOINED_FILE, {"state": "joining"}, 0o600)
            crypto.write_keys(self.copy.key_path, [key.encode("ascii") for key in package["keys"]])
            self.copy.write_ca(package["ca"])
            values: Values = {key: (value, secret) for key, (value, secret) in package["settings"].items()}
        except (OSError, UnicodeError):
            raise AgentError("node_join_write_failed") from None
        try:
            plain = self.copy.plain(values)
        except (AgentError, ValueError):
            raise AgentError("node_join_configuration_unreadable") from None
        stage("database")
        try:
            prepare.check_credential(package["coordination_url"])
            probes.check_database(plain.get("database_url", ""))
        except AgentError:
            raise AgentError("node_join_database_unreachable") from None
        stage("cache")
        if plain.get("cache_url"):
            probes.check_cache(plain["cache_url"], code="node_join_cache_unreachable")
        stage("files")
        if plain.get("files_backend") == "s3":
            probes.check_s3(plain.get("files_s3_endpoint"), plain.get("files_s3_region"))
        elif not package["files_marker"] or prepare.read_marker(self.files_root) != package["files_marker"]:
            raise AgentError("node_join_files_local")
        stage("configuration")
        try:
            self.copy.write(values, package["revision"], package["ca"])
            atomic_bytes(self.private / PUBLISHER_FILE, package["publisher"]["key_pem"].encode("ascii"), 0o600)
            state = {key: package[key] for key in ("node_id", "coordination_url", "features", "public_host")}
            publisher = {key: package["publisher"][key] for key in ("id", "source")}
            atomic_json(self.private / joins.JOINED_FILE, {"state": "joined", **state, "publisher": publisher}, 0o600)
        except (OSError, UnicodeError):
            raise AgentError("node_join_write_failed") from None

    def erase(self) -> None:
        """Nothing of an entry that failed stays: neither a secret nor a file that says the node joined."""
        database = self.copy.database
        for path in (
            self.copy.key_path,
            database,
            *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal")),
            self.private / joins.JOINED_FILE,
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                log_internal_error(error)


def node_environment(environ: Mapping[str, str]) -> Mapping[str, str]:
    """The variables this start uses: the container's own on a candidate, else what the instance said."""
    if environ.get("SKELETON_MIGRATION_DATABASE_URL"):
        return environ  # Configured on the server, even one that once joined by the screen.
    private = Path(environ.get("SKELETON_AGENT_PRIVATE") or "/agent/private")
    state = joins.joined_state(private)
    if state is None:
        return environ
    if environ.get("SKELETON_AGENT_DB_PASSWORD"):
        state = joins.recover_credential(private, state, environ["SKELETON_AGENT_DB_PASSWORD"])
    return joined_environment(environ, state)


def joined_environment(environ: Mapping[str, str], state: JSON) -> dict[str, str]:
    """The container's variables with what the instance said when this server joined: always a follower."""
    private = Path(environ.get("SKELETON_AGENT_PRIVATE") or "/agent/private")
    return {
        **environ,
        **state["features"],
        "SKELETON_NODE_ID": state["node_id"],
        "SKELETON_AGENT_ROLE": "follower",
        "SKELETON_CLUSTER_PREFERRED": "",
        "SKELETON_COORDINATION_DATABASE_URL": state["coordination_url"],
        "SKELETON_PUBLIC_HOST": state["public_host"],
        "SKELETON_AGENT_PUBLISHER": state["publisher"]["id"],
        "SKELETON_AGENT_PUBLISHER_KEY": str(private / PUBLISHER_FILE),
        "SKELETON_AGENT_SOURCE": state["publisher"]["source"],
    }


# --------------------------------------------------------------------------- the pages


@dataclass
class View:
    """What the page shows; replaced whole at each step."""

    step: str = "form"  # form, waiting, working, joined
    host: str = ""
    fingerprint: str = ""
    position: int = 0
    error: str = ""


@dataclass
class NodeEntry:
    """One entry at a time, in one browser session."""

    environ: Mapping[str, str]
    restart: Callable[[], None]
    connect: Callable[[str, str | None], Any] = Instance
    sleep: Callable[[float], None] = time.sleep
    view: View = field(default_factory=View)
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    worker: threading.Thread | None = None

    def __post_init__(self) -> None:
        self.place = Place.of(self.environ)
        self._lock = threading.Lock()
        self._token = hashlib.sha256(self.token.encode()).digest()
        self._until = time.time() + TOKEN_TTL_S
        self._session, self._csrf = "", ""
        self._round = 0  # Changes when the person gives up: the worker of the old request then stops.

    def announce(self) -> None:
        print(
            "[skeleton node entry] Este servidor ainda não faz parte de uma instância.\n"
            f"[skeleton node entry] Token de primeiro acesso (uso único, vale 24 h): {self.token}\n"
            f"[skeleton node entry] Abra {PREFIX} neste servidor, por HTTPS ou por um túnel SSH, e informe o token.",
            file=sys.stderr,
            flush=True,
        )
        self.token = ""

    # ------------------------------------------------------------------ requests

    def exchange(self, body: Any) -> JSON:
        """One relayed browser request, in the shape of ``/rescue/exchange`` plus ``local``."""
        local = body.pop("local", False) is True if isinstance(body, dict) else False
        request = rescue.parse_request(body, prefix=PREFIX)
        if not request.secure and not local:
            return self._insecure()
        if request.method == "GET":
            if request.route:
                return rescue.page(404, TITLE, f"<section><h1>{TITLE}</h1><p>Página não encontrada.</p></section>")
            return self._page() if self._known(request.cookie) else self._token_form()
        if request.route == "token":
            return self._enter(request)
        if not self._known(request.cookie):
            return self._token_form("Sua sessão terminou. Reinicie o serviço agent para receber outro token.", 403)
        if not hmac.compare_digest(request.form.get("csrf", "").encode(), self._csrf.encode()):
            return self._redirect()
        if request.route == "join":
            return self._ask(request.form.get("address", ""), request.form.get("code", ""))
        if request.route == "give-up":
            with self._lock:
                if self.view.step == "waiting":
                    self._round += 1
                    self.view = View()
        return self._redirect()

    def _known(self, cookie: str) -> bool:
        return bool(self._session) and hmac.compare_digest(cookie.encode(), self._session.encode())

    def _enter(self, request: rescue.Request) -> JSON:
        supplied = hashlib.sha256(request.form.get("token", "").strip().encode()).digest()
        with self._lock:
            if not self._token or time.time() > self._until or not hmac.compare_digest(supplied, self._token):
                return self._token_form(
                    "Token inválido, já usado ou vencido. Reinicie o serviço agent para receber outro no log.", 403
                )
            self._token = b""
            self._session, self._csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(18)
        cookie = f"{COOKIE}={self._session}; Path={PREFIX}; HttpOnly; SameSite=Strict"
        return self._redirect(cookie=cookie + ("; Secure" if request.secure else ""))

    def _ask(self, address: str, code: str) -> JSON:
        """Show the request to the instance now, so a wrong value is said on the form; then wait in a thread."""
        with self._lock:
            if self.view.step != "form":
                return self._redirect()
            try:
                instance = self.connect(address, self.environ.get("SKELETON_NODE_ENTRY_CA_FILE"))
                normalized = joining.normalize(code)
                if normalized is None:
                    raise EntryRefused("join_code")
                selector, proof = joining.split(normalized)
                self.place.private.mkdir(parents=True, exist_ok=True, mode=0o700)
                public = sealing.node_public_of(sealing.node_private(self.place.private, renew=True))
                instance.call(
                    "request",
                    {"selector": selector, "proof": proof, "public_key": public, "agent_version": _version()},
                )
            except AgentError as error:
                self.view = View(error=error.code)
                return self._form(address, status=403)
            except OSError as error:
                log_internal_error(error)
                self.view = View(error="node_join_write_failed")
                return self._form(address, status=503)
            self.view = View(
                "waiting", instance.host, joining.fingerprint(selector, sealing.public_bytes(public)), 0, ""
            )
            self.worker = threading.Thread(
                target=self._follow, args=(instance, selector, proof, self._round), daemon=True, name="node-entry"
            )
            self.worker.start()
        return self._redirect()

    # ------------------------------------------------------------------ the entry itself

    def _follow(self, instance: Any, selector: str, proof: str, turn: int) -> None:
        """Wait for the approval, receive, test, keep and confirm; any failure goes back to the form."""
        who = {"selector": selector, "proof": proof}
        received = False
        try:
            sealed = self._approved(instance, who, turn)
            if sealed is None:
                return
            with self._lock:
                if turn != self._round:
                    return
                self.view = View("working", instance.host, self.view.fingerprint, 1)
            received = True
            try:
                private = sealing.node_private(self.place.private)
                raw = sealing.unseal(private, sealed, joins.package_context(selector))
            except AgentError:
                raise AgentError("node_join_package_invalid") from None
            self.place.receive(checked_package(raw), lambda stage: self._stage(instance, who, stage))
            self._confirm(instance, who)
        except Exception as error:  # noqa: BLE001 - whatever happens, the person sees a sentence and may try again
            if not isinstance(error, AgentError):
                log_internal_error(error)
            code = error.code if isinstance(error, AgentError) and error.code in SENTENCES else "node_join_failed"
            if received:
                self.place.erase()
                self._report(instance, who, self._current, code if code in joining.ERRORS else "node_join_failed")
            with self._lock:
                if turn == self._round:
                    self.view = View(host=instance.host, error=code)
            return
        self.view = View("joined", instance.host, "", POSITION["release"])
        self.restart()

    _current = "received"

    def _approved(self, instance: Any, who: JSON, turn: int) -> str | None:
        """The sealed package; None when the person gave up here. A refusal means the code ended there."""
        deadline = time.monotonic() + 2 * joining.CODE_TTL_S
        while time.monotonic() < deadline:
            self.sleep(POLL_S)
            if turn != self._round:
                return None
            try:
                answer = instance.call("status", who)
            except AgentError as error:
                if error.code == "join_refused":
                    raise
                continue  # The network, a restart of the instance or its rate limit: ask again.
            if answer["state"] == "approved" and isinstance(answer.get("sealed"), str):
                return str(answer["sealed"])
        raise EntryRefused("join_refused")

    def _stage(self, instance: Any, who: JSON, stage: str) -> None:
        self._current = stage
        self.view = View("working", instance.host, "", POSITION[stage])
        self._report(instance, who, stage)

    def _report(self, instance: Any, who: JSON, stage: str, error: str = "") -> None:
        try:
            instance.call("report", {**who, "stage": stage, "error": error})
        except AgentError:
            pass  # The other screen only loses a detail: this one shows it.

    def _confirm(self, instance: Any, who: JSON) -> None:
        for attempt in range(CONFIRM_ATTEMPTS):
            try:
                instance.call("confirm", who)
                return
            except AgentError as error:
                if error.code == "join_refused" or attempt == CONFIRM_ATTEMPTS - 1:
                    raise
            self.sleep(POLL_S)

    # ------------------------------------------------------------------ html

    def _redirect(self, *, cookie: str = "") -> JSON:
        headers = {"Location": PREFIX, **({"Set-Cookie": cookie} if cookie else {})}
        return {"status": 303, "headers": headers, "html": ""}

    def _insecure(self) -> JSON:
        return rescue.page(
            403,
            TITLE,
            f'<section><h1>{TITLE}</h1><p class="bad" role="alert">Esta tela só abre por HTTPS ou por um endereço local.'
            "</p><p>Ela recebe um código que dá acesso à instância. Use o endereço HTTPS deste servidor ou um túnel SSH "
            "até a porta do site e abra <code>http://localhost</code> com a porta do túnel.</p></section>",
        )

    def _token_form(self, error: str = "", status: int = 200) -> JSON:
        notice = f'<p class="bad" role="alert">{html.escape(error)}</p>' if error else ""
        return rescue.page(
            status,
            TITLE,
            f'<section><h1>{TITLE}</h1><p class="dim">Este servidor ainda não faz parte de uma instância.</p>{notice}'
            f'<form method="post" action="{PREFIX}token"><label for="token">Token de primeiro acesso</label>'
            '<input type="text" id="token" name="token" autocomplete="off" spellcheck="false" '
            'aria-describedby="token-help" required><p class="dim" id="token-help">Está no log do serviço agent deste '
            'servidor. Vale 24 horas.</p><div class="row"><button type="submit">Continuar</button></div></form>'
            '</section><section class="list"><h2>Onde encontrar o token</h2>'
            '<div class="item"><div><strong>Docker Compose</strong><code>docker compose logs agent</code></div></div>'
            '<div class="item"><div><strong>Painel</strong>Logs do serviço agent</div></div></section>',
        )

    def _page(self) -> JSON:
        view = self.view
        if view.step == "waiting":
            content = (
                f'<section class="now"><div><p class="label">Impressão deste servidor</p><h1>{view.fingerprint}</h1>'
                "<p>Abra a página Nós da instância e aprove só se ela mostrar a mesma impressão.</p></div></section>"
                f'<section><p>Pedido enviado para {html.escape(view.host)}.</p><p class="dim">Esta página se atualiza '
                f'sozinha.</p><form method="post" action="{PREFIX}give-up">{self._csrf_field()}<div class="row">'
                '<button type="submit" class="plain">Desistir</button></div></form></section>'
            )
            return rescue.page(200, "Compare a impressão", content, refresh=5)
        if view.step in ("working", "joined"):
            return progress_page(view.position)
        return self._form(view.host)

    def _csrf_field(self) -> str:
        return f'<input type="hidden" name="csrf" value="{self._csrf}">'

    def _form(self, address: str, *, status: int = 200) -> JSON:
        error, heading, button = self.view.error, TITLE, "Pedir entrada"
        text = "Informe os dois valores mostrados na página Nós."
        notice = ""
        if error:
            notice = f'<p class="bad" role="alert">{html.escape(SENTENCES[error])}</p>'
            if error in joining.ERRORS:
                heading, button = "Este servidor não entrou", "Tentar de novo"
                text = "Corrija a causa e use um código novo. Os outros nós não foram afetados."
        return rescue.page(
            status,
            heading,
            f'<section><h1>{heading}</h1><p class="dim">{text}</p>{notice}'
            f'<form method="post" action="{PREFIX}join">{self._csrf_field()}'
            '<label for="address">Endereço da instância</label><input type="text" id="address" name="address" '
            f'inputmode="url" autocomplete="off" spellcheck="false" value="{html.escape(address, quote=True)}" '
            'placeholder="https://" required><label for="code">Código de inclusão</label><input type="text" id="code" '
            'name="code" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-describedby="code-help" '
            'required><p class="dim" id="code-help">Gerado na página Nós da plataforma, em Incluir nó.</p>'
            f'<div class="row"><button type="submit">{button}</button></div></form></section>',
        )


def _version() -> str:
    from .selfupdate import agent_version

    return agent_version() or ""


def progress_page(position: int, problem: bool = False) -> JSON:
    """The steps of the entry; the same page before and after the agent starts again as a node."""
    rows = "".join(
        f'<div class="item"><div>{name}</div><span class="tag">'
        f"{'Feito' if index < position else 'Em andamento' if index == position else 'Falta'}</span></div>"
        for index, name in enumerate(STEPS)
    )
    now = STEPS[position] if position < len(STEPS) else "Pronto"
    text = (
        "Esta etapa falhou e será tentada de novo. O motivo está na página Nós da instância."
        if problem
        else "Pode levar alguns minutos. Esta página se atualiza sozinha."
    )
    content = (
        f'<section class="now"><div><p class="label">Agora</p><h1>{now}</h1><p>{text}</p></div></section>'
        f'<section class="list"><h2>Etapas</h2>{rows}</section>'
    )
    return rescue.page(200, "Entrando na instância", content, refresh=5)


def joined_exchange(service: Any, body: Any) -> JSON:
    """``/node-entry/`` on a node that already belongs: only how far it got, for whoever left the page open.

    Without a session to check, it says nothing of the instance: neither its address nor a version.
    """
    if isinstance(body, dict):
        body.pop("local", None)
    rescue.parse_request(body, prefix=PREFIX)
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or coordinator.copy is None or coordinator.settings.candidate:
        raise AgentError("not_found", 404)
    installed = (Path(service.store.root) / "active.json").exists()
    return progress_page(POSITION["release"] + installed, problem=coordinator.agent_problem is not None)


# --------------------------------------------------------------------------- the server


class EntryHandler(ControlHandler):
    """The control socket of a server that has not joined: one route."""

    def dispatch(self) -> Any:
        self.authenticate()
        if (self.command, self.path) != ("POST", "/node-entry/exchange"):
            raise EntryRefused("node_not_joined", 409)
        return self.server.entry.exchange(self.body())


def serve_entry(environ: Mapping[str, str]) -> int:
    """Serve the entry until the server joins (exit 75: started again as a node) or a signal."""
    from .bootstrap import agent_code, control_token
    from .selfupdate import RESTART_EXIT_CODE, confirm_start
    from .server import bind_control
    from .storage import hold_agent_lock

    control = Path(environ.get("SKELETON_CONTROL") or "/control")
    state = Path(environ.get("SKELETON_AGENT_STATE") or "/agent/state")
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    code = agent_code(environ)
    config = {
        "socket_path": str(control / "agent.sock"),
        "token_file": str(control / "agent.token"),
        "storage_root": str(state),
        "agent_root": str(code) if code is not None else None,
    }
    control_token(control / "agent.token")
    hold_agent_lock(config)
    server = bind_control(config, EntryHandler)
    server.service = SimpleNamespace(config=config)  # type: ignore[assignment]
    entry = NodeEntry(environ, server.request_restart)
    server.entry = entry
    confirm_start(config)
    entry.announce()
    try:
        server.serve_forever()
    finally:
        server.server_close()
        Path(config["socket_path"] or "").unlink(missing_ok=True)
    return RESTART_EXIT_CODE if server.restart_requested else 0


def pending(environ: Mapping[str, str]) -> bool:
    """Whether this start is the entry: no owner credential, and never joined (or taken off the instance)."""
    if environ.get("SKELETON_MIGRATION_DATABASE_URL"):
        return False
    private = Path(environ.get("SKELETON_AGENT_PRIVATE") or "/agent/private")
    if joins.joined_state(private) is not None:
        return False
    # The first node without its owner variable by mistake: its volume has the key of the instance, which
    # an entry would replace. The start then fails and names the variable.
    return (private / joins.JOINED_FILE).exists() or not Path(environ["SKELETON_INSTANCE_KEY_FILE"]).exists()


__all__ = ["NodeEntry", "joined_exchange", "node_environment", "pending", "serve_entry"]
