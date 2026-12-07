"""The ``.data`` content and the expansion ratio the wheel rules accept (#1182).

The PDF engine pulls fonttools, whose wheel ships a manual page under ``<dist>.data/data/share/man``,
and Pillow, with one shared library padded with zeros past 200:1. Manual pages are the only ``.data``
content accepted; everything else under ``.data`` stays refused.
"""

from __future__ import annotations

import io
import random
import zipfile

import pytest

from skeleton_protocol import limits
from skeleton_protocol.errors import PackageError
from skeleton_protocol.wheels import validate_wheel_set
from skeleton_protocol.zipio import zip_members

pytestmark = pytest.mark.posix  # Wheel snapshots need O_NOFOLLOW.


def wheel(directory, name, version="1.0.0", *, files=None):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for member, data in (files or {f"{name}/__init__.py": ""}).items():
            archive.writestr(member, data)
        info = f"{name}-{version}.dist-info"
        archive.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
    return path


def test_manual_pages_are_accepted_and_owned(tmp_path):
    fonts = wheel(
        tmp_path,
        "fonts",
        files={"fonts/__init__.py": "", "fonts-1.0.0.data/data/share/man/man1/ttx.1": ".TH TTX 1\n"},
    )
    ownership = validate_wheel_set([fonts])
    assert ownership["data/share/man/man1/ttx.1"]["name"] == "fonts"
    assert ownership["site-packages/fonts/__init__.py"]["name"] == "fonts"
    assert not any(key.startswith("site-packages/fonts-1.0.0.data") for key in ownership)


def test_two_wheels_cannot_share_a_manual_page(tmp_path):
    page = "share/man/man1/tool.1"
    first = wheel(tmp_path / "a", "first", files={"first/__init__.py": "", f"first-1.0.0.data/data/{page}": "a"})
    second = wheel(tmp_path / "b", "second", files={"second/__init__.py": "", f"second-1.0.0.data/data/{page}": "b"})
    with pytest.raises(PackageError, match="collision"):
        validate_wheel_set([first, second])


@pytest.mark.parametrize(
    "member",
    [
        "tool-1.0.0.data/scripts/tool",
        "tool-1.0.0.data/purelib/sitecustomize.py",
        "tool-1.0.0.data/platlib/tool/_native.so",
        "tool-1.0.0.data/headers/tool.h",
        "tool-1.0.0.data/data/bin/tool",
        "tool-1.0.0.data/data/share/doc/readme",
        "tool-1.0.0.data/data/share/man/man1/../../../bin/tool",
        "tool-1.0.0.data/data/share/man/man1/sub/tool.1",
        "other-1.0.0.data/data/share/man/man1/tool.1",
    ],
)
def test_every_other_data_path_stays_refused(tmp_path, member):
    path = wheel(tmp_path, "tool", files={"tool/__init__.py": "", member: "x"})
    with pytest.raises(PackageError):
        validate_wheel_set([path])


def _archive(data):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("lib/padded.so", data)
    return zipfile.ZipFile(buffer)


def test_expansion_ratio_accepts_padded_libraries_up_to_256():
    assert limits.MAX_EXPANSION_RATIO == 256
    noise = random.Random(1182).randbytes(1000)
    for zeros in range(150_000, 400_000, 5_000):
        archive = _archive(noise + b"\0" * zeros)
        info = archive.getinfo("lib/padded.so")
        if 210 < info.file_size / info.compress_size < 250:
            break
    else:
        pytest.fail("no member between 210:1 and 250:1")
    assert list(zip_members(archive)) == ["lib/padded.so"]
    with pytest.raises(PackageError, match="expansion"):
        zip_members(_archive(b"\0" * (2 * 1024 * 1024)))
