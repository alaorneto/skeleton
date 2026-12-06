"""The release assets tool and its workflow (#496): no network, minimal wheels in tmp_path."""

import hashlib
import json
import re
from pathlib import Path

import pytest
from packaging.specifiers import SpecifierSet

from skeleton.system.packages import (
    load_trust_store,
    read_release_member,
    validate_catalog,
    validate_package,
    validate_release,
)
from tests.unit.release_helpers import LINUX, core_wheel, lock_for, make_wheel, private_key
from tools import release_artifacts

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release-artifacts.yml"
ASSETS = {
    "django-skeleton-0.6.0.skapp",
    "skeleton-0.6.0.release.skapp",
    "django_skeleton-0.6.0-py3-none-any.whl",
    "skeleton_protocol-0.6.0-py3-none-any.whl",
    "skeleton-index.json",
    "SHA256SUMS",
}


@pytest.fixture
def inputs(tmp_path):
    wheels = tmp_path / "deps"
    dependencies = [
        make_wheel(wheels, "Django", "6.1.3", files={"django/__init__.py": ""}),
        make_wheel(wheels, "asgiref", "3.12.1"),
    ]
    lock = lock_for(tmp_path / "requirements.txt", dependencies)
    recipe = tmp_path / "recipe.json"
    recipe.write_text(
        json.dumps(
            {
                "name": "Skeleton",
                "earliest_source": "0.5.0",
                "index_validity_days": 30,
                "protocols": {"0": "1.0"},
                "targets": [{"id": "cp314-linux-x86_64", "environment": LINUX, "requirements": str(lock)}],
            }
        )
    )
    return {"recipe": recipe, "wheels": wheels, "tmp": tmp_path}


def wheels_for(inputs, version, *, protocol=None):
    """The core wheel pins the protocol library at the agent's own version (#1154): ``protocol``."""
    directory = inputs["tmp"] / f"project-{version}-{protocol}"
    protocol = protocol or version
    return (
        core_wheel(directory, version, requires=("Django==6.1.3", f"skeleton-protocol=={protocol}")),
        make_wheel(directory, "skeleton-deployment-agent", version),
        make_wheel(directory, "skeleton-protocol", protocol, files={"skeleton_protocol/__init__.py": ""}),
    )


def build(inputs, version="0.6.0", *, out=None, extra=(), key=None, publisher="skeleton"):
    core, agent, protocol = wheels_for(inputs, version)
    arguments = [
        "build",
        "--version",
        version,
        "--tag",
        f"v{version}",
        "--out",
        str(out or inputs["tmp"] / f"out-{version}"),
    ]
    arguments += ["--recipe", str(inputs["recipe"]), "--core-wheel", str(core), "--agent-wheel", str(agent)]
    arguments += ["--protocol-wheel", str(protocol), "--wheels-dir", str(inputs["wheels"]), *extra]
    if key is None:
        arguments.append("--ephemeral-key")
    else:
        arguments += ["--private-key", str(key), "--publisher", publisher]
    return release_artifacts.main(arguments)


pytestmark = pytest.mark.posix


def test_rehearsal_builds_the_assets_and_they_verify(inputs, capsys):
    assert build(inputs) == 0
    result = json.loads(capsys.readouterr().out)
    out = inputs["tmp"] / "out-0.6.0"
    assert {path.name for path in out.iterdir()} == ASSETS | {"trust.json"}
    trust = load_trust_store(out / "trust.json")
    validate_package(out / "django-skeleton-0.6.0.skapp", trust)
    release = validate_release(out / "skeleton-0.6.0.release.skapp", trust)
    assert release.manifest["agent"]["version"] == "0.6.0"
    # The protocol library is a wheel of each target, pinned by its lock (#1152).
    (target,) = release.manifest["targets"]
    assert "wheels/skeleton_protocol-0.6.0-py3-none-any.whl" in target["wheels"]
    lock = read_release_member(release, target["lock"]).decode()
    assert "skeleton-protocol==0.6.0 --hash=sha256:" in lock
    index = validate_catalog(out / "skeleton-index.json", trust)
    (entry,) = index["entries"]
    assert entry["component_id"] == "django-skeleton" and entry["artifact"] == "v0.6.0/skeleton-0.6.0.release.skapp"
    assert entry["digest"] == hashlib.sha256((out / "skeleton-0.6.0.release.skapp").read_bytes()).hexdigest()
    sums = dict(line.split("  ")[::-1] for line in (out / "SHA256SUMS").read_text().splitlines())
    assert set(sums) == ASSETS - {"SHA256SUMS"}
    assert sums["skeleton-index.json"] == hashlib.sha256((out / "skeleton-index.json").read_bytes()).hexdigest()
    assert result["release"].endswith("skeleton-0.6.0.release.skapp")
    wheel = out / "django_skeleton-0.6.0-py3-none-any.whl"
    assert result["core_wheel"] == str(wheel)
    assert sums[wheel.name] == hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert "PRIVATE KEY" not in json.dumps(result)


def test_previous_index_accumulates_and_follows_the_line_policy(inputs, capsys):
    key, _ = private_key(inputs["tmp"] / "release.key")
    assert build(inputs, "0.6.0", key=key) == 0
    first = inputs["tmp"] / "out-0.6.0" / "skeleton-index.json"
    capsys.readouterr()
    assert build(inputs, "0.7.0", key=key, extra=("--previous-index", str(first))) == 0
    out = inputs["tmp"] / "out-0.7.0"
    trust = {"skeleton": release_artifacts._public_pem(key)}
    previous, current = validate_catalog(first, trust), validate_catalog(out / "skeleton-index.json", trust)
    assert [e["version"] for e in current["entries"]] == ["0.6.0", "0.7.0"]
    assert current["generation"] > previous["generation"]
    core = validate_package(out / "django-skeleton-0.7.0.skapp", trust).manifest
    assert SpecifierSet(core["migrations"]["from_versions"]) == SpecifierSet(">=0.6.0,<=0.7.0")


def test_previous_index_of_another_publisher_is_refused(inputs, capsys):
    key, _ = private_key(inputs["tmp"] / "release.key")
    assert build(inputs, "0.6.0", key=key) == 0
    first = inputs["tmp"] / "out-0.6.0" / "skeleton-index.json"
    other, _ = private_key(inputs["tmp"] / "other.key")
    with pytest.raises(SystemExit) as raised:
        build(inputs, "0.7.0", key=other, extra=("--previous-index", str(first)))
    assert raised.value.code == 1
    assert not any((inputs["tmp"] / "out-0.7.0").iterdir())


def test_the_core_wheel_must_carry_a_valid_deployment_document(tmp_path):
    with pytest.raises(release_artifacts.ToolError, match="no deployment document"):
        release_artifacts._check_deployment(core_wheel(tmp_path / "without", deployment=False))
    invalid = make_wheel(
        tmp_path / "invalid",
        "django-skeleton",
        "0.6.0",
        files={"skeleton/system/packaging/deployment.json": '{"protocol": "1.0"}'},
    )
    with pytest.raises(release_artifacts.ToolError, match="Invalid deployment document"):
        release_artifacts._check_deployment(invalid)
    assert release_artifacts._check_deployment(core_wheel(tmp_path / "valid"))["protocol"] == "1.0"


def test_no_release_of_a_major_needs_a_newer_agent_than_its_first(tmp_path, subtests):
    """One agent per major (#1145): the recipe fixes the protocol of each major's first release."""
    recipe = {"protocols": {"0": "1.0", "1": "2.0"}}
    with subtests.test("same protocol"):
        release_artifacts._check_protocol(recipe, "0.22.0", {"protocol": "1.0"})
    with subtests.test("an older minor of the protocol"):
        release_artifacts._check_protocol({"protocols": {"0": "1.2"}}, "0.22.0", {"protocol": "1.1"})
    with subtests.test("a newer minor"), pytest.raises(release_artifacts.ToolError, match="above 1.0"):
        release_artifacts._check_protocol(recipe, "0.22.0", {"protocol": "1.1"})
    with subtests.test("another major"), pytest.raises(release_artifacts.ToolError, match="above 2.0"):
        release_artifacts._check_protocol(recipe, "1.3.0", {"protocol": "3.0"})
    with subtests.test("undeclared major"), pytest.raises(release_artifacts.ToolError, match="major 2"):
        release_artifacts._check_protocol(recipe, "2.0.0", {"protocol": "3.0"})
    for name, protocols in {"not a map": [], "major": {"x": "1.0"}, "protocol": {"0": "one"}}.items():
        with subtests.test(name), pytest.raises(release_artifacts.ToolError, match="protocols"):
            path = tmp_path / f"{name}.json"
            path.write_text(
                json.dumps({"targets": [{"id": "a", "environment": {}, "requirements": []}], "protocols": protocols})
            )
            release_artifacts._recipe(path)


def test_wheel_version_must_be_the_release_version(inputs, capsys):
    core, agent, protocol = wheels_for(inputs, "0.6.1")
    out = inputs["tmp"] / "mismatch"
    arguments = ["build", "--ephemeral-key", "--version", "0.6.0", "--tag", "v0.6.0", "--out", str(out)]
    arguments += ["--recipe", str(inputs["recipe"]), "--core-wheel", str(core), "--agent-wheel", str(agent)]
    arguments += ["--protocol-wheel", str(protocol)]
    with pytest.raises(SystemExit) as raised:
        release_artifacts.main([*arguments, "--wheels-dir", str(inputs["wheels"])])
    assert raised.value.code == 1 and "version differs" in capsys.readouterr().err
    assert {path.name for path in out.iterdir()} <= {"trust.json"}


@pytest.mark.parametrize(
    "arguments,message",
    [
        (["--tag", "0.6.0"], "Invalid release tag"),
        (["--tag", "v0.6.0;rm -rf /"], "Invalid release tag"),
        (["--tag", "v0.6.1"], "does not name --version"),
        (["--tag", "v0.6.0", "--private-key", "x.pem"], "does not combine"),
    ],
)
def test_invalid_invocations_are_refused(inputs, capsys, arguments, message):
    with pytest.raises(SystemExit) as raised:
        release_artifacts.main(
            ["build", "--ephemeral-key", "--version", "0.6.0", "--out", str(inputs["tmp"] / "o"), *arguments]
        )
    assert raised.value.code == 1 and message in capsys.readouterr().err


def test_output_directory_must_be_new_or_empty(inputs, capsys):
    out = inputs["tmp"] / "busy"
    out.mkdir()
    (out / "old.txt").write_text("x")
    with pytest.raises(SystemExit):
        build(inputs, out=out)
    assert "--out must not exist" in capsys.readouterr().err


def test_refresh_index_keeps_entries_and_renews_generation(inputs, capsys):
    key, _ = private_key(inputs["tmp"] / "release.key")
    assert build(inputs, "0.6.0", key=key) == 0
    first = inputs["tmp"] / "out-0.6.0" / "skeleton-index.json"
    capsys.readouterr()
    out = inputs["tmp"] / "refreshed"
    arguments = ["refresh-index", "--publisher", "skeleton", "--private-key", str(key), "--previous-index", str(first)]
    assert release_artifacts.main([*arguments, "--out", str(out), "--recipe", str(inputs["recipe"])]) == 0
    trust = {"skeleton": release_artifacts._public_pem(key)}
    old, new = validate_catalog(first, trust), validate_catalog(out / "skeleton-index.json", trust)
    assert new["entries"] == old["entries"] and new["generation"] > old["generation"]
    assert new["expires_at"] >= old["expires_at"]


def test_verify_install_needs_a_matching_interpreter(inputs, capsys, monkeypatch):
    monkeypatch.setattr(release_artifacts, "default_environment", lambda: {**LINUX, "platform_machine": "riscv64"})
    with pytest.raises(SystemExit):
        build(inputs, extra=("--verify-install",))
    assert "matches a recipe target" in capsys.readouterr().err


def test_versioned_recipe_names_the_official_target():
    recipe = json.loads((ROOT / "deploy" / "release" / "recipe.json").read_text(encoding="utf-8"))
    (target,) = recipe["targets"]
    assert target["requirements"] == "requirements.txt" and (ROOT / target["requirements"]).is_file()
    assert target["environment"] == LINUX
    # The current major's first protocol covers the document this checkout ships (#1145).
    document = json.loads((ROOT / "skeleton" / "system" / "packaging" / "deployment.json").read_text())
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
    release_artifacts._check_protocol(recipe, version, document)


def run_blocks(text):
    """The text of every run: block of a workflow (folded lines included)."""
    blocks, current, indent = [], None, 0
    for line in text.splitlines():
        stripped = line.lstrip()
        if current is not None:
            if stripped and len(line) - len(stripped) <= indent:
                blocks.append("\n".join(current))
                current = None
            else:
                current.append(line)
                continue
        match = re.match(r"(\s*)(?:- )?run:\s*(.*)$", line)
        if match:
            indent, current = len(match.group(1)), [match.group(2)]
    if current is not None:
        blocks.append("\n".join(current))
    return blocks


def test_workflow_keeps_least_privilege_and_no_input_interpolation():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^permissions: \{\}$", text, re.M)
    assert text.count("contents: write") == 3  # publish, sandbox-branch and refresh only
    triggers = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "pull_request" not in triggers and {"workflow_dispatch:", "schedule:"} <= set(triggers.split())
    blocks = run_blocks(text)
    assert blocks and not [block for block in blocks if "${{" in block]
    assert "persist-credentials: false" in text and 'rm -f "$RUNNER_TEMP/release.key"' in text
    assert text.count("if: always()") == 2


def test_the_core_wheel_is_attached_with_its_hash_in_the_release_body():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert '"$RUNNER_TEMP"/out/*.whl' in text
    (block,) = [block for block in run_blocks(text) if "gh release edit" in block]
    assert "django_skeleton-" in block and "skeleton_protocol-" in block
    assert "SHA256SUMS" in block and "--notes-file" in block


def test_sandbox_branch_follows_only_the_latest_final_release_forward():
    """#724: the sandbox builds from a branch that moves only after the assets, never backwards."""
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text.split("\n  sandbox-branch:\n", 1)[1].split("\n  refresh:\n", 1)[0]
    assert "needs: publish" in job
    assert "environment:" not in job and "secrets." not in job and "checkout" not in job
    assert "contents: write" in job and "actions:" not in job and "timeout-minutes:" in job
    (block,) = run_blocks(job)
    assert '[ "$latest" != "$TAG" ]' in block  # a pre-release or an old line's hotfix is not latest
    assert "-F force=false" in block and "force=true" not in block and "--force" not in block
    assert "refs/heads/sandbox" in block


def test_release_dispatches_the_artifacts_workflow():
    configuration = (ROOT / ".github" / "dev-workflow.toml").read_text(encoding="utf-8")
    assert 'dispatch_workflow = "release-artifacts.yml"' in configuration
    assert "actions: write" in (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")


def installable(inputs, *, agent_requires):
    """A recipe for this interpreter and an agent wheel with a launcher, for --verify-install."""
    from packaging.markers import default_environment

    environment = {key: default_environment()[key] for key in LINUX}
    recipe = json.loads(inputs["recipe"].read_text())
    recipe["targets"][0]["environment"] = environment
    inputs["recipe"].write_text(json.dumps(recipe))
    directory = inputs["tmp"] / "installable"
    core = core_wheel(directory, "0.6.0", requires=("Django==6.1.3", "skeleton-protocol==0.6.0"))
    agent = make_wheel(
        directory,
        "skeleton-deployment-agent",
        "0.6.0",
        files={
            "deployment_agent/__init__.py": "",
            "deployment_agent/__main__.py": "def main():\n    print('usage')\n",
            "skeleton_deployment_agent-0.6.0.dist-info/entry_points.txt": (
                "[console_scripts]\nskeleton-deployment-agent = deployment_agent.__main__:main\n"
            ),
        },
        requires=agent_requires,
    )
    return core, agent


def verify(inputs, core, agent, name):
    arguments = ["build", "--ephemeral-key", "--version", "0.6.0", "--tag", "v0.6.0", "--verify-install"]
    arguments += ["--out", str(inputs["tmp"] / name), "--recipe", str(inputs["recipe"]), "--core-wheel", str(core)]
    protocol = make_wheel(inputs["tmp"] / f"protocol-{name}", "skeleton-protocol", "0.6.0")
    arguments += ["--protocol-wheel", str(protocol)]
    return release_artifacts.main([*arguments, "--agent-wheel", str(agent), "--wheels-dir", str(inputs["wheels"])])


def test_verify_install_installs_offline_and_refuses_a_diverging_agent_pin(inputs, capsys):
    core, agent = installable(inputs, agent_requires=("django-skeleton==0.6.0", "asgiref==3.12.1"))
    assert verify(inputs, core, agent, "installed") == 0
    capsys.readouterr()
    core, agent = installable(inputs, agent_requires=("django-skeleton==0.6.0", "asgiref==9.9.9"))
    with pytest.raises(SystemExit) as raised:
        verify(inputs, core, agent, "diverging")
    assert raised.value.code == 1 and "command failed" in capsys.readouterr().err


def test_a_core_release_attaches_no_agent_and_pins_the_agent_s_protocol_library(inputs, capsys, subtests):
    """#1154: the protocol library has the agent's version, which the core wheel pins."""
    core, agent, protocol = wheels_for(inputs, "0.6.0", protocol="1.0.0")
    arguments = ["build", "--ephemeral-key", "--version", "0.6.0", "--tag", "v0.6.0", "--recipe", str(inputs["recipe"])]
    arguments += ["--core-wheel", str(core), "--agent-wheel", str(agent), "--wheels-dir", str(inputs["wheels"])]
    with subtests.test("the pinned library"):
        out = inputs["tmp"] / "pinned"
        assert release_artifacts.main([*arguments, "--protocol-wheel", str(protocol), "--out", str(out)]) == 0
        names = {path.name for path in out.iterdir()}
        assert "skeleton_protocol-1.0.0-py3-none-any.whl" in names
        assert not any(name.startswith("skeleton_deployment_agent") for name in names)
    with subtests.test("another library"), pytest.raises(SystemExit):
        other = make_wheel(inputs["tmp"] / "other", "skeleton-protocol", "0.6.0")
        release_artifacts.main([*arguments, "--protocol-wheel", str(other), "--out", str(inputs["tmp"] / "other-out")])
    assert "the version the core wheel pins" in capsys.readouterr().err


def test_a_core_release_of_major_0_carries_the_transition_agent_stamped_with_its_version(inputs, capsys):
    """Agents before 1.0.0 replace themselves only from an agent of the release's version (#1154)."""
    core, _, protocol = wheels_for(inputs, "0.6.0", protocol="1.0.0")
    out = inputs["tmp"] / "transition"
    arguments = ["build", "--ephemeral-key", "--version", "0.6.0", "--tag", "v0.6.0", "--out", str(out)]
    arguments += ["--recipe", str(inputs["recipe"]), "--core-wheel", str(core), "--protocol-wheel", str(protocol)]
    assert release_artifacts.main([*arguments, "--wheels-dir", str(inputs["wheels"])]) == 0
    release = validate_release(out / "skeleton-0.6.0.release.skapp", load_trust_store(out / "trust.json"))
    assert release.manifest["agent"]["version"] == "0.6.0"
    assert read_release_member(release, release.manifest["agent"]["wheel"]).startswith(b"PK")
    assert release_artifacts._embeds_agent("0.21.0") and not release_artifacts._embeds_agent("1.0.0")


def test_the_agent_lock_keeps_only_the_agent_s_closure():
    lock = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    names = json.loads((ROOT / "deploy" / "release" / "recipe.json").read_text())["agent_requirements"]
    cut = release_artifacts._agent_lock(lock, names)
    assert sorted(re.findall(r"(?m)^([a-z0-9-]+)==", cut)) == sorted(names)
    assert "# via" not in cut and not cut.rstrip().endswith("\\") and cut.count("--hash=sha256:") >= len(names)
    with pytest.raises(release_artifacts.ToolError):
        release_artifacts._agent_lock(lock, ["not-locked"])


def test_the_agent_runtime_dependencies_are_the_recipe_s_agent_requirements():
    import tomllib

    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    agent = tomllib.loads((ROOT / "deployment_agent" / "pyproject.toml").read_text(encoding="utf-8"))
    names = json.loads((ROOT / "deploy" / "release" / "recipe.json").read_text())["agent_requirements"]
    direct = {canonicalize_name(Requirement(item).name) for item in agent["project"]["dependencies"]}
    assert direct <= {canonicalize_name(name) for name in names}


def agent_inputs(inputs, version="1.0.0", protocol="1.0"):
    directory = inputs["tmp"] / f"agent-{version}"
    wheel = make_wheel(
        directory,
        "skeleton-deployment-agent",
        version,
        files={"deployment_agent/__init__.py": "", "deployment_agent/recipe.py": f'AGENT_PROTOCOL = "{protocol}"\n'},
    )
    dependency = make_wheel(inputs["tmp"] / "agent-deps", "packaging", "26.4")
    lock = lock_for(inputs["tmp"] / "agent-lock.txt", [dependency])
    recipe = json.loads(inputs["recipe"].read_text())
    recipe["targets"][0]["requirements"] = str(lock)
    recipe["agent_requirements"] = ["packaging"]
    inputs["recipe"].write_text(json.dumps(recipe))
    return wheel, dependency.parent


def agent_release(inputs, version="1.0.0", *, key, extra=(), protocol="1.0"):
    wheel, wheels = agent_inputs(inputs, version, protocol)
    arguments = ["agent", "--version", version, "--tag", f"agent-v{version}", "--recipe", str(inputs["recipe"])]
    arguments += [
        "--agent-wheel",
        str(wheel),
        "--wheels-dir",
        str(wheels),
        "--out",
        str(inputs["tmp"] / f"a-{version}"),
    ]
    arguments += ["--private-key", str(key), "--publisher", "skeleton", *extra]
    return release_artifacts.main(arguments)


def test_an_agent_release_signs_its_package_and_accumulates_the_agent_index(inputs, capsys):
    from skeleton_protocol.agent_package import validate_agent_index, validate_agent_package

    key, _ = private_key(inputs["tmp"] / "release.key")
    trust = {"skeleton": release_artifacts._public_pem(key)}
    assert agent_release(inputs, "1.0.0", key=key) == 0
    out = inputs["tmp"] / "a-1.0.0"
    assert {path.name for path in out.iterdir()} == {
        "skeleton-deployment-agent-1.0.0.agent.skapp",
        "skeleton-agent-index.json",
        "SHA256SUMS",
    }
    package = validate_agent_package(out / "skeleton-deployment-agent-1.0.0.agent.skapp", trust)
    assert (package.manifest["protocol"], package.manifest["version"]) == ("1.0", "1.0.0")
    (entry,) = validate_agent_index(out / "skeleton-agent-index.json", trust)["entries"]
    assert entry["artifact"] == "agent-v1.0.0/skeleton-deployment-agent-1.0.0.agent.skapp"
    capsys.readouterr()
    previous = ("--previous-index", str(out / "skeleton-agent-index.json"), "--security")
    assert agent_release(inputs, "1.0.1", key=key, extra=previous) == 0
    body = validate_agent_index(inputs["tmp"] / "a-1.0.1" / "skeleton-agent-index.json", trust)
    assert [(e["version"], e["security"]) for e in body["entries"]] == [("1.0.0", False), ("1.0.1", True)]
    capsys.readouterr()
    with pytest.raises(SystemExit):  # Immutable: the same version again.
        agent_release(
            inputs,
            "1.0.0",
            key=key,
            extra=("--previous-index", str(out / "skeleton-agent-index.json"), "--out", str(inputs["tmp"] / "again")),
        )
    assert "immutable" in capsys.readouterr().err


def test_an_agent_release_is_refused_off_its_tag_or_its_protocol_major(inputs, capsys, subtests):
    key, _ = private_key(inputs["tmp"] / "release.key")
    with subtests.test("core tag"), pytest.raises(SystemExit):
        release_artifacts.main(["agent", "--ephemeral-key", "--version", "1.0.0", "--tag", "v1.0.0", "--out", "x"])
    assert "Invalid agent tag" in capsys.readouterr().err
    with subtests.test("major of another protocol"), pytest.raises(SystemExit):
        agent_release(inputs, "1.0.0", key=key, protocol="2.0")
    assert "major" in capsys.readouterr().err


AGENT_WORKFLOW = ROOT / ".github" / "workflows" / "agent-release.yml"


def test_the_agent_workflow_keeps_the_key_in_its_environment_and_never_becomes_latest():
    """#1154: like the core's artifacts, and the core index stays on the latest release."""
    text = AGENT_WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^permissions: \{\}$", text, re.M)
    triggers = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "pull_request" not in triggers and "workflow_dispatch:" in triggers
    assert not [block for block in run_blocks(text) if "${{" in block]
    before, publish = text.split("\n  publish:\n", 1)
    assert "environment: release" in publish and "environment:" not in before
    assert "persist-credentials: false" in publish and 'rm -f "$RUNNER_TEMP/release.key"' in publish
    assert "--latest=false" in publish and "release_artifacts.py agent" in publish
    assert "agent_release.py apply" in text and "agent:release" in text
