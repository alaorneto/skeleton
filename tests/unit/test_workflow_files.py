"""Workflows that enforce the issue-first flow run trusted code (#331, #424)."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ".claude/skills/dev-workflow"
TEMPLATES = ROOT / SKILL_DIR / "assets" / "workflows"


def _job(text, name, following=None):
    job = text.split(f"\n  {name}:\n", 1)[1]
    return job.split(f"\n  {following}:\n", 1)[0] if following else job


def _checkouts(job):
    """The ``actions/checkout`` steps of a job, in order, each with its ``with:`` block (an ``id:`` may come first)."""
    steps = job.split("\n      - ")[1:]
    return [step for step in steps if "uses: actions/checkout" in step.split("\n        with:", 1)[0]]


def _run_scripts(job):
    """The body of every ``run: |`` block of a job, each up to the next step."""
    return [part.split("\n      - ", 1)[0] for part in job.split("run: |")[1:]]


def test_pr_check_runs_the_validator_from_the_base_commit():
    text = (ROOT / ".github" / "workflows" / "pr-check.yml").read_text(encoding="utf-8")
    assert re.search(r"^on:\n  pull_request:\n", text, re.MULTILINE)
    assert "pull_request_target" not in text
    job = _job(text, "pr-check", "version-preview")
    checkout = _checkouts(job)[0]
    assert "ref: ${{ github.event.pull_request.base.sha }}" in checkout
    assert "persist-credentials: false" in checkout
    assert "contents: read" in job and "issues: read" in job and "pull-requests: read" in job
    assert "write" not in job.split("steps:", 1)[0]
    # Event data (the PR body among it) arrives only through the environment, never interpolated into a script.
    scripts = _run_scripts(job)
    assert scripts and all("${{" not in script for script in scripts)
    assert any('python3 "$script" check-pr' in script for script in scripts)


def test_pr_files_are_read_as_data_and_never_executed():
    job = _job(
        (ROOT / ".github" / "workflows" / "pr-check.yml").read_text(encoding="utf-8"), "pr-check", "version-preview"
    )
    head = _checkouts(job)[1]
    assert "path: .pr-head" in head
    assert "ref: ${{ github.event.pull_request.head.sha }}" in head and "persist-credentials: false" in head
    runs = "\n".join(part.split("\n      - ", 1)[0] for part in job.split("run: |")[1:])
    assert set(re.findall(r"python3 \S+", runs)) == {'python3 "$script"'}
    assert "check --tree .pr-head" in runs
    assert 'script=".pr-head' not in runs and "cd .pr-head" not in runs


def test_version_preview_writes_only_for_same_repository_prs_with_base_code():
    job = _job((ROOT / ".github" / "workflows" / "pr-check.yml").read_text(encoding="utf-8"), "version-preview")
    condition = next(line.strip() for line in job.splitlines() if line.startswith("    if: "))
    assert "github.event.pull_request.head.repo.full_name == github.repository" in condition
    assert "||" not in condition  # the same-repository condition is never bypassed by an alternative
    scripts = _run_scripts(job)
    assert scripts and all("${{" not in script for script in scripts)
    checkout = _checkouts(job)[0]
    assert "ref: ${{ github.event.pull_request.base.sha }}" in checkout
    assert "persist-credentials: false" in checkout


def test_no_workflow_is_triggered_by_pull_request_target():
    """GitHub blocks the trigger on public repositories by default since 2026-12-02 (#1309)."""
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        assert not re.search(r"^  pull_request_target:", path.read_text(encoding="utf-8"), re.MULTILINE), path.name


def test_evidence_runs_after_the_merge_with_the_code_of_the_target_branch():
    text = (ROOT / ".github" / "workflows" / "pr-merged.yml").read_text(encoding="utf-8")
    assert re.search(r"^on:\n  pull_request:\n    types: \[closed\]$", text, re.MULTILINE)
    job = _job(text, "evidence")
    assert "github.event.pull_request.merged == true" in job
    assert "github.event.pull_request.head.repo.full_name == github.repository" in job
    checkout = _checkouts(job)[0]
    assert "ref: ${{ github.event.pull_request.base.ref }}" in checkout
    assert "persist-credentials: false" in checkout


def test_installed_workflows_match_the_skill_templates():
    """Every workflow of the skill is installed exactly as its bootstrap generated it (#625).

    The bootstrap renders the templates (placeholders, conditionals, language) and records the
    sha256 of each generated file, with LF line endings, in the manifest; a hand edit changes
    the digest. ``bootstrap.py doctor`` applies the same rule.
    """
    manifest = json.loads((ROOT / ".github" / "dev-workflow-manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == (ROOT / SKILL_DIR / "VERSION").read_text(encoding="utf-8").strip()
    assert manifest["skill_dir"] == SKILL_DIR
    for template in sorted(TEMPLATES.glob("*.yml")):
        name = f".github/workflows/{template.name}"
        text = (ROOT / name).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert manifest["files"].get(name) == hashlib.sha256(text.encode("utf-8")).hexdigest(), name


def test_every_apt_update_drops_the_runner_images_microsoft_repository():
    """A third-party repository of the runner image refusing (403) never fails a job (#1291)."""
    drop = "sudo find /etc/apt/sources.list.d -name '*microsoft*' -delete"
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"apt-get \$APT_OPTIONS update", text):
            before = text[: match.start()]
            assert before.rfind(drop) > before.rfind("- name:"), f"{path.name}: apt-get update without {drop!r}"
