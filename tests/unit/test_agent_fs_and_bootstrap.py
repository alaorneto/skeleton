"""Cross-platform unit tests for deployment_agent/fs.py and bootstrap recovery helpers (#920)."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

from deployment_agent.bootstrap import BOOTSTRAP_PREFIX, _discard_partial, _recover_initial_active
from deployment_agent.fs import atomic_write, make_writable_tree
from deployment_agent.releases import freeze, owned_snapshot
from deployment_agent.storage import atomic_json


def test_atomic_write_enforces_mode_from_creation_and_fsyncs(tmp_path, monkeypatch):
    opened_modes = []
    fsync_calls = []
    real_open = os.open
    real_fsync = os.fsync

    def spy_open(path, flags, mode=0o777, *args, **kwargs):
        if Path(path).name.startswith(".secret.env."):
            opened_modes.append(mode)
        return real_open(path, flags, mode, *args, **kwargs)

    def spy_fsync(fd):
        fsync_calls.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    target = tmp_path / "private" / "secret.env"
    atomic_write(target, "SECRET=1\n", 0o600)
    assert target.read_text(encoding="utf-8") == "SECRET=1\n"
    assert opened_modes == [0o600]
    assert len(fsync_calls) >= 1
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_make_writable_tree_and_discard_partial_remove_frozen_top_directory(tmp_path):
    releases_root = tmp_path / "releases"
    partial = releases_root / f"{BOOTSTRAP_PREFIX}-deadbeef"
    nested = partial / "sub"
    nested.mkdir(parents=True)
    (nested / "file.txt").write_text("data", encoding="utf-8")
    freeze(partial)

    # _discard_partial restores write permission on the top directory before rmtree.
    _discard_partial(releases_root)
    assert not partial.exists()

    # Direct test of make_writable_tree on a frozen directory.
    other = tmp_path / "frozen"
    other.mkdir()
    (other / "a.txt").write_text("a", encoding="utf-8")
    freeze(other)
    make_writable_tree(other)
    (other / "a.txt").write_text("b", encoding="utf-8")
    assert (other / "a.txt").read_text(encoding="utf-8") == "b"


def test_recover_initial_active_completes_only_verified_generation_zero_bootstrap(tmp_path, monkeypatch):
    releases_root = tmp_path / "releases"
    target = releases_root / f"{BOOTSTRAP_PREFIX}-123456"
    target.mkdir(parents=True)
    (target / "manage.py").write_text("print('ok')\n", encoding="utf-8")
    inventory = {
        "generation": 0,
        "core": {"version": "0.10.0", "digest": "a" * 64, "origin": "installed", "publisher": "skeleton"},
    }
    atomic_json(target / "inventory.json", inventory, 0o644)
    owned = owned_snapshot(target)
    atomic_json(target / "owned-files.json", owned, 0o644)

    written = []
    service = SimpleNamespace(_write_active=lambda rel, inv, own: written.append((Path(rel), inv, own)))

    # Simulate an active symlink pointing to the frozen bootstrap release (without needing Windows symlink privilege).
    fake_active = SimpleNamespace(
        is_symlink=lambda: True,
        resolve=lambda strict=True: target.resolve(),
    )
    recovered = _recover_initial_active(service, fake_active, releases_root)
    assert recovered is not None
    assert recovered["state"] == "installed" and recovered["generation"] == 0
    assert len(written) == 1 and written[0][0] == target.resolve()

    # Tampering a file refuses recovery (returns None -> caller raises initial_active_pointer_conflict).
    (target / "manage.py").write_text("tampered\n", encoding="utf-8")
    assert _recover_initial_active(service, fake_active, releases_root) is None

    # A pointer outside releases_root refuses recovery.
    foreign = SimpleNamespace(is_symlink=lambda: True, resolve=lambda strict=True: tmp_path.resolve())
    assert _recover_initial_active(service, foreign, releases_root) is None
