"""The agent's own version, changelog and coherence check (#1154), on a throwaway git repository."""

import json
import subprocess

import pytest

from tools import agent_release

AGENT = '[project]\nname = "skeleton-deployment-agent"\nversion = "0.20.0"\n'
PROTOCOL = '[project]\nname = "skeleton-protocol"\nversion = "0.20.0"\n'
CORE = '[project]\nname = "django-skeleton"\nversion = "0.21.0"\ndependencies = ["skeleton-protocol==0.20.0"]\n'


def git(root, *arguments):
    subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name, value in {"NAME": "Test", "EMAIL": "test@example.test"}.items():
        monkeypatch.setenv(f"GIT_AUTHOR_{name}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{name}", value)
    files = {
        "deployment_agent/pyproject.toml": AGENT,
        "deployment_agent/recipe.py": 'AGENT_PROTOCOL = "1.0"\n',
        "deployment_agent/CHANGELOG.md": agent_release.CHANGELOG_HEADER,
        "skeleton_protocol/pyproject.toml": PROTOCOL,
        "pyproject.toml": CORE,
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "chore: initial")
    return tmp_path


def commit(root, path, message, text="x"):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(target.read_text(encoding="utf-8") + text if target.exists() else text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def release(root):
    result = agent_release.apply(root, today="2026-12-06")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", f"chore(agent): versão {result['next']}")
    git(root, "tag", "-a", f"agent-v{result['next']}", "-m", result["next"])
    return result


def test_the_first_own_version_is_the_protocol_major(repo):
    result = agent_release.plan(repo)
    assert (result["tag"], result["current"], result["next"], result["level"]) == (None, None, "1.0.0", "initial")
    release(repo)
    assert agent_release.versions(repo) == {"agent": "1.0.0", "protocol": "1.0.0", "core_pin": "1.0.0"}
    changelog = (repo / agent_release.CHANGELOG).read_text(encoding="utf-8")
    assert changelog.startswith(agent_release.CHANGELOG_HEADER) and "## 1.0.0 — 2026-12-06" in changelog
    assert "protocolo de implantação 1.0" in agent_release.notes(repo, "1.0.0")
    assert agent_release.check(repo) == []


def test_the_level_comes_from_the_agent_s_commits_only(repo, subtests):
    release(repo)
    with subtests.test("nothing touched the agent"):
        commit(repo, "skeleton/x.py", "feat: core only")
        commit(repo, "deployment_agent/notes.txt", "docs(agent): explain")
        assert agent_release.plan(repo)["next"] is None
        assert agent_release.main(["--root", str(repo), "plan", "--require-changes"]) == 1
    with subtests.test("a fix is a patch"):
        commit(repo, "skeleton_protocol/x.py", "fix(protocol): refuse a short key")
        assert agent_release.plan(repo)["next"] == "1.0.1"
    with subtests.test("a feat is a minor"):
        commit(repo, "deployment_agent/y.py", "feat(agent): a new command")
        result = agent_release.plan(repo)
        assert (result["next"], result["level"]) == ("1.1.0", "minor")
    release(repo)
    section = agent_release.notes(repo, "1.1.0")
    assert "### Funcionalidades" in section and "- a new command (" in section
    assert "### Correções" in section and "refuse a short key" in section and "explain" not in section


def test_an_incompatible_change_needs_a_new_protocol_major(repo, subtests):
    release(repo)
    with subtests.test("refused within the protocol major"):
        commit(repo, "deployment_agent/z.py", "feat(agent)!: drop a command")
        with pytest.raises(agent_release.ToolError, match="protocol major"):
            agent_release.plan(repo)
    with subtests.test("with the new protocol major"):
        (repo / "deployment_agent/recipe.py").write_text('AGENT_PROTOCOL = "2.0"\n', encoding="utf-8")
        git(repo, "commit", "-q", "-am", "feat(agent)!: protocol 2")
        result = agent_release.plan(repo)
        assert (result["next"], result["level"], result["protocol"]) == ("2.0.0", "major", "2.0")


def test_a_version_written_by_hand_or_diverging_is_refused(repo, subtests):
    with subtests.test("before the first tag, only coherence"):
        assert agent_release.check(repo) == []
    release(repo)
    with subtests.test("by hand"):
        path = repo / "deployment_agent/pyproject.toml"
        path.write_text(path.read_text().replace('"1.0.0"', '"1.0.5"'), encoding="utf-8")
        problems = agent_release.check(repo)
        assert any("differ" in problem for problem in problems)
        assert any("only agent_release.py writes it" in problem for problem in problems)
    with subtests.test("apply refuses an incoherent tree"):
        commit(repo, "deployment_agent/w.py", "fix(agent): w")
        with pytest.raises(agent_release.ToolError):
            agent_release.apply(repo)


def test_an_agent_release_label_needs_a_change_to_the_agent(repo, capsys):
    git(repo, "checkout", "-q", "-b", "work")
    commit(repo, "docs/x.md", "docs: core only")
    assert agent_release.check_pr(repo, "main") != []
    commit(repo, "skeleton_protocol/x.py", "fix(protocol): x")
    assert agent_release.check_pr(repo, "main") == []
    assert agent_release.main(["--root", str(repo), "check-pr", "--base", "main"]) == 0


@pytest.mark.skipif(not (agent_release.ROOT / ".git").exists(), reason="Needs the git checkout.")
def test_the_versioned_tree_is_coherent_and_its_plan_runs():
    """The checkout itself: agent, library and core pin agree; the plan computes a version."""
    assert agent_release.check(agent_release.ROOT) == []
    result = agent_release.plan(agent_release.ROOT)
    assert json.dumps(result) and result["protocol"].split(".")[0] == str(agent_release.protocol(agent_release.ROOT)[0])
