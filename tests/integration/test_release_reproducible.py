"""Two nodes build the same release byte for byte (#934).

The parts of a release a node builds itself are the virtualenv (``Backend.prepare``: ``venv`` plus an
offline, hash-locked ``pip install``) and the static files (``collectstatic`` with whitenoise's
compressed manifest). This test builds them twice in the **same** path, as two nodes with the same
``releases_root`` do, under different clocks, ``umask``, ``TMPDIR``, home and creation order, and
compares ``digest(owned_snapshot(...))``; on a difference it shows the ``file_diff``. A one-byte
change of a project file must change the digest, so the comparison sees real differences.

POSIX only (the agent runs on Linux), as in CI.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent.backends import Backend  # noqa: E402
from deployment_agent.releases import file_diff, owned_snapshot  # noqa: E402
from deployment_agent.storage import digest  # noqa: E402
from tests.unit.release_helpers import lock_for, make_wheel  # noqa: E402

COLLECTSTATIC = """
import sys
import django
from django.conf import settings

root, static = sys.argv[1], sys.argv[2]
settings.configure(
    DEBUG=False,
    SECRET_KEY="reproducible-build-test",
    INSTALLED_APPS=["django.contrib.staticfiles"],
    STATIC_URL="/static/",
    STATIC_ROOT=root,
    STATICFILES_DIRS=[static],
    STORAGES={"staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}},
)
django.setup()
from django.core.management import call_command

call_command("collectstatic", "--noinput", verbosity=0)
"""


@pytest.fixture
def inputs(tmp_path):
    wheels = tmp_path / "wheelhouse"
    built = [
        make_wheel(
            wheels,
            "reproducible-tool",
            "1.0.0",
            files={
                "reproducible_tool/__init__.py": "VALUE = 1\n",
                "reproducible_tool/cli.py": "def main():\n    print('ok')\n",
                "reproducible_tool-1.0.0.dist-info/entry_points.txt": (
                    "[console_scripts]\nreproducible-tool = reproducible_tool.cli:main\n"
                ),
            },
        ),
        make_wheel(wheels, "reproducible-lib", "2.0.0", files={"reproducible_lib/__init__.py": "X = 'y'\n"}),
    ]
    static = tmp_path / "static-source"
    for name, text in {"app.css": "body{color:red}" * 200, "nested/app.js": "console.log(1);\n" * 300}.items():
        (static / name).parent.mkdir(parents=True, exist_ok=True)
        (static / name).write_text(text)
    project = {"manage.py": "print('manage')\n", "config/settings.py": "DEBUG = False\n"}
    return {
        "wheels": built,
        "lock": lock_for(tmp_path / "requirements.lock", built),
        "static": static,
        "project": project,
    }


def build(tmp_path, inputs, release, *, variant, change=None):
    """One node's build of the release at ``release``; returns its owned snapshot."""
    environment = {
        "a": {"TZ": "UTC", "umask": 0o022, "order": sorted},
        "b": {"TZ": "America/Sao_Paulo", "umask": 0o077, "order": lambda items: sorted(items, reverse=True)},
    }[variant]
    previous = os.umask(environment["umask"])
    os.environ["TZ"] = environment["TZ"]
    time.tzset()
    try:
        release.mkdir(parents=True)
        for relative in environment["order"](inputs["project"]):
            target = release / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(inputs["project"][relative] if relative != change else inputs["project"][relative] + "#")
        (release / "wheels").mkdir()
        for wheel in environment["order"](inputs["wheels"]):
            shutil.copy2(wheel, release / "wheels" / Path(wheel).name)
        shutil.copy2(inputs["lock"], release / "requirements.lock")
        home = tmp_path / f"home-{variant}"
        temporary = tmp_path / f"tmp-{variant}"
        home.mkdir(exist_ok=True)
        temporary.mkdir(exist_ok=True)
        backend = Backend(
            {"python": sys.executable, "storage_root": str(home), "operator_path": os.environ.get("PATH", "")},
            None,
        )
        os.environ["TMPDIR"] = str(temporary)
        backend.prepare(release)
        subprocess.run(
            [sys.executable, "-c", COLLECTSTATIC, str(release / "staticfiles"), str(inputs["static"])],
            check=True,
            env={**os.environ, "TMPDIR": str(temporary), "HOME": str(home)},
        )
        return owned_snapshot(release)
    finally:
        os.umask(previous)
        os.environ.pop("TMPDIR", None)


@pytest.fixture
def restore_tz():
    original = os.environ.get("TZ")
    yield
    if original is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = original
    time.tzset()


def test_two_builds_in_the_same_path_give_the_same_snapshot(tmp_path, inputs, restore_tz):
    release = tmp_path / "releases" / "r42"
    first = build(tmp_path, inputs, release, variant="a")
    shutil.move(release, tmp_path / "node-a")  # The other node builds in the same path.
    time.sleep(1.1)  # Another second on the clock.
    second = build(tmp_path, inputs, release, variant="b")
    assert digest(first) == digest(second), json.dumps(file_diff(first, second), indent=2)
    assert any(path.startswith(".venv/bin/reproducible-tool") for path in second)  # The entry point is in.
    assert any(path.startswith("staticfiles/") and path.endswith(".gz") for path in second)


def test_a_changed_project_byte_changes_the_digest(tmp_path, inputs, restore_tz):
    release = tmp_path / "releases" / "r43"
    first = build(tmp_path, inputs, release, variant="a")
    shutil.move(release, tmp_path / "node-a")
    second = build(tmp_path, inputs, release, variant="a", change="config/settings.py")
    assert digest(first) != digest(second)
    assert [row["path"] for row in file_diff(first, second)] == ["config/settings.py"]


def test_the_agent_writes_json_independently_of_the_key_order(tmp_path):
    from deployment_agent.storage import atomic_json

    atomic_json(tmp_path / "a.json", {"b": [1, {"y": 1, "x": 2}], "a": "é"})
    atomic_json(tmp_path / "b.json", {"a": "é", "b": [1, {"x": 2, "y": 1}]})
    assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()
