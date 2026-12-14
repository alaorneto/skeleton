"""Packages of the virtualenv that differ from the versions pinned in requirements-dev.txt (#1215).

The CI installs the lock from scratch; a local ``.venv`` falls behind it whenever the lock changes
and nobody reinstalls. Tests then fail locally for reasons that have nothing to do with the code
under test, and a false failure can be read as a defect of the core. ``tests/conftest.py`` prints
a warning built here once, in the controller, at the start of the session.

Only reads: the pins come from the ``name==version`` lines of the lock and the installed versions
from ``importlib.metadata``, without network and without pip. A pinned package that is not
installed (an extra, another platform) is not reported.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements-dev.txt"
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")


class Drift(NamedTuple):
    name: str
    pinned: str
    installed: str


def normalize(name: str) -> str:
    """The comparable form of a distribution name (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def read_pins(text: str) -> dict[str, str]:
    """``name==version`` of every requirement line of a lock; hashes, comments and options are ignored."""
    pins: dict[str, str] = {}
    for line in text.splitlines():
        match = _PIN.match(line)
        if match:
            pins[normalize(match.group(1))] = match.group(2)
    return pins


def installed_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _same(pinned: str, installed: str) -> bool:
    try:
        return Version(pinned) == Version(installed)
    except InvalidVersion:
        return pinned == installed


def find_drift(pins: Mapping[str, str], installed: Callable[[str], str | None] = installed_version) -> list[Drift]:
    """The installed packages whose version is not the pinned one, sorted by name."""
    drift = []
    for name in sorted(pins):
        version = installed(name)
        if version is not None and not _same(pins[name], version):
            drift.append(Drift(name, pins[name], version))
    return drift


def sync_command(lock: str = LOCK.name, python: str = sys.executable) -> str:
    """How README.md installs the lock, with the interpreter that runs the tests."""
    return f"{python} -m pip install --require-hashes -r {lock}"


def warning(drift: list[Drift], lock: str = LOCK.name, python: str = sys.executable) -> str:
    """The text shown at the start of the test session, or an empty string when nothing differs."""
    if not drift:
        return ""
    lines = [
        f"AVISO: {len(drift)} pacote(s) do venv diferem de {lock}; testes podem falhar por isso, "
        "e o CI instala o lock do zero:"
    ]
    lines.extend(f"  {item.name}: instalado {item.installed}, fixado {item.pinned}" for item in drift)
    lines.append(f"Sincronize o venv com: {sync_command(lock, python)}")
    return "\n".join(lines)


def venv_warning(lock: Path = LOCK) -> str:
    """The warning for this interpreter against the lock; empty when the lock cannot be read."""
    try:
        text = lock.read_text(encoding="utf-8")
    except OSError:
        return ""
    return warning(find_drift(read_pins(text)), lock.name)
