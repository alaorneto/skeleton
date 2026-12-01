"""Assets do frontend nos PRs do Dependabot (tools/workflow/dependabot_assets.py, #1073)."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from tools.workflow.dependabot_assets import (
    ASSETS,
    DELETED,
    FILES,
    MAX_FILE_BYTES,
    WOFF2_MAGIC,
    allowed,
    apply,
    artifact_problems,
    check_artifact,
    collect,
    main,
)

ROOT = Path(__file__).resolve().parents[2]


def artifact(tmp_path: Path, files: dict[str, bytes], deleted: str = "") -> Path:
    directory = tmp_path / "artifact"
    for name, data in files.items():
        path = directory / FILES / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    directory.mkdir(exist_ok=True)
    (directory / DELETED).write_bytes(deleted.encode("utf-8"))
    return directory


def test_every_committed_build_output_is_allowed():
    """The allowlist covers what frontend/scripts/build.mjs writes today (VENDOR.json lists it)."""
    import json

    assets = ROOT / ASSETS
    vendor = json.loads((assets / "vendor" / "VENDOR.json").read_text(encoding="utf-8"))
    outputs = {*vendor["files"], "site.css", "favicon.svg", "markdown_editor.LICENSES.txt", "vendor/VENDOR.json"}
    assert {name for name in outputs if not allowed(name)} == set()
    # Hand-written assets of the same folder are not build outputs.
    assert not allowed("site.js") and not allowed("reference_picker.js")


@pytest.mark.parametrize(
    "name",
    [
        "../site.css",
        "vendor/../site.css",
        "/site.css",
        "site.js",
        "templates/base.html",
        "vendor/flowbite-4.0.2/other.js",
        "vendor/evil-1.0.0/flowbite.min.js",
        "markdown_editor-chunk-abc.js",
        "markdown_editor-chunk-6RTOGJD4.js.map",
        "vendor/ibm-plex-sans-5.3.0/ibm-plex-sans-cyrillic-wght-normal.woff2",
    ],
)
def test_allowed_refuses_paths_the_build_does_not_write(name):
    assert not allowed(name)


def test_check_artifact_accepts_build_outputs_and_deletions(tmp_path, capsys):
    directory = artifact(
        tmp_path,
        {
            "markdown_editor.js": b"export{};\n",
            "markdown_editor-source-mode-BUL3B5PP.js": b"export{};\n",
            "vendor/VENDOR.json": b"{}\n",
            "vendor/ibm-plex-sans-5.3.1/ibm-plex-sans-latin-wght-normal.woff2": WOFF2_MAGIC + b"\x00\r\n",
        },
        "markdown_editor-source-mode-SHPGZSUB.js\n",
    )
    assert check_artifact(directory) == 0
    assert "válidos" in capsys.readouterr().out


def test_check_artifact_accepts_deletions_only(tmp_path):
    directory = tmp_path / "artifact"
    directory.mkdir()
    (directory / DELETED).write_text("markdown_editor-chunk-6RTOGJD4.js\n", encoding="utf-8")
    assert artifact_problems(directory) == []


@pytest.mark.parametrize(
    ("files", "deleted", "expected"),
    [
        ({"site.js": b"x\n"}, "", "não gera"),
        ({"site.css": b"x\r\n"}, "", "LF"),
        ({"site.css": b"x"}, "", "LF"),
        ({"site.css": b"\xff\xfe\n"}, "", "UTF-8"),
        ({"vendor/ibm-plex-sans-5.3.0/ibm-plex-sans-latin-wght-normal.woff2": b"<script>\n"}, "", "WOFF2"),
        ({}, "../../../templates/base.html\n", "não gera"),
        ({"site.css": b"x\n"}, "site.css\n", "repetido"),
        ({}, "", "não muda nada"),
    ],
)
def test_check_artifact_refuses_tampered_artifacts(tmp_path, files, deleted, expected):
    problems = artifact_problems(artifact(tmp_path, files, deleted))
    assert any(expected in problem for problem in problems), problems


def test_check_artifact_refuses_unexpected_layout_and_large_files(tmp_path):
    directory = artifact(tmp_path, {"site.css": b"x\n"})
    (directory / "extra.txt").write_text("x\n", encoding="utf-8")
    assert any("só a pasta" in problem for problem in artifact_problems(directory))

    missing = tmp_path / "missing"
    (missing / FILES).mkdir(parents=True)
    assert artifact_problems(missing)

    big = artifact(tmp_path / "big", {"markdown_editor.js": b"a" * MAX_FILE_BYTES + b"\n"})
    assert any("maior que" in problem for problem in artifact_problems(big))


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_check_artifact_refuses_symlinks(tmp_path):
    outside = tmp_path / "secret"
    outside.write_text("x\n", encoding="utf-8")
    directory = artifact(tmp_path, {})
    (directory / FILES).mkdir()
    (directory / FILES / "site.css").symlink_to(outside)
    assert any("link simbólico" in problem for problem in artifact_problems(directory))


def test_apply_writes_and_deletes_only_inside_the_assets_folder(tmp_path):
    root = tmp_path / "pr"
    assets = root / ASSETS
    (assets / "vendor").mkdir(parents=True)
    (assets / "markdown_editor-chunk-OLDOLD00.js").write_text("old\n", encoding="utf-8")
    (assets / "site.js").write_text("keep\n", encoding="utf-8")
    directory = artifact(
        tmp_path,
        {"markdown_editor-chunk-NEWNEW00.js": b"new\n", "vendor/VENDOR.json": b"{}\n"},
        "markdown_editor-chunk-OLDOLD00.js\n",
    )
    assert apply(directory, root) == 0
    assert sorted(path.relative_to(assets).as_posix() for path in assets.rglob("*") if path.is_file()) == [
        "markdown_editor-chunk-NEWNEW00.js",
        "site.js",
        "vendor/VENDOR.json",
    ]


def test_apply_refuses_an_invalid_artifact_without_writing(tmp_path):
    root = tmp_path / "pr"
    (root / ASSETS).mkdir(parents=True)
    directory = artifact(tmp_path, {"site.css": b"x\n", "site.js": b"x\n"})
    assert apply(directory, root) == 1
    assert list((root / ASSETS).iterdir()) == []


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_collect_copies_changed_files_and_lists_deletions(tmp_path):
    root = tmp_path / "repo"
    assets = root / ASSETS
    (assets / "vendor").mkdir(parents=True)
    for name in ("site.css", "markdown_editor-chunk-OLDOLD00.js", "vendor/VENDOR.json"):
        (assets / name).write_bytes(b"v1\n")
    (root / "README.md").write_bytes(b"x\n")
    _git(root, "init", "-q")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base")
    (assets / "site.css").write_bytes(b"v2\n")
    (assets / "markdown_editor-chunk-OLDOLD00.js").unlink()
    (assets / "markdown_editor-chunk-NEWNEW00.js").write_bytes(b"v2\n")
    (root / "README.md").write_bytes(b"outside\n")

    out = tmp_path / "artifact"
    assert collect(out, root) == 0
    assert sorted(path.relative_to(out / FILES).as_posix() for path in (out / FILES).rglob("*") if path.is_file()) == [
        "markdown_editor-chunk-NEWNEW00.js",
        "site.css",
    ]
    assert (out / DELETED).read_text(encoding="utf-8") == "markdown_editor-chunk-OLDOLD00.js\n"
    assert artifact_problems(out) == []


def test_main_refuses_unknown_arguments(capsys):
    assert main(["collect"]) == 2
    assert main(["apply", "x"]) == 2
    assert "uso:" in capsys.readouterr().err


def test_workflow_runs_the_build_without_secrets_and_commits_with_the_base_validator():
    workflow = (ROOT / ".github" / "workflows" / "dependabot-assets.yml").read_text(encoding="utf-8")
    build, commit = workflow.split("\n  commit:\n", 1)
    assert "secrets." not in build
    assert re.search(r"^\s+contents: write", workflow, re.MULTILINE) is None
    assert "npm ci --ignore-scripts" in build
    assert "persist-credentials: false" in build
    # The job holding the token never runs the PR's code: only the base copy of the validator.
    assert "ref: ${{ github.event.pull_request.base.sha }}" in commit
    assert re.findall(r"python3 (\S+dependabot_assets\.py)", commit) == [
        "trusted/tools/workflow/dependabot_assets.py",
        "trusted/tools/workflow/dependabot_assets.py",
    ]
    assert re.search(r"^\s+npm ", commit, re.MULTILINE) is None
    # The same Node version as the CI job that checks the assets.
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert set(re.findall(r'node-version: "(\d+)"', workflow)) == set(re.findall(r'node-version: "(\d+)"', ci))
