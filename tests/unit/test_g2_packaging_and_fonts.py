"""G2 (#892): PEP 503 wheel dist-info, exact per-package lock hashes, confirm_core extra files, WOFF2 header."""

import hashlib
import io
import struct
import zipfile
from pathlib import Path

import pytest

from skeleton.appearance.package_format import ThemePackageError, from_files
from skeleton.system.packaging.errors import PackageError
from skeleton.system.packaging.release import _check_locks
from skeleton.system.packaging.wheels import _wheel
from tests.theme_package_support import FONT
from tests.theme_package_support import files as theme_files


def _make_wheel(dist_info_dir: str, name: str, version: str, *, extra_files: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{dist_info_dir}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        zf.writestr(
            f"{dist_info_dir}/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        zf.writestr("yaml/__init__.py", "# ok\n")
        for path, content in (extra_files or {}).items():
            zf.writestr(path, content)
    return buf.getvalue()


def test_wheel_accepts_capitalized_dist_info_and_checks_entry_points():
    data = _make_wheel(
        "PyYAML-6.0.dist-info",
        "PyYAML",
        "6.0",
        extra_files={"PyYAML-6.0.dist-info/entry_points.txt": b"[console_scripts]\nyaml-tool = yaml:main\n"},
    )
    destinations, roots, _, _, _ = _wheel(data, {"name": "pyyaml", "version": "6.0"})
    assert "yaml" in roots
    assert "scripts/yaml-tool" in destinations


def test_check_locks_requires_exact_package_and_version_pin():
    digest = "a" * 64
    manifest = {
        "files": [{"path": "wheels/pyyaml-6.0-py3-none-any.whl", "sha256": digest}],
        "targets": [{"id": "linux", "lock": "locks/linux.txt", "wheels": ["wheels/pyyaml-6.0-py3-none-any.whl"]}],
    }
    # Valid multi-line lock with backslash continuation.
    good_lock = f"PyYAML==6.0 \\\n    --hash=sha256:{digest}\n".encode()
    _check_locks(manifest, {"locks/linux.txt": good_lock})

    # Hash appearing only in a comment or under another package must be refused.
    for bad_lock in (
        f"# --hash=sha256:{digest}\nother==1.0 --hash=sha256:{'b' * 64}\n".encode(),
        f"other==6.0 --hash=sha256:{digest}\n".encode(),
        f"pyyaml==5.9 --hash=sha256:{digest}\n".encode(),
    ):
        with pytest.raises(PackageError, match="not pinned by its lock"):
            _check_locks(manifest, {"locks/linux.txt": bad_lock})


def test_woff2_header_validation_rejects_truncated_and_corrupt_accepts_real_fonts():
    # Truncated / bad length / zero tables / bad flavor rejected.
    bad_samples = [
        b"wOF2" + b"\x00" * 10,
        b"wOF2" + b"\x00" * 252,  # flavor=0, length=0, numTables=0
        struct.pack(">4sIIHHIIHHIIIII", b"wOF2", 0x00010000, 999, 1, 0, 128, 100, 1, 0, 0, 0, 0, 0, 0) + b"\x00" * 208,
        struct.pack(">4sIIHHIIHHIIIII", b"wOF2", 0x00010000, 256, 0, 0, 128, 100, 1, 0, 0, 0, 0, 0, 0) + b"\x00" * 208,
        struct.pack(">4sIIHHIIHHIIIII", b"wOF2", 0xDEADBEEF, 256, 1, 0, 128, 100, 1, 0, 0, 0, 0, 0, 0) + b"\x00" * 208,
    ]
    for sample in bad_samples:
        pkg_files = theme_files()
        pkg_files["fonts/aurora-sans.woff2"] = sample
        with pytest.raises(ThemePackageError) as err:
            from_files(pkg_files)
        assert err.value.code == "font_file"

    # Valid synthetic FONT and real vendored WOFF2 font both accepted.
    ok_files = theme_files()
    ok_files["fonts/aurora-sans.woff2"] = FONT
    assert len(from_files(ok_files).fonts) == 1

    real_woff2 = next(
        (Path(__file__).resolve().parents[2] / "skeleton" / "web" / "static").rglob("*.woff2")
    ).read_bytes()
    real_files = theme_files()
    real_files["fonts/aurora-sans.woff2"] = real_woff2
    assert from_files(real_files).fonts[0].sha256 == hashlib.sha256(real_woff2).hexdigest()
