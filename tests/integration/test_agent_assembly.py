"""Each node fetches, verifies and builds its own release (#935), against PostgreSQL.

The primary records where each package comes from and the inputs of each release on the bus; a
follower fetches the bytes itself, checks their SHA-256, verifies them with its own ``upload`` (its
``approved_publishers``) and builds the release, kept only if it is, file by file, the primary's.
The services are fakes; the build (``create_release``) is a fake that writes the planned files.
"""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from deployment_agent import assembly
from deployment_agent.bus import Bus
from deployment_agent.coordination import ClusterSettings, Coordinator
from deployment_agent.storage import AgentError, atomic_json, digest

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not OWNER, reason="TEST_MIGRATION_DATABASE_URL is required.")
posix = pytest.mark.skipif(os.name != "posix", reason="Montar e congelar um release exige um sistema POSIX.")
PACKAGE = b"signed package bytes"


def agent_url():
    url = os.environ.get("TEST_AGENT_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_AGENT_DATABASE_URL is required for the followers' role.")
    return urlsplit(url)._replace(path=urlsplit(OWNER).path).geturl()


class FakeStore:
    """uploads/ under a temporary root (the real Store refuses a root other users can read)."""

    def __init__(self, root):
        self.root = Path(root)

    def path(self, kind, name):
        return self.root / kind / name


class Node:
    """The parts of a DeploymentService that assembly uses, with a fake upload."""

    def __init__(self, tmp_path, coordinator, *, accepts=True):
        self.coordinator = coordinator
        self.bus = Bus(coordinator)
        self.store = FakeStore(tmp_path / f"{coordinator.settings.node_id}-store")
        self.config = {
            "releases_root": str(tmp_path / "releases"),
            "max_upload_bytes": 1024 * 1024,
            "catalogue_sources": [{"id": "official", "github": "owner/name", "publisher": "org.example"}],
        }
        self.accepts = accepts
        self.uploaded = []
        self.backend = SimpleNamespace()

    def upload(self, data, *, origin=None):
        if not self.accepts:
            raise AgentError("package_verification_failed")  # This node does not approve the publisher.
        value = hashlib.sha256(data).hexdigest()
        path = self.store.path("uploads", value)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.uploaded.append(value)
        result = {"digest": value, "kind": "app", "manifest": {}}
        assembly.record_upload(self, data, result, origin)
        return result

    def state(self):
        return {"release": "/releases/1-base", "inventory": {"generation": 1, "apps": []}, "owned_files": {}}


@pytest.fixture
def cluster(tmp_path):
    made = []

    def coordinator(node_id, role, url):
        settings = ClusterSettings(node_id=node_id, role=role, preferred=True, database_url=url)
        made.append(Coordinator(settings, storage_root=tmp_path / "shared"))
        return made[-1]

    try:
        primary = coordinator("node-a", "candidate", OWNER)
        primary.ensure_schema()
        for table in ('"primary"', "node", "artifact", "release_inputs", "source", "blob_meta"):
            primary._execute(f"DELETE FROM skeleton_deploy.{table}")
        assert primary.try_acquire()
        follower = coordinator("node-b", "follower", agent_url())
        yield SimpleNamespace(primary=Node(tmp_path, primary), follower=Node(tmp_path, follower))
    finally:  # The lock is released even when the setup fails: the next test needs it.
        for item in made:
            item.close()


def test_a_package_sent_on_the_primary_reaches_a_follower_by_blob_and_is_verified_there(cluster):
    result = cluster.primary.upload(PACKAGE)
    row = cluster.follower.coordinator.artifact(result["digest"])
    assert row["origin"] == {"type": "blob", "package": result["digest"]}
    assembly.ensure_artifact(cluster.follower, result["digest"])
    assert cluster.follower.uploaded == [result["digest"]]
    assembly.ensure_artifact(cluster.follower, result["digest"])  # Already here: nothing more.
    assert cluster.follower.uploaded == [result["digest"]]


def test_a_publisher_this_node_does_not_approve_is_refused_here(cluster, tmp_path):
    result = cluster.primary.upload(PACKAGE)
    strict = Node(tmp_path / "strict", cluster.follower.coordinator, accepts=False)
    with pytest.raises(AgentError, match="package_verification_failed"):
        assembly.ensure_artifact(strict, result["digest"])


def test_github_origins_need_a_known_source_and_report_an_unreachable_one(cluster, monkeypatch):
    primary = cluster.primary
    value = hashlib.sha256(b"from github").hexdigest()
    origin = {"type": "github", "source": "official", "repository": "owner/name", "tag": "v1", "asset": "a.skapp"}
    primary.coordinator.record_artifact(value, "app", {**origin, "package": value}, 11)
    from deployment_agent import github

    def unreachable(self, repository, tag, *, private=False):
        raise AgentError("github_request_failed", 503)

    monkeypatch.setattr(github.GitHub, "release_by_tag", unreachable)
    with pytest.raises(AgentError) as failed:
        assembly.ensure_artifact(cluster.follower, value)
    assert (failed.value.code, failed.value.status) == ("artifact_source_unreachable", 503)
    primary.coordinator.record_artifact(value, "app", {**origin, "source": "elsewhere", "package": value}, 11)
    with pytest.raises(AgentError, match="artifact_source_unknown"):
        assembly.ensure_artifact(cluster.follower, value)
    primary.coordinator.record_artifact(value, "app", {**origin, "repository": "evil/repo", "package": value}, 11)
    with pytest.raises(AgentError, match="artifact_source_unknown"):
        assembly.ensure_artifact(cluster.follower, value)


def test_the_source_mirror_never_holds_a_token_a_key_or_a_path(cluster):
    sources = [
        {"id": "page", "github": "owner/other", "publisher": "org.example", "channels": ["stable"], "private": True},
        {"id": "local", "path": "/srv/catalogue.json", "publisher": "org.example", "token_file": "/secret"},
    ]
    cluster.primary.coordinator.set_sources(assembly.source_mirror(sources))
    rows = cluster.follower.coordinator.sources()
    assert {key for row in rows for key in row} == {"id", "github", "url", "publisher", "channels", "private"}
    assert "/srv" not in json.dumps(rows) and "/secret" not in json.dumps(rows)
    cluster.primary.coordinator.set_sources(assembly.source_mirror(sources[:1]))
    assert [row["id"] for row in cluster.follower.coordinator.sources()] == ["page"]


def build_files(release, files):
    release.mkdir(parents=True)
    for path, text in files.items():
        (release / path).parent.mkdir(parents=True, exist_ok=True)
        (release / path).write_text(text, encoding="utf-8")


@pytest.fixture
def planned(cluster, tmp_path, monkeypatch):
    """The primary built ``2-plan`` and recorded its inputs; the follower's build is a fake."""
    from deployment_agent.releases import owned_snapshot

    files = {"manage.py": "print('new')\n", "pkg/mod.py": "x = 1\n"}
    primary_release = tmp_path / "primary" / "2-plan"
    build_files(primary_release, files)
    (primary_release / "infrastructure.json").write_text('{"tables": []}\n')
    atomic_json(primary_release / "inventory.json", {"generation": 2}, 0o644)
    owned = owned_snapshot(primary_release)
    atomic_json(primary_release / "owned-files.json", owned, 0o644)
    value = cluster.primary.upload(PACKAGE)["digest"]
    assembly.record_inputs(cluster.primary, primary_release, artifacts=[value], app_ids=[], base_generation=1)
    built = {"files": dict(files)}

    def create_release(config, store, backend, inventory, artifacts, removals, release):
        assert artifacts == [value] and inventory["generation"] == 1
        build_files(release, built["files"])

    monkeypatch.setattr("deployment_agent.releases.create_release", create_release)
    return SimpleNamespace(digest=digest(owned), built=built, root=Path(cluster.follower.config["releases_root"]))


@posix
def test_a_follower_builds_the_planned_release_itself(cluster, planned):
    release = assembly.local_release(cluster.follower, "2-plan", planned.digest)
    assert release == planned.root / "2-plan" and (release / "infrastructure.json").read_text() == '{"tables": []}\n'
    assert assembly.local_release(cluster.follower, "2-plan", planned.digest) == release  # Already built.


@posix
def test_a_diverging_build_is_refused_and_removed(cluster, planned):
    planned.built["files"]["pkg/mod.py"] = "x = 2\n"
    with pytest.raises(AgentError, match="follower_release_mismatch"):
        assembly.local_release(cluster.follower, "2-plan", planned.digest)
    assert not (planned.root / "2-plan").exists()


def test_without_inputs_or_on_another_base_the_follower_does_not_build(cluster, planned, monkeypatch):
    with pytest.raises(AgentError, match="release_inputs_missing"):
        assembly.local_release(cluster.follower, "3-other", planned.digest)
    monkeypatch.setattr(
        Node, "state", lambda self: {"release": "/r/0", "inventory": {"generation": 0}, "owned_files": {}}
    )
    with pytest.raises(AgentError, match="follower_base_mismatch"):
        assembly.local_release(cluster.follower, "2-plan", planned.digest)


def test_unreferenced_origins_and_sent_packages_are_pruned(cluster):
    value = cluster.primary.upload(PACKAGE)["digest"]
    cluster.primary.bus.prune_artifacts({value})
    assert cluster.primary.coordinator.artifact(value) is not None
    cluster.primary.bus.prune_artifacts(set())
    assert cluster.primary.coordinator.artifact(value) is None
    with pytest.raises(AgentError, match="artifact_unavailable"):
        cluster.primary.bus.read_blob(value)


def test_an_agent_package_uploaded_before_the_bus_gets_an_origin_when_targeted(cluster, tmp_path):
    """#936: the primary records a blob for a package it kept without an origin; followers fetch it."""
    path = tmp_path / "agent-release.skapp"
    path.write_bytes(b"agent release package")
    value = hashlib.sha256(path.read_bytes()).hexdigest()
    assembly.ensure_recorded(cluster.primary, value, path)
    assert cluster.follower.coordinator.artifact(value)["origin"] == {"type": "blob", "package": value}
    assert cluster.follower.bus.read_blob(value) == path.read_bytes()
    assembly.ensure_recorded(cluster.primary, value, tmp_path / "missing")  # Already recorded: nothing read.


def test_the_publisher_mirror_holds_public_keys_only_and_reaches_a_follower(cluster):
    """#1042: the app publishers registered on the primary, for a follower's own verification."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from deployment_agent import publishers

    public = Ed25519PrivateKey.generate().public_key()
    pem = public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    fingerprint = publishers.parse_public_key(pem)[1]
    record = {"id": "acme", "public_key_pem": pem, "fingerprint": fingerprint, "added_by": None, "added_at": "x"}
    cluster.primary.coordinator._execute("DELETE FROM skeleton_deploy.publisher")
    cluster.primary.coordinator.set_publishers(publishers.mirror([record]))
    rows = cluster.follower.coordinator.publishers()
    assert rows == [{"id": "acme", "public_key_pem": pem, "fingerprint": fingerprint}]
    follower = cluster.follower
    follower.config["approved_publishers"] = {"org.example": "/k.pem"}
    follower.store.root.mkdir(parents=True, exist_ok=True)
    publishers.sync_mirror(follower)
    assert set(publishers.trust_store(follower.store.root, follower.config)) == {"org.example", "acme"}
    cluster.primary.coordinator.set_publishers([])
    publishers.sync_mirror(follower)
    assert set(publishers.trust_store(follower.store.root, follower.config)) == {"org.example"}


@posix  # The private key file is checked 0600, a POSIX permission.
def test_a_token_sealed_by_a_follower_opens_only_on_the_primary(cluster, tmp_path):
    """#1043: the follower reads the primary's public key from the bus and seals the source's token."""
    from deployment_agent import source_tokens

    primary = cluster.primary
    primary.store.root.mkdir(parents=True, exist_ok=True)
    source_tokens.publish_transport_key(primary)
    published = cluster.follower.coordinator.transport_key()
    assert published and len(published) == 44  # base64 of a 32-byte X25519 public key, nothing else.
    token = "github_pat_cluster-secret-0123456789"
    sealed = source_tokens.seal_forwarded(cluster.follower, "/sources/set", {"id": "page", "token": token})
    assert token not in json.dumps(sealed)
    assert source_tokens.received_token(primary, sealed) == token
