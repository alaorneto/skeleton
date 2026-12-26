"""The entrypoint of the application containers: run the agent's active release, obey its requests (#651).

``python -m deployment_agent.launcher --service web --control /control --state /control-state \\
    --releases-root /releases --active /releases/current --grace 120 -- {venv}/bin/gunicorn ...``

- Resolves the active pointer (a symbolic link the agent switches at cutover), refusing one that
  leaves the releases root, and runs the command with that release's virtualenv and the
  environment the agent gives a release (``SKELETON_PROJECT_ROOT``, ``SKELETON_DEPLOYMENT_INVENTORY``,
  ``STATIC_ROOT``, ``PYTHONPATH``). ``{release}``, ``{venv}`` and ``{python}`` in the command are
  replaced by the release path, its ``.venv`` and its Python.
- Waits while there is no active release (state ``waiting``) and starts as soon as there is one.
- Applies each request of ``<control>/<service>/request.json`` once (``deployment_agent.control``):
  ``stop`` sends SIGTERM to the child, waits up to ``--grace`` seconds (then SIGKILL) and stays
  stopped, also across a restart of the container; ``restart`` stops the child and starts the
  release the pointer names now. Malformed requests are logged and ignored.
- A child that exits on its own ends the launcher with the child's code, so the restart policy of
  the container applies.
- SIGTERM to the launcher (the container stopping) stops the child with the same grace.

The owner credential is never passed on: ``MIGRATION_DATABASE_URL`` is removed from the child's
environment even if the container had it. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # Run as a plain file inside the runtime image.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from deployment_agent.control import HEARTBEAT_SECONDS, SERVICE, read_json, valid_request, write_json
else:
    from .control import HEARTBEAT_SECONDS, SERVICE, read_json, valid_request, write_json

POLL_SECONDS = 0.5
STATUS_FILE = "status.json"  # Written by the agent in the control directory (#1006).
RESCUE_PATH = "/deployment-rescue/"  # The agent's rescue console, relayed by rescue_proxy (#1229).
REPLICATED = "replicated"
PHASES = {
    "rollback": "A atualização não deu certo e o sistema está voltando sozinho para a versão anterior.",
    "running": "A atualização está em andamento.",
    "back": "A atualização foi desfeita; o site volta na versão anterior em instantes.",
    "attention": "A atualização parou e espera uma decisão do administrador da plataforma.",
    "done": "A atualização terminou; o site volta em instantes.",
    "idle": "O site está em manutenção e volta em instantes.",
}


def public_phase(status: dict[str, Any] | None) -> str:
    """The phase a visitor sees, from the agent's public status (#1006)."""
    if not status:
        return "idle"
    state, stage = status.get("state"), status.get("stage")
    if state == "running" and stage == "auto_rollback_started":
        return "rollback"
    if state in ("queued", "running"):
        return "running"
    if state in ("cancelled", "restored"):
        return "back"
    if state in ("failed", "interrupted"):
        return "attention"
    if state == "succeeded":
        return "done"
    return "idle"


def maintenance_page(status: dict[str, Any] | None) -> bytes:
    """The page the web container answers while its service is stopped: plain HTML, no script."""
    import html

    phase = public_phase(status)
    stage = html.escape(str((status or {}).get("stage") or ""))
    detail = f"<p>Etapa: <code>{stage}</code></p>" if stage and phase in ("running", "rollback") else ""
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="refresh" content="15"><title>Em manutenção</title></head>'
        f"<body><main><h1>Em manutenção</h1><p>{html.escape(PHASES[phase])}</p>{detail}"
        '<p><a href="/deployment-status/">Andamento</a></p>'
        f'<p><a href="{RESCUE_PATH}" rel="nofollow">Sou administrador</a></p></main></body></html>'
    ).encode()


def rescue_relay() -> Any:
    """The relay of the rescue console (#1229), or None in an image that does not carry it."""
    try:
        if __package__ in (None, ""):
            from deployment_agent import rescue_proxy
        else:
            from . import rescue_proxy
    except ImportError:
        return None
    return rescue_proxy


# The same name in skeleton/api/healthcheck.py, which reads it.
MAINTENANCE_HEADER = "X-Skeleton-Maintenance"


class MaintenanceServer:
    """While the child is not running, the port it serves answers 503 with the maintenance page (#1006).

    ``/deployment-status/`` is the public status as JSON (stage, state, rollback and when), never an
    error code, a path or a secret. ``/deployment-rescue/`` is handed to the agent's rescue console
    (#1229) and ``/node-entry/`` to its entry of a new server (#1530): the only places a ``POST`` goes
    anywhere; every other request gets the page. No request is logged.

    The page is 503 for everyone who asks whether the application is up, the agent and a balancer
    included. Its :data:`MAINTENANCE_HEADER` tells it from the 503 of a broken application: the
    healthcheck of the container (``skeleton.api.healthcheck``) takes it as a live process, or the
    proxy of a panel would drop the container and hide this page and the rescue console (#1543). Not
    while ``waiting``: a service that has not had a release yet is still starting, for whoever waits
    for a healthy container after the first ``up``.
    """

    def __init__(self, bind: str, status_path: Path):
        host, _, port = bind.rpartition(":")
        self.address = (host or "0.0.0.0", int(port))  # noqa: S104 - the port the web serves
        self.status_path = status_path
        self.waiting = False
        self.server: Any = None
        self.thread: threading.Thread | None = None

    def handler(self) -> Any:
        from http.server import BaseHTTPRequestHandler

        status_path, page = self.status_path, self

        class Handler(BaseHTTPRequestHandler):
            server_version = "skeleton-maintenance"
            sys_version = ""

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - BaseHTTPRequestHandler's name
                return  # Never a path, a query or an address in the logs.

            def _rescue(self, body: bool) -> bool:
                """Answer a request of the agent's own pages through it; False for any other path."""
                relay = rescue_relay()
                if relay is None or relay.relay_for(self.path) is None:
                    return False
                method = "GET" if self.command == "HEAD" else self.command
                code, headers, payload = relay.handle(method, self.path, self.headers, self.rfile.read)
                self.send_response(code)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                if body:
                    self.wfile.write(payload)
                self.close_connection = True  # A refused body is never read: the connection ends here.
                return True

            def _answer(self, body: bool) -> None:
                import json

                if self._rescue(body):
                    return
                status = read_json(status_path)
                if self.path.split("?", 1)[0] == "/deployment-status/":
                    value = {key: (status or {}).get(key) for key in ("stage", "state", "rollback", "updated_at")}
                    value["phase"] = public_phase(status)
                    payload, kind, code = json.dumps(value).encode(), "application/json", 200
                else:
                    payload, kind, code = maintenance_page(status), "text/html; charset=utf-8", 503
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Retry-After", "30")
                if code == 503 and not page.waiting:
                    self.send_header(MAINTENANCE_HEADER, "1")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if body:
                    self.wfile.write(payload)

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's name
                self._answer(True)

            def do_HEAD(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's name
                self._answer(False)

            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's name
                self.close_connection = True  # Outside the console the body is never read.
                self._answer(True)

        return Handler

    def start(self) -> None:
        if self.server is not None:
            return
        from http.server import ThreadingHTTPServer

        try:
            self.server = ThreadingHTTPServer(self.address, self.handler())
        except OSError as error:
            log(f"maintenance page not served: {error}")
            self.server = None
            return
        self.thread = threading.Thread(target=self.server.serve_forever, name="launcher-maintenance", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.server, self.thread = None, None


def log(message: str) -> None:
    print(f"launcher: {message}", file=sys.stderr, flush=True)


def resolve_active(active: Path, releases_root: Path) -> tuple[Path | None, str]:
    """``(release, "")`` for a usable active release, else ``(None, reason)``."""
    if not active.is_symlink():
        return None, "waiting"
    try:
        release = active.resolve(strict=True)
        root = releases_root.resolve(strict=True)
    except OSError:
        return None, "waiting"
    if release == root or not release.is_relative_to(root) or not release.is_dir():
        return None, "active_release_outside_root"
    if not (release / ".venv" / "bin" / "python").exists():
        return None, "active_release_incomplete"
    return release, ""


NODE_NAMES = ("SKELETON_BUNDLED_APPS", "SKELETON_BUNDLED_RETAINED", "SKELETON_ENABLE_EXAMPLE_APP", "SKELETON_NODE_ID")
NODE_VALUE = re.compile(r"[A-Za-z0-9_.,:-]{0,2000}\Z")


def node_environment(path: Path | None) -> dict[str, str]:
    """What the agent says of this node (#1528): four known names with a plain value; anything else is dropped."""
    try:
        lines = path.read_text(encoding="ascii").splitlines() if path is not None else []
    except (OSError, UnicodeError):
        return {}
    pairs = (line.partition("=") for line in lines)
    return {name: value for name, _, value in pairs if name in NODE_NAMES and NODE_VALUE.match(value)}


def release_environment(
    release: Path, base: dict[str, str] | None = None, node_file: Path | None = None
) -> dict[str, str]:
    """The environment of the service: the container's own, what the agent says of the node, the release paths."""
    environment = {**node_environment(node_file), **(os.environ if base is None else base)}
    environment.pop("MIGRATION_DATABASE_URL", None)  # Never the owner credential in a service.
    venv = release / ".venv"
    environment.update(
        {
            "SKELETON_PROJECT_ROOT": str(release),
            "SKELETON_DEPLOYMENT_INVENTORY": str(release / "inventory.json"),
            "STATIC_ROOT": str(release / "staticfiles"),
            "SKELETON_STATIC_ROOT": str(release / "staticfiles"),
            "PYTHONPATH": str(release),
            "VIRTUAL_ENV": str(venv),
            "PATH": f"{venv / 'bin'}{os.pathsep}{environment.get('PATH', '/usr/local/bin:/usr/bin:/bin')}",
        }
    )
    return environment


def command_for(template: list[str], release: Path) -> list[str]:
    replacements = {
        "{release}": str(release),
        "{venv}": str(release / ".venv"),
        "{python}": str(release / ".venv/bin/python"),
    }
    result = []
    for argument in template:
        for old, new in replacements.items():
            argument = argument.replace(old, new)
        result.append(argument)
    return result


class Launcher:
    def __init__(self, options: argparse.Namespace):
        self.service = options.service
        self.requests = Path(options.control) / self.service / "request.json"
        self.node_file = Path(options.control).parent / "node.env"  # Written by the agent (#1528).
        self.state_file = Path(options.state) / self.service / "state.json"
        self.active = Path(options.active)
        self.releases_root = Path(options.releases_root)
        self.grace = options.grace
        self.template = options.command
        self.child: subprocess.Popen[bytes] | None = None
        self.release: Path | None = None
        previous = read_json(self.state_file) or {}
        self.applied = previous.get("id") if isinstance(previous.get("id"), str) else ""
        self.replicated = os.environ.get("SKELETON_INSTANCE_MODE", "").strip().lower() == REPLICATED
        previous_wanted = previous.get("wanted") if isinstance(previous.get("wanted"), str) else ""
        if previous.get("state") == "stopped" or previous_wanted == "stopped":
            self.wanted = "stopped"
        elif getattr(options, "wait_for_agent", False):
            # In a cluster (#681) the agent first checks that this node runs the cluster's release,
            # then sends a restart: never start the pointer's release on our own. After a container
            # crash/restart (#916), resume running if the current restart request was already applied.
            # A node that grew from one (#1528) keeps the request of its former mode: resuming would
            # run with the configuration of before, until the agent writes this mode's copy.
            current_request = read_json(self.requests)
            if (
                self.applied
                and valid_request(current_request)
                and current_request is not None
                and current_request["id"] == self.applied
                and current_request["action"] == "restart"
                and previous_wanted in ("running", "")
                and (not self.replicated or previous.get("mode") == REPLICATED)
            ):
                self.wanted = "running"
            else:
                self.wanted = "held"
        else:
            self.wanted = "running"
        self.status = ""
        self.reason = ""
        self.ignored = ""
        self.terminating = False
        bind = getattr(options, "maintenance_bind", "") or ""
        self.maintenance = MaintenanceServer(bind, Path(options.control) / STATUS_FILE) if bind else None
        if self.maintenance is not None:
            self.maintenance.waiting = True  # Until a state other than "waiting" is published.
        self._state_lock = threading.Lock()
        self._published: dict[str, Any] | None = None
        self._beat_stop = threading.Event()

    # ------------------------------------------------------------------ state

    def publish(self, state: str, reason: str = "") -> None:
        if (state, reason) == (self.status, self.reason) and state != "running":
            return
        self.status, self.reason = state, reason
        if self.maintenance is not None:
            self.maintenance.waiting = state == "waiting"
        value: dict[str, Any] = {
            "id": self.applied,
            "state": state,
            "release": str(self.release) if self.release else "",
            "pid": self.child.pid if self.child else None,
        }
        if self.wanted in ("running", "stopped"):
            value["wanted"] = self.wanted
        if self.replicated and self.wanted != "held":
            value["mode"] = REPLICATED
        if reason:
            value["reason"] = reason
        with self._state_lock:
            self._published = value
            self._write_state()
        log(f"{self.service} {state}{' (' + reason + ')' if reason else ''}")

    def _write_state(self) -> None:
        """The last published state with a fresh ``heartbeat_at`` (wall clock); the caller holds the lock."""
        if self._published is not None:
            write_json(self.state_file, {**self._published, "heartbeat_at": time.time()})

    def beat(self) -> None:
        """The sign of life the agent reads (#1003): this launcher runs, even inside a long stop."""
        with self._state_lock:
            try:
                self._write_state()
            except OSError as error:
                log(f"{self.service}: heartbeat not written: {error}")

    def _beat_forever(self) -> None:
        while not self._beat_stop.wait(HEARTBEAT_SECONDS):
            self.beat()

    # ------------------------------------------------------------------ child

    def start(self) -> None:
        release, reason = resolve_active(self.active, self.releases_root)
        if release is None:
            self.release = None
            self.publish("waiting" if reason == "waiting" else "failed", reason)
            return
        self.release = release
        if self.maintenance is not None:
            self.maintenance.stop()  # The child takes the port back.
        command = command_for(self.template, release)
        kwargs: dict[str, Any] = {"cwd": release, "env": release_environment(release, node_file=self.node_file)}
        if os.name == "posix":
            kwargs["start_new_session"] = True
        try:
            self.child = subprocess.Popen(command, **kwargs)
        except OSError as error:
            self.child = None
            log(f"{self.service} failed to start: {error}")
            self.publish("failed", "exec_failed")
            return
        self.publish("running")

    def _signal_child(self, child: subprocess.Popen[bytes], sig: int) -> None:
        if os.name == "posix":
            try:
                os.killpg(child.pid, sig)
                return
            except ProcessLookupError:
                return
            except PermissionError:
                pass
        if sig == signal.SIGTERM:
            child.send_signal(signal.SIGTERM)
        else:
            child.kill()

    def stop(self) -> None:
        child, self.child = self.child, None
        if child is None or child.poll() is not None:
            return
        self._signal_child(child, signal.SIGTERM)
        try:
            child.wait(timeout=self.grace)
        except subprocess.TimeoutExpired:
            log(f"{self.service} did not stop within {self.grace}s; killing it")
            self._signal_child(child, getattr(signal, "SIGKILL", signal.SIGTERM))
            child.wait()

    # ------------------------------------------------------------------ requests

    def apply(self) -> None:
        value = read_json(self.requests)
        if value is None:
            if self.requests.exists() and self.ignored != "unreadable":
                self.ignored = "unreadable"
                log(f"{self.service}: ignoring an unreadable request file")
            return
        if not valid_request(value):
            marker = repr(sorted(value))[:200]
            if self.ignored != marker:
                self.ignored = marker
                log(f"{self.service}: ignoring a malformed request")
            return
        if value["id"] == self.applied:
            return
        self.applied = value["id"]
        self.stop()
        # Every applied request is confirmed under its own id, also a stop of a service that is
        # already stopped: publish() skips a repeated state, and the agent would wait for it (#988).
        self.status = ""
        if value["action"] == "stop":
            self.wanted = "stopped"
            self.release = None
            self.publish("stopped")
        else:
            self.wanted = "running"
            self.start()

    def step(self) -> int | None:
        """One pass of the loop; an exit code when the launcher must end."""
        self.apply()
        if self.maintenance is not None and self.child is None:
            self.maintenance.start()  # Nothing serves the port: the maintenance page does (#1006).
        if self.child is not None:
            code = self.child.poll()
            if code is not None:
                log(f"{self.service} exited with {code}")
                self.child = None
                self.publish("exited", str(code))
                return code if code else 1
        elif self.wanted == "running":
            self.start()
        elif self.wanted == "held":
            self.publish("waiting", "agent")
        elif self.status != "stopped":
            self.publish("stopped")
        return None

    def run(self) -> int:
        def terminate(signum: int, frame: Any) -> None:
            self.terminating = True

        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGINT, terminate)
        # A thread of its own: a stop that waits --grace seconds for the child never silences it.
        threading.Thread(target=self._beat_forever, name="launcher-heartbeat", daemon=True).start()
        try:
            while not self.terminating:
                code = self.step()
                if code is not None:
                    return code
                time.sleep(POLL_SECONDS)
            self.stop()
            return 0
        finally:
            self._beat_stop.set()
            if self.maintenance is not None:
                self.maintenance.stop()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skeleton-launcher")
    parser.add_argument("--service", required=True)
    parser.add_argument("--control", required=True, help="Directory of the agent's requests (read-only here)")
    parser.add_argument("--state", required=True, help="Directory of this service's state (written here)")
    parser.add_argument("--releases-root", required=True)
    parser.add_argument("--active", required=True, help="The active release pointer the agent switches")
    parser.add_argument(
        "--maintenance-bind",
        default="",
        help="HOST:PORT the child serves: while it is stopped, the maintenance page answers there (#1006)",
    )
    parser.add_argument("--grace", type=float, default=30.0, help="Seconds between SIGTERM and SIGKILL")
    parser.add_argument(
        "--wait-for-agent", action="store_true", help="Start only on the agent's restart request (cluster, #681)"
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)
    return parser


def main(argv: list[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not SERVICE.fullmatch(options.service) or not command or options.grace <= 0:
        log("invalid arguments")
        return 2
    options.command = command
    return Launcher(options).run()


if __name__ == "__main__":
    raise SystemExit(main())
