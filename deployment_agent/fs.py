"""Standard-library filesystem helpers for the deployment agent (#920).

No Django or third-party dependencies so bootstrap, launcher and agent modules can all share them.
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

from .types import StrPath


def atomic_write(path: StrPath, data: bytes | str, mode: int = 0o600) -> None:
    """Atomically write ``data`` to ``path`` with ``mode`` enforced from file creation and fsynced."""
    target = Path(path)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), mode)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        flag = getattr(os, "O_DIRECTORY", None)
        if flag is not None:
            directory = os.open(target.parent, flag)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def make_writable_tree(path: StrPath) -> None:
    """Restore owner write permissions on a frozen tree, starting with the top directory (#920)."""
    root = Path(path)
    if root.is_symlink() or not root.exists():
        return
    if root.is_dir():
        os.chmod(root, 0o700)
        for item in root.rglob("*"):
            if item.is_symlink():
                continue
            if item.is_dir():
                os.chmod(item, 0o700)
            else:
                os.chmod(item, 0o600)
    else:
        os.chmod(root, 0o600)
