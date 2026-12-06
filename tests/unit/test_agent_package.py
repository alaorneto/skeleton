"""The agent's own signed package and the publisher's agent index (#1153)."""

import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest

from skeleton_protocol import agent_package
from skeleton_protocol.agent_package import (
    agent_index_entry,
    build_agent_index,
    build_agent_package,
    inspect_agent_package,
    read_agent_member,
    validate_agent_index,
    validate_agent_manifest,
    validate_agent_package,
)
from skeleton_protocol.errors import PackageError
from skeleton_protocol.release import package_kind
from tests.unit.release_helpers import LINUX, PUBLISHER, lock_for, make_wheel, private_key

pytestmark = pytest.mark.posix


def agent_build(tmp_path, version="1.0.0", *, protocol="1.0", security=False, name="agent.skapp", key=None):
    private, public = key or private_key(tmp_path / "publisher.pem")
    folder = tmp_path / f"in-{version}-{name}"
    wheel = make_wheel(folder / "agent", "skeleton-deployment-agent", version)
    dependency = make_wheel(folder / "wheels", "packaging", "26.4")
    target = {
        "id": "cp314-manylinux_2_28_x86_64",
        "environment": dict(LINUX),
        "lock": lock_for(folder / "lock.txt", [dependency]),
        "wheels": [dependency],
    }
    path = build_agent_package(
        wheel,
        tmp_path / name,
        private,
        publisher=PUBLISHER,
        protocol=protocol,
        targets=[target],
        security=security,
        release_notes="Fixes.",
    )
    return path, {PUBLISHER: public}, (private, public)


def test_an_agent_package_is_signed_and_carries_only_the_agent_and_its_locked_dependencies(tmp_path):
    path, trust, _ = agent_build(tmp_path)
    verified = validate_agent_package(path, trust)
    manifest = verified.manifest
    assert package_kind(path) == "agent"
    assert (manifest["kind"], manifest["version"], manifest["protocol"]) == ("agent", "1.0.0", "1.0")
    assert manifest["agent"]["wheel"] == "agent/skeleton_deployment_agent-1.0.0-py3-none-any.whl"
    assert sorted(item["role"] for item in manifest["files"]) == ["agent", "lock", "wheel"]
    assert "security" not in manifest
    assert read_agent_member(verified, manifest["agent"]["wheel"]).startswith(b"PK")
    assert inspect_agent_package(path)["trusted"] is False


def test_an_agent_package_is_refused_unless_signed_by_a_trusted_publisher(tmp_path, subtests):
    path, _, _ = agent_build(tmp_path)
    _, other = private_key(tmp_path / "other.pem")
    with subtests.test("another key"), pytest.raises(PackageError):
        validate_agent_package(path, {PUBLISHER: other})
    with subtests.test("unknown publisher"), pytest.raises(PackageError):
        validate_agent_package(path, {"someone-else": other})
    with subtests.test("no trust store"), pytest.raises(PackageError):
        validate_agent_package(path, None)


def test_a_changed_member_or_manifest_is_refused(tmp_path, subtests):
    path, trust, _ = agent_build(tmp_path)
    with zipfile.ZipFile(path) as archive:
        members = {info.filename: archive.read(info) for info in archive.infolist()}
    for name, change in {
        "wheel bytes": ("wheels/packaging-26.4-py3-none-any.whl", b"PK changed"),
        "manifest": ("manifest.json", members["manifest.json"].replace(b'"1.0.0"', b'"1.0.1"', 1)),
    }.items():
        with subtests.test(name), pytest.raises(PackageError):
            changed = tmp_path / f"changed-{name}.skapp"
            with zipfile.ZipFile(changed, "w") as archive:
                for member, data in members.items():
                    archive.writestr(member, change[1] if member == change[0] else data)
            validate_agent_package(changed, trust)


def test_the_agent_major_is_the_major_of_the_protocol_it_runs(tmp_path, subtests):
    path, trust, _ = agent_build(tmp_path)
    manifest = validate_agent_package(path, trust).manifest
    for name, change in {
        "major differs": {"protocol": "2.0"},
        "malformed protocol": {"protocol": "1"},
        "core kind": {"kind": "core"},
        "other component": {"component_id": "django-skeleton"},
        "unknown format": {"agent_format": 2},
        "security not a flag": {"security": "yes"},
        "unknown field": {"extra": 1},
        "agent wheel not in the inventory": {"agent": {**manifest["agent"], "sha256": "0" * 64}},
    }.items():
        with subtests.test(name), pytest.raises(PackageError):
            validate_agent_manifest({**json.loads(json.dumps(manifest)), **change})
    with subtests.test("builder refuses"), pytest.raises(PackageError):
        agent_build(tmp_path, protocol="2.0", name="mismatch.skapp")


def test_an_agent_package_never_carries_a_component_package(tmp_path):
    path, trust, _ = agent_build(tmp_path)
    manifest = json.loads(json.dumps(validate_agent_package(path, trust).manifest))
    manifest["files"].append({"path": "packages/core.skapp", "size": 1, "sha256": "0" * 64, "role": "package"})
    with pytest.raises(PackageError):
        validate_agent_manifest(manifest)


def test_a_security_fix_says_so(tmp_path):
    path, trust, _ = agent_build(tmp_path, security=True)
    assert validate_agent_package(path, trust).manifest["security"] is True


def expires(days=30):
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def index(tmp_path, *, generation=1, channel="stable", days=30, name="agent-index.json"):
    path, trust, key = agent_build(tmp_path, name=f"{name}.skapp")
    verified = validate_agent_package(path, trust)
    entry = agent_index_entry(verified, artifact="agent-v1.0.0/" + path.name, channel=channel)
    output = build_agent_index(
        [entry], tmp_path / name, key[0], publisher=PUBLISHER, generation=generation, expires_at=expires(days)
    )
    return output, trust, entry, verified


def test_the_agent_index_lists_signed_agent_packages(tmp_path):
    path, trust, entry, verified = index(tmp_path)
    body = validate_agent_index(path, trust)
    assert body["entries"] == [entry]
    assert (entry["version"], entry["protocol"], entry["digest"]) == ("1.0.0", "1.0", verified.digest)
    assert entry["notes"] == "Fixes." and entry["security"] is False
    assert validate_agent_index(json.loads(path.read_bytes()), trust)["generation"] == 1


def test_the_agent_index_refuses_rollback_expiry_and_other_signatures(tmp_path, subtests):
    path, trust, _, _ = index(tmp_path, generation=3)
    with subtests.test("older generation"), pytest.raises(PackageError):
        validate_agent_index(path, trust, minimum_generation=4)
    with subtests.test("expired"), pytest.raises(PackageError):
        validate_agent_index(path, trust, now=datetime.now(UTC) + timedelta(days=60))
    assert validate_agent_index(path, trust, now=datetime.now(UTC) + timedelta(days=60), allow_expired=True)
    with subtests.test("another key"), pytest.raises(PackageError):
        _, other = private_key(tmp_path / "other.pem")
        validate_agent_index(path, {PUBLISHER: other})
    with subtests.test("changed body"), pytest.raises(PackageError):
        envelope = json.loads(path.read_bytes())
        envelope["index"]["entries"][0]["security"] = True
        validate_agent_index(envelope, trust)
    with subtests.test("unknown index format"), pytest.raises(PackageError):
        envelope = json.loads(path.read_bytes())
        envelope["index"]["agent_index"] = 2
        validate_agent_index(envelope, trust)


def test_the_agent_index_offers_only_the_channels_asked(tmp_path):
    path, trust, _, _ = index(tmp_path, channel="beta")
    assert validate_agent_index(path, trust)["entries"] == []
    assert len(validate_agent_index(path, trust, channels=("stable", "beta"))["entries"]) == 1


def test_an_expired_agent_index_is_never_published(tmp_path):
    with pytest.raises(PackageError):
        index(tmp_path, days=-1)


def test_an_index_entry_requires_a_trusted_verified_package(tmp_path):
    path, _, _ = agent_build(tmp_path)
    with pytest.raises(PackageError):
        agent_index_entry(agent_package.inspect_agent_package(path), artifact="agent-v1.0.0/agent.skapp")
