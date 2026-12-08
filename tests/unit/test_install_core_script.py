"""The .github/install-core.sh of generated app and suite repositories (#1194).

The script runs with ``curl`` and ``python`` replaced by stand-ins: ``curl`` serves the files of a
fake release directory and ``python`` records what ``pip install`` would get. The protocol wheel
has the agent version (not the core one), so its name must come from ``SHA256SUMS``.
"""

import hashlib
import os
import shutil
import subprocess
from string import Template

import pytest

from skeleton.system.app_scaffold import TEMPLATE_ROOT

CORE = "django_skeleton-0.21.0-py3-none-any.whl"
PROTOCOL = "skeleton_protocol-0.20.0-py3-none-any.whl"

CURL = """#!/usr/bin/env bash
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    --retry) shift 2 ;;
    -*) shift ;;
    *) url="$1"; shift ;;
  esac
done
cp "$FAKE_RELEASE/${url##*/}" "$out"
"""
PYTHON = """#!/usr/bin/env bash
for argument in "$@"; do printf '%s\\n' "${argument##*/}" >> "$FAKE_INSTALLED"; done
"""


def _bash():
    bash = shutil.which("bash")
    if bash is None or shutil.which("sha256sum") is None or shutil.which("awk") is None:
        pytest.skip("bash, sha256sum and awk are needed to run the generated script")
    return bash


def release(tmp_path, *, sums=None, tamper=None):
    directory = tmp_path / "release"
    directory.mkdir(parents=True)
    lines = []
    for name in (CORE, PROTOCOL, "skeleton-index.json"):
        data = f"contents of {name}".encode()
        (directory / name).write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    if tamper:
        (directory / tamper).write_bytes(b"something else")
    (directory / "SHA256SUMS").write_text("\n".join(sums if sums is not None else lines) + "\n", encoding="utf-8")
    return directory, lines


def run(tmp_path, directory):
    bash = _bash()
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, text in (("curl", CURL), ("python", PYTHON)):
        (tools / name).write_text(text, encoding="utf-8", newline="\n")
        (tools / name).chmod(0o755)
    script = tmp_path / "install-core.sh"
    text = Template((TEMPLATE_ROOT / "install-core.sh-tpl").read_text(encoding="utf-8")).substitute({})
    script.write_text(text, encoding="utf-8", newline="\n")
    installed = tmp_path / "installed.txt"
    environment = {
        **os.environ,
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "SKELETON_VERSION": "0.21.0",
        "SKELETON_REPOSITORY": "example/skeleton",
        "FAKE_RELEASE": str(directory),
        "FAKE_INSTALLED": str(installed),
    }
    result = subprocess.run([bash, str(script)], env=environment, capture_output=True, text=True, timeout=60)
    return result, installed.read_text(encoding="utf-8").split() if installed.exists() else []


def test_installs_the_core_and_the_protocol_wheel_named_in_sha256sums(tmp_path):
    directory, _ = release(tmp_path)
    result, installed = run(tmp_path, directory)
    assert result.returncode == 0, result.stderr
    assert installed == ["-m", "pip", "install", CORE, PROTOCOL]


def test_refuses_to_install_when_a_checksum_diverges(tmp_path, subtests):
    for wheel in (CORE, PROTOCOL):
        with subtests.test(wheel):
            case = tmp_path / wheel
            case.mkdir()
            directory, _ = release(case, tamper=wheel)
            result, installed = run(case, directory)
            assert result.returncode != 0 and installed == []


def test_refuses_sha256sums_without_one_core_and_one_protocol_wheel(tmp_path, subtests):
    _, lines = release(tmp_path / "base")
    core, protocol, index = lines
    other_protocol = f"{'0' * 64}  skeleton_protocol-0.19.0-py3-none-any.whl"
    for name, sums in {
        "no protocol wheel": [core, index],
        "two protocol wheels": [core, protocol, other_protocol],
        "no core wheel": [protocol, index],
    }.items():
        with subtests.test(name):
            case = tmp_path / name.replace(" ", "-")
            case.mkdir()
            directory, _ = release(case, sums=sums)
            result, installed = run(case, directory)
            assert result.returncode != 0 and installed == []
            assert "SHA256SUMS" in result.stderr


def test_the_script_never_names_the_protocol_wheel_after_the_core_version():
    rendered = Template((TEMPLATE_ROOT / "install-core.sh-tpl").read_text(encoding="utf-8")).substitute({})
    assert "sha256sum --check --strict" in rendered
    assert "skeleton_protocol-${SKELETON_VERSION}" not in rendered
    assert "pip install" in rendered.splitlines()[-1]  # Installation is the last step, after the check.
