"""The agent container's entrypoint (#772): the volume's agent when newer and sound, else the image's."""

import json
import os
import sys

import pytest
from packaging.version import Version

from deployment_agent import entry

pytestmark = pytest.mark.posix

PYTHON = (3, 14)
IMAGE = Version("0.7.0")
IMAGE_PYTHON = "/usr/local/bin/python"
IMAGE_AGENT = (IMAGE_PYTHON, [IMAGE_PYTHON, "-m", "deployment_agent.bootstrap"])


def version(root, name, *, number="0.8.0", python="3.14.10", ready=True, current=True):
    """A version of the agent under ``root`` as selfupdate.build_version and switch leave it."""
    directory = root / "versions" / name
    (directory / "venv" / "bin").mkdir(parents=True)
    (directory / "venv" / "bin" / "python").write_text("")
    (directory / "venv" / "pyvenv.cfg").write_text(f"home = /usr/local/bin\nversion = {python}\n")
    if ready:
        (directory / "READY").write_text("")
    if current:
        (root / "current").unlink(missing_ok=True)
        os.symlink(f"versions/{name}", root / "current")
        (root / "state.json").write_text(json.dumps({"current": name, "previous": None, "version": number}))
    return directory / "venv" / "bin" / "python"


def choose(root, command=None, **environ):
    return entry.choose(
        {"SKELETON_AGENT_CODE": str(root), **environ},
        image=IMAGE,
        python=PYTHON,
        executable=IMAGE_PYTHON,
        command=command,
    )


def boot(root):
    return json.loads((root / entry.BOOT_FILE).read_text())


def test_a_newer_sound_version_of_the_volume_runs_and_its_start_is_counted(tmp_path):
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    assert choose(tmp_path) == (str(python), [str(python), "-m", "deployment_agent.bootstrap"])
    assert boot(tmp_path) == {"candidate": "0.8.0-aaaaaaaaaaaa", "attempts": 1}
    choose(tmp_path)
    assert boot(tmp_path)["attempts"] == 2


def test_the_image_runs_whenever_the_volume_is_not_newer_or_not_sound(tmp_path, subtests):
    cases = {
        "same version: a newer image wins, an equal one too": {"number": "0.7.0"},
        "older version": {"number": "0.6.3"},
        "prerelease of the image's version": {"number": "0.7.0b1"},
        "not ready (a build that stopped)": {"ready": False},
        "venv of another Python": {"python": "3.13.5"},
    }
    for case, options in cases.items():
        with subtests.test(case=case):
            root = tmp_path / case.split(":")[0].replace(" ", "-")
            root.mkdir()
            version(root, "x-bbbbbbbbbbbb", **options)
            assert choose(root) == IMAGE_AGENT
            assert not (root / entry.BOOT_FILE).exists()


def test_the_image_runs_without_a_usable_volume(tmp_path, subtests):
    with subtests.test(case="switched off"):
        version(tmp_path, "0.8.0-aaaaaaaaaaaa")
        assert choose(tmp_path, SKELETON_AGENT_CODE="none") == IMAGE_AGENT
    with subtests.test(case="emergency switch"):
        assert choose(tmp_path, SKELETON_AGENT_USE_IMAGE="1") == IMAGE_AGENT
    with subtests.test(case="missing or relative directory"):
        assert choose(tmp_path / "missing") == IMAGE_AGENT
        assert choose(tmp_path, SKELETON_AGENT_CODE="agent/code") == IMAGE_AGENT
    with subtests.test(case="unknown image version (a source checkout)"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(entry, "image_version", lambda: None)
            assert entry.choose({"SKELETON_AGENT_CODE": str(tmp_path)}, python=PYTHON, executable=IMAGE_PYTHON) == (
                IMAGE_AGENT
            )
    with subtests.test(case="empty volume"):
        empty = tmp_path / "empty"
        empty.mkdir()
        assert choose(empty) == IMAGE_AGENT


def test_a_current_link_or_state_the_agent_never_writes_is_ignored(tmp_path, subtests):
    with subtests.test(case="link outside versions"):
        root = tmp_path / "outside"
        root.mkdir()
        version(root, "0.8.0-aaaaaaaaaaaa")
        (root / "current").unlink()
        os.symlink(str(root / "versions" / "0.8.0-aaaaaaaaaaaa"), root / "current")  # Absolute.
        assert choose(root) == IMAGE_AGENT
        (root / "current").unlink()
        os.symlink("versions/../versions/0.8.0-aaaaaaaaaaaa", root / "current")
        assert choose(root) == IMAGE_AGENT
    with subtests.test(case="corrupt state"):
        root = tmp_path / "corrupt"
        root.mkdir()
        version(root, "0.8.0-aaaaaaaaaaaa")
        (root / "state.json").write_text("{")
        assert choose(root) == IMAGE_AGENT
    with subtests.test(case="state of another version"):
        root = tmp_path / "other"
        root.mkdir()
        version(root, "0.8.0-aaaaaaaaaaaa")
        (root / "state.json").write_text(json.dumps({"current": "0.9.0-cccccccccccc", "version": "0.9.0"}))
        assert choose(root) == IMAGE_AGENT
    with subtests.test(case="not a link"):
        root = tmp_path / "directory"
        root.mkdir()
        version(root, "0.8.0-aaaaaaaaaaaa")
        (root / "current").unlink()
        (root / "current").mkdir()
        assert choose(root) == IMAGE_AGENT


def test_after_three_starts_that_never_served_the_image_runs(tmp_path, capsys):
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    for _attempt in range(entry.MAX_ATTEMPTS):
        assert choose(tmp_path)[0] == str(python)
    assert choose(tmp_path) == IMAGE_AGENT
    assert json.loads(capsys.readouterr().err.splitlines()[-1]) == {
        "event": "agent.entry_fallback",
        "candidate": "0.8.0-aaaaaaaaaaaa",
        "attempts": entry.MAX_ATTEMPTS,
    }
    assert choose(tmp_path) == IMAGE_AGENT  # Until that version serves, or another one is current.
    newer = version(tmp_path, "0.9.0-dddddddddddd", number="0.9.0")
    assert choose(tmp_path)[0] == str(newer)
    assert boot(tmp_path) == {"candidate": "0.9.0-dddddddddddd", "attempts": 1}


def test_a_start_that_served_resets_the_count_only_for_the_volume_agent(tmp_path):
    from deployment_agent.selfupdate import confirm_start

    version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    for _attempt in range(entry.MAX_ATTEMPTS):
        choose(tmp_path)
    config = {"agent_root": str(tmp_path)}
    # The image's agent (the fallback) leaves the count alone: the broken version stays skipped.
    assert confirm_start(config, prefix="/usr/local") is False
    assert boot(tmp_path)["attempts"] == entry.MAX_ATTEMPTS
    assert confirm_start(config, prefix=tmp_path / "versions" / "0.8.0-aaaaaaaaaaaa" / "venv") is True
    assert boot(tmp_path) == {"candidate": "0.8.0-aaaaaaaaaaaa", "attempts": 0}
    assert confirm_start({}, prefix=tmp_path / "versions" / "0.8.0-aaaaaaaaaaaa" / "venv") is False


def test_main_executes_the_choice_and_falls_back_to_the_image_when_exec_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(entry, "image_version", lambda: IMAGE)
    running = f"{sys.version_info.major}.{sys.version_info.minor}.0"
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa", python=running)
    calls = []

    def execv(executable, argv):
        calls.append((executable, argv))
        if executable == str(python):
            raise OSError("exec format error")

    entry.main({"SKELETON_AGENT_CODE": str(tmp_path)}, execv=execv)
    assert calls == [
        (str(python), [str(python), "-m", "deployment_agent.bootstrap"]),
        (sys.executable, [sys.executable, "-m", "deployment_agent.bootstrap"]),
    ]


def test_a_command_runs_the_same_agent_as_the_daemon_and_is_never_counted(tmp_path, subtests):
    """#990: the operator's commands never run an older image's agent after a self-update."""
    command = ["--config", "/agent/private/agent.json", "journal"]
    image_cli = (IMAGE_PYTHON, [IMAGE_PYTHON, "-m", "deployment_agent", *command])
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    with subtests.test("the volume's newer agent, with the same arguments"):
        assert choose(tmp_path, command=command) == (str(python), [str(python), "-m", "deployment_agent", *command])
        assert not (tmp_path / entry.BOOT_FILE).exists()  # A command is not a start.
    with subtests.test("the image's agent where the daemon would run it"):
        assert choose(tmp_path, SKELETON_AGENT_USE_IMAGE="1", command=command) == image_cli
        for _attempt in range(entry.MAX_ATTEMPTS):
            choose(tmp_path)
        assert choose(tmp_path, command=command) == image_cli
        assert boot(tmp_path)["attempts"] == entry.MAX_ATTEMPTS


def test_main_with_arguments_executes_the_command(tmp_path, monkeypatch):
    monkeypatch.setattr(entry, "image_version", lambda: IMAGE)
    running = f"{sys.version_info.major}.{sys.version_info.minor}.0"
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa", python=running)
    calls = []
    entry.main({"SKELETON_AGENT_CODE": str(tmp_path)}, execv=lambda *call: calls.append(call), arguments=["journal"])
    assert calls == [(str(python), [str(python), "-m", "deployment_agent", "journal"])]
    assert not (tmp_path / entry.BOOT_FILE).exists()


# ------------------------------------------------------------------ why a version did not stay up (#1236)


def boot_error(root):
    return json.loads((root / entry.BOOT_ERROR_FILE).read_text())


def test_a_failed_start_records_its_class_and_code_and_the_fallback_keeps_them(tmp_path):
    from deployment_agent.selfupdate import boot_error as read_boot_error
    from deployment_agent.selfupdate import confirm_start, record_start_failure
    from deployment_agent.storage import AgentError

    version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    running = tmp_path / "versions" / "0.8.0-aaaaaaaaaaaa" / "venv"
    error = AgentError("invalid_state", 500)
    error.args = ("/srv/agent/state/operations/x.json: password=hunter2",)  # Never recorded.
    assert record_start_failure(tmp_path, error, prefix=running) is True
    recorded = boot_error(tmp_path)
    assert {key: recorded[key] for key in ("candidate", "reason", "error_class", "code")} == {
        "candidate": "0.8.0-aaaaaaaaaaaa",
        "reason": "start_failed",
        "error_class": "AgentError",
        "code": "invalid_state",
    }
    assert "hunter2" not in json.dumps(recorded) and "/srv" not in json.dumps(recorded)
    for _attempt in range(entry.MAX_ATTEMPTS):
        choose(tmp_path)
    assert choose(tmp_path) == IMAGE_AGENT
    after = boot_error(tmp_path)
    assert (after["code"], after["reason"], after["fallback"]) == ("invalid_state", "start_failed", True)
    shown = read_boot_error({"agent_root": str(tmp_path)})
    assert shown["code"] == "invalid_state" and shown["fallback"] is True
    # The image's agent never records for the volume's version, nor clears it.
    assert record_start_failure(tmp_path, RuntimeError("x"), prefix="/usr/local") is False
    assert confirm_start({"agent_root": str(tmp_path)}, prefix="/usr/local") is False
    assert (tmp_path / entry.BOOT_ERROR_FILE).exists()
    # The version that serves clears its own record.
    assert confirm_start({"agent_root": str(tmp_path)}, prefix=running) is True
    assert not (tmp_path / entry.BOOT_ERROR_FILE).exists()


def test_a_version_that_never_said_why_is_recorded_by_the_entrypoint(tmp_path):
    version(tmp_path, "0.8.0-aaaaaaaaaaaa")
    for _attempt in range(entry.MAX_ATTEMPTS + 1):
        choose(tmp_path)
    recorded = boot_error(tmp_path)
    assert (recorded["candidate"], recorded["reason"], recorded["fallback"]) == (
        "0.8.0-aaaaaaaaaaaa",
        "start_unconfirmed",
        True,
    )
    assert recorded["version"] == "0.8.0" and "error_class" not in recorded


def test_an_exec_failure_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(entry, "image_version", lambda: IMAGE)
    running = f"{sys.version_info.major}.{sys.version_info.minor}.0"
    python = version(tmp_path, "0.8.0-aaaaaaaaaaaa", python=running)

    def execv(executable, argv):
        if executable == str(python):
            raise OSError("exec format error")

    entry.main({"SKELETON_AGENT_CODE": str(tmp_path)}, execv=execv)
    assert boot_error(tmp_path)["reason"] == "exec_failed"


def test_a_planted_record_out_of_shape_is_never_shown(tmp_path, subtests):
    from deployment_agent.selfupdate import boot_error as read_boot_error

    for case, value in {
        "free text in the code": {"candidate": "0.8.0-a", "reason": "start_failed", "code": "No such file /srv/x"},
        "unknown reason": {"candidate": "0.8.0-a", "reason": "anything"},
        "a path as candidate": {"candidate": "../x", "reason": "start_failed"},
        "not an object": ["start_failed"],
    }.items():
        with subtests.test(case):
            (tmp_path / entry.BOOT_ERROR_FILE).write_text(json.dumps(value))
            shown = read_boot_error({"agent_root": str(tmp_path)})
            assert shown is None or ("code" not in shown and "/srv" not in json.dumps(shown))
