"""The entrypoint of the agent container: run the newest usable agent, the volume's or the image's (#772).

``python -m deployment_agent.entry`` is the ``CMD`` of the agent image. A self-update (#497) builds the
new agent under ``agent_root`` (the ``agent_code`` volume, ``/agent/code``), points ``current`` at it and
exits with 75; the container's restart policy starts this entrypoint again, which then runs that version::

    /agent/code/
      current -> versions/0.7.0-1a2b3c4d5e6f      relative symlink, swapped by the agent
      state.json                                  {"current", "previous", "version", ...}
      boot.json                                   {"candidate", "attempts"}, written here
      versions/<version>-<12 hex>/venv/  READY

The image stays the safe base. The volume's agent runs only when it is complete (``READY``, a
readable ``state.json``, a Python in its virtualenv), built for this image's Python ``major.minor``
and **newer** than the image's agent: a newer image wins over the volume. Each start of the volume's
agent counts in ``boot.json``; the agent sets the count back to 0 once its control socket serves
(``selfupdate.confirm_start``). After ``MAX_ATTEMPTS`` starts of the same version that never got
there, this entrypoint runs the image's agent and logs ``agent.entry_fallback``.
``SKELETON_AGENT_USE_IMAGE=1`` always runs the image's agent; ``SKELETON_AGENT_CODE`` is the volume
(``/agent/code``; ``none``: no volume, as ``bootstrap.container_config`` reads it).

With arguments, ``python -m deployment_agent.entry <command> ...`` runs that command of the same agent
(``python -m deployment_agent <command> ...``) instead of starting it: the operator's ``journal``,
``recover``, ``prune`` or ``agent-rollback`` never run an older image's agent after a self-update
(#990). A command is not a start: it reads ``boot.json`` (a version past ``MAX_ATTEMPTS`` runs the
image's agent, like the daemon) and never counts in it.

Why a version did not stay up (#1236) goes to ``boot-error.json``: the agent that fails to start
writes the class of the error and its code (``selfupdate.record_start_failure``), and this
entrypoint adds the reason when it gives up on the version or cannot run it. Only a closed shape:
version, class name, code, reason and date; never a message, a path or a secret. The start that
serves, or the next switch, removes it.

Only the standard library and ``packaging`` (installed with the image's agent); it reads no network
and no secret, and writes only ``boot.json`` and ``boot-error.json``.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from packaging.version import InvalidVersion, Version

DISTRIBUTION = "skeleton-deployment-agent"
DEFAULT_ROOT = "/agent/code"
BOOT_FILE = "boot.json"
BOOT_ERROR_FILE = "boot-error.json"
MAX_ATTEMPTS = 3
# Why a version of the volume did not stay up (#1236): a closed vocabulary.
BOOT_REASONS = ("start_failed", "start_unconfirmed", "exec_failed")
_NAME = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,79}\Z")
_CLASS = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,99}\Z")
MODULE = "deployment_agent.bootstrap"
CLI = "deployment_agent"  # The commands (deployment_agent.__main__).


def log(event: str, **values: object) -> None:
    print(json.dumps({"event": event, **values}, sort_keys=True), file=sys.stderr, flush=True)


def code_root(environ: Mapping[str, str]) -> Path | None:
    """The agent's code volume from ``SKELETON_AGENT_CODE``; None when switched off or unusable."""
    value = environ.get("SKELETON_AGENT_CODE") or DEFAULT_ROOT  # Compose passes "" when unset.
    if value.lower() == "none":
        return None
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        return None
    return path


def image_version() -> Version | None:
    try:
        return Version(importlib.metadata.version(DISTRIBUTION))
    except (importlib.metadata.PackageNotFoundError, InvalidVersion):
        return None


def _read_json(path: Path) -> dict[str, object] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _write_json(path: Path, value: dict[str, object]) -> None:
    temporary = path.with_name(f".{path.name}.new")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def boot_error_value(value: object) -> dict[str, object] | None:
    """The closed shape of ``boot-error.json``; None for anything else."""
    if not isinstance(value, dict):
        return None
    candidate, reason = value.get("candidate"), value.get("reason")
    if not isinstance(candidate, str) or not _NAME.fullmatch(candidate) or reason not in BOOT_REASONS:
        return None
    result: dict[str, object] = {"candidate": candidate, "reason": reason}
    for key, pattern in (("version", _NAME), ("error_class", _CLASS), ("code", _CODE)):
        if isinstance(value.get(key), str) and pattern.fullmatch(value[key]):
            result[key] = value[key]
    at = value.get("at")
    if isinstance(at, str) and len(at) <= 40:
        try:
            datetime.fromisoformat(at)
        except ValueError:
            pass
        else:
            result["at"] = at
    if value.get("fallback") is True:
        result["fallback"] = True
    return result


def record_boot_error(root: Path, *, candidate: str, reason: str, fallback: bool = False, **fields: object) -> bool:
    """Write why ``candidate`` did not stay up; what the failing agent recorded itself is kept.

    Never raises: a start goes on whether or not the record could be written.
    """
    current = boot_error_value(_read_json(root / BOOT_ERROR_FILE))
    if current is not None and current["candidate"] == candidate and reason != "start_failed":
        value = {**current, "fallback": fallback or current.get("fallback") is True}
    else:
        value = {"candidate": candidate, "reason": reason, "fallback": fallback, **fields}
    value["at"] = datetime.now(UTC).isoformat(timespec="seconds")
    checked = boot_error_value(value)
    if checked is None:
        return False
    try:
        _write_json(root / BOOT_ERROR_FILE, checked)
    except OSError:
        return False
    return True


def _venv_python_version(venv: Path) -> tuple[int, int] | None:
    """``(major, minor)`` of the Python the virtualenv was made with, from ``pyvenv.cfg``."""
    try:
        lines = (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() in ("version", "version_info"):
            parts = value.strip().split(".")
            try:
                return int(parts[0]), int(parts[1])
            except (IndexError, ValueError):
                return None
    return None


def candidate(root: Path, python: tuple[int, int]) -> tuple[str, Path, Version] | None:
    """``(name, python, version)`` of the volume's current agent when complete and usable here."""
    link = root / "current"
    if not link.is_symlink():
        return None
    target = os.readlink(link)
    name = target.removeprefix("versions/")
    if target != f"versions/{name}" or not name or "/" in name or name in (".", ".."):
        return None  # The agent only ever writes "versions/<name>" (selfupdate.switch).
    directory = root / "versions" / name
    if directory.is_symlink() or not directory.is_dir() or not (directory / "READY").is_file():
        return None
    venv_python = directory / "venv" / "bin" / "python"
    if not venv_python.exists() or _venv_python_version(directory / "venv") != python:
        return None
    state = _read_json(root / "state.json")
    number = state.get("version") if state is not None else None
    if state is None or state.get("current") != name or not isinstance(number, str):
        return None
    try:
        version = Version(number)
    except InvalidVersion:
        return None
    return name, venv_python, version


def _attempts(root: Path, name: str) -> int:
    boot = _read_json(root / BOOT_FILE) or {}
    attempts = boot.get("attempts") if boot.get("candidate") == name else 0
    return attempts if isinstance(attempts, int) and attempts >= 0 else 0


def _count_start(root: Path, name: str) -> bool:
    """Count one more start of ``name``; False once it reached ``MAX_ATTEMPTS`` without serving."""
    attempts = _attempts(root, name)
    if attempts >= MAX_ATTEMPTS:
        return False
    try:
        _write_json(root / BOOT_FILE, {"candidate": name, "attempts": attempts + 1})
    except OSError:
        return False  # Without the count a broken version could restart forever: the image instead.
    return True


def choose(
    environ: Mapping[str, str],
    *,
    image: Version | None = None,
    python: tuple[int, int] | None = None,
    executable: str | None = None,
    command: list[str] | None = None,
) -> tuple[str, list[str]]:
    """``(executable, argv)`` of the agent to run; the image's unless the volume's is newer and sound.

    With ``command``, the argv runs that command of the chosen agent, and nothing is counted.
    """
    tail = ["-m", MODULE] if command is None else ["-m", CLI, *command]
    use_image = (executable or sys.executable, [executable or sys.executable, *tail])
    if environ.get("SKELETON_AGENT_USE_IMAGE") == "1":
        return use_image
    root = code_root(environ)
    if root is None:
        return use_image
    image = image if image is not None else image_version()
    found = candidate(root, python or (sys.version_info.major, sys.version_info.minor))
    if found is None or image is None:
        return use_image
    name, venv_python, version = found
    if version <= image:
        return use_image  # A newer image wins over the volume.
    if command is not None:
        return use_image if _attempts(root, name) >= MAX_ATTEMPTS else (str(venv_python), [str(venv_python), *tail])
    if not _count_start(root, name):
        log("agent.entry_fallback", candidate=name, attempts=MAX_ATTEMPTS)
        record_boot_error(root, candidate=name, reason="start_unconfirmed", fallback=True, version=str(version))
        return use_image
    return str(venv_python), [str(venv_python), *tail]


def main(
    environ: Mapping[str, str] | None = None,
    execv: Callable[[str, list[str]], object] = os.execv,
    arguments: list[str] | None = None,
) -> None:
    environ = os.environ if environ is None else environ
    command = list(arguments) if arguments else None
    executable, argv = choose(environ, command=command)
    if executable != sys.executable:
        if command is None:
            log("agent.entry", agent=argv[0])  # A command's output is its JSON alone.
        try:
            execv(executable, argv)
            return
        except OSError:
            log("agent.entry_fallback", candidate=argv[0], reason="exec_failed")
            root = code_root(environ)
            name = Path(argv[0]).parent.parent.parent.name  # versions/<name>/venv/bin/python
            if root is not None and command is None:
                record_boot_error(root, candidate=name, reason="exec_failed", fallback=True)
    tail = ["-m", MODULE] if command is None else ["-m", CLI, *command]
    execv(sys.executable, [sys.executable, *tail])


if __name__ == "__main__":
    main(arguments=sys.argv[1:])
