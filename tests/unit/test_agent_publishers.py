"""App publishers registered from the platform page (#1042): kept by the agent, limited to apps."""

import hashlib
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from deployment_agent import publishers, sources  # noqa: E402
from deployment_agent.catalogue import cached_entries, refresh_sources  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import build_catalog, build_release, catalog_entry, validate_package  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402
from tests.unit.release_helpers import (  # noqa: E402
    LINUX,
    app_package,
    core_package,
    lock_for,
    make_wheel,
    private_key,
    public_pem,
)

pytestmark = pytest.mark.posix
ACTOR = "11111111-2222-4333-8444-555555555555"
MANAGED = "acme"


def pem_of(public_key):
    return public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode(
        "ascii"
    )


def fingerprint_of(public_key):
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


@pytest.fixture
def keys(tmp_path):
    (tmp_path / "keys").mkdir()
    official_private, official_public = private_key(tmp_path / "keys" / "official.pem")
    managed_private, managed_public = private_key(tmp_path / "keys" / "acme.pem")
    return SimpleNamespace(
        official_private=official_private,
        official_public=public_pem(official_public, tmp_path / "keys" / "official.pub.pem"),
        managed_private=managed_private,
        managed_pem=pem_of(managed_public),
        managed_fingerprint=fingerprint_of(managed_public),
    )


@pytest.fixture
def service(tmp_path, keys):
    service = bare_service(tmp_path)
    service.config["approved_publishers"] = {"org.example": str(keys.official_public)}
    return service


def code_of(call):
    with pytest.raises(AgentError) as raised:
        call()
    return raised.value.code, raised.value.status


def register(service, keys, **changes):
    payload = {"id": MANAGED, "public_key": keys.managed_pem, "fingerprint": keys.managed_fingerprint, **changes}
    return publishers.add_publisher(service, payload, actor_id=ACTOR)


# ---------------------------------------------------------------------------- the key


def test_fingerprint_is_the_sha256_of_the_der_public_key(keys):
    pem, fingerprint = publishers.parse_public_key(keys.managed_pem)
    assert fingerprint == keys.managed_fingerprint and pem == keys.managed_pem
    assert publishers.parse_public_key("\n  " + keys.managed_pem + "\n")[1] == fingerprint


def test_private_rsa_and_garbage_keys_are_refused(keys):
    rsa_public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    assert code_of(lambda: publishers.parse_public_key(Path(keys.managed_private).read_text())) == (
        "publisher_key_private",
        400,
    )
    assert code_of(lambda: publishers.parse_public_key(pem_of(rsa_public)))[0] == "publisher_key_not_ed25519"
    for value in ("not a key", "", None, 42, keys.managed_pem + " " * 5000):
        assert code_of(lambda value=value: publishers.parse_public_key(value))[0] == "invalid_publisher_key"


# ---------------------------------------------------------------------------- the registry


def test_register_writes_a_private_file_with_history_and_joins_the_trust_store(service, keys):
    listing = register(service, keys)
    path = service.store.root / "publishers.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    rows = {row["id"]: row for row in listing["publishers"]}
    assert rows["org.example"]["origin"] == "config" and rows["org.example"]["fingerprint"]
    assert rows[MANAGED] == {
        "id": MANAGED,
        "origin": "managed",
        "fingerprint": keys.managed_fingerprint,
        "added_by": ACTOR,
        "added_at": rows[MANAGED]["added_at"],
        "sources": [],
    }
    assert listing["enabled"] is True and listing["limit"] == publishers.MAX_MANAGED_PUBLISHERS
    (entry,) = listing["history"]
    assert entry["action"] == "add" and entry["actor_id"] == ACTOR and entry["fingerprint"] == keys.managed_fingerprint
    assert "BEGIN" not in json.dumps(listing) and str(keys.official_public) not in json.dumps(listing)
    assert "BEGIN" not in json.dumps(json.loads(path.read_text())["history"])
    trust = publishers.trust_store(service.store.root, service.config)
    assert set(trust) == {"org.example", MANAGED} and "BEGIN PUBLIC KEY" in trust[MANAGED]
    assert MANAGED in sources.listing(service)["publishers"]


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"id": "Acme"}, ("invalid_publisher", 400)),
        ({"id": "a"}, ("invalid_publisher", 400)),
        ({"id": "acme/x"}, ("invalid_publisher", 400)),
        ({"id": "org.example"}, ("publisher_id_reserved", 409)),
        ({"fingerprint": "0" * 64}, ("publisher_fingerprint_mismatch", 409)),
        ({"public_key": "-----BEGIN " + "PRIVATE KEY-----\nx\n"}, ("publisher_key_private", 400)),
        ({"public_key": "garbage"}, ("invalid_publisher_key", 400)),
        ({"extra": 1}, ("invalid_publisher", 400)),
    ],
)
def test_register_refusals(service, keys, changes, expected):
    assert code_of(lambda: register(service, keys, **changes)) == expected
    assert not (service.store.root / "publishers.json").exists()


def test_disabled_by_the_operator_refuses_and_ignores_the_file(service, keys):
    register(service, keys)
    service.config["platform_publishers"] = False
    assert code_of(lambda: register(service, keys, id="other")) == ("platform_publishers_disabled", 409)
    assert code_of(lambda: publishers.remove_publisher(service, MANAGED, actor_id=ACTOR)) == (
        "platform_publishers_disabled",
        409,
    )
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}
    assert publishers.listing(service)["enabled"] is False


def test_duplicate_limit_and_removal(service, keys, monkeypatch):
    register(service, keys)
    assert code_of(lambda: register(service, keys)) == ("publisher_exists", 409)
    monkeypatch.setattr(publishers, "MAX_MANAGED_PUBLISHERS", 1)
    assert code_of(lambda: register(service, keys, id="other")) == ("too_many_publishers", 409)
    assert code_of(lambda: publishers.remove_publisher(service, "org.example", actor_id=ACTOR)) == (
        "publisher_id_reserved",
        409,
    )
    assert code_of(lambda: publishers.remove_publisher(service, "missing", actor_id=ACTOR)) == (
        "publisher_not_found",
        404,
    )
    listing = publishers.remove_publisher(service, MANAGED, actor_id=ACTOR)
    assert [row["id"] for row in listing["publishers"]] == ["org.example"]
    assert [entry["action"] for entry in listing["history"]] == ["remove", "add"]
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}


def test_a_corrupt_file_fails_closed_for_the_registered_publishers_only(service, keys):
    register(service, keys)
    (service.store.root / "publishers.json").write_text("not json")
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}
    assert publishers.listing(service)["error"] == "invalid_managed_publishers"
    document = {
        "version": 1,
        "publishers": [
            {
                "id": MANAGED,
                "public_key_pem": keys.managed_pem,
                "fingerprint": "0" * 64,
                "added_by": None,
                "added_at": "",
            }
        ],
        "history": [],
    }
    (service.store.root / "publishers.json").write_text(json.dumps(document))
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}


def test_an_id_later_put_in_the_agent_file_shadows_the_registered_one(service, keys):
    register(service, keys)
    service.config["approved_publishers"][MANAGED] = str(keys.official_public)
    trust = publishers.trust_store(service.store.root, service.config)
    assert trust[MANAGED] == str(keys.official_public)
    assert [row["origin"] for row in publishers.listing(service)["publishers"]] == ["config", "config"]


# ---------------------------------------------------------------------------- what they may sign


def test_an_app_signed_by_a_registered_publisher_is_accepted_and_its_core_is_not(service, keys, tmp_path):
    app = app_package(tmp_path / "app", keys.managed_private, publisher=MANAGED)
    core = core_package(tmp_path / "core", keys.managed_private, publisher=MANAGED)
    # Not registered yet: not trusted.
    assert code_of(lambda: service.upload(Path(app).read_bytes()))[0] == "package_verification_failed"
    register(service, keys)
    result = service.upload(Path(app).read_bytes())
    assert result["kind"] == "app" and result["manifest"]["publisher"] == MANAGED
    from deployment_agent.releases import verified

    assert verified(service.store, service.config, result["digest"]).manifest["publisher"] == MANAGED
    assert code_of(lambda: service.upload(Path(core).read_bytes())) == ("publisher_not_allowed_for_kind", 409)
    publishers.remove_publisher(service, MANAGED, actor_id=ACTOR)
    assert code_of(lambda: verified(service.store, service.config, result["digest"]))[0] == (
        "package_verification_failed"
    )


def test_a_release_package_signed_by_a_registered_publisher_is_refused(service, keys, tmp_path):
    core = core_package(tmp_path / "core", keys.managed_private, publisher=MANAGED)
    wheels = [make_wheel(tmp_path / "w", "asgiref", "3.12.1")]
    target = {"id": "cp314-linux-x86_64", "environment": LINUX, "lock": lock_for(tmp_path / "l.txt", wheels)}
    release = build_release(
        core, tmp_path / "release.skapp", keys.managed_private, targets=[{**target, "wheels": wheels}]
    )
    register(service, keys)
    assert code_of(lambda: service.upload(Path(release).read_bytes())) == ("publisher_not_allowed_for_kind", 409)
    assert not any((service.store.root / "uploads").glob("*.skapp"))


def test_a_registered_publisher_offers_only_apps_from_its_index(service, keys, tmp_path):
    register(service, keys)
    trust = {MANAGED: keys.managed_pem}
    app = validate_package(app_package(tmp_path / "app", keys.managed_private, publisher=MANAGED), trust)
    core = validate_package(core_package(tmp_path / "core", keys.managed_private, publisher=MANAGED), trust)
    directory = tmp_path / "index"
    directory.mkdir()
    for package in (app, core):
        (directory / package.path.name).write_bytes(package.path.read_bytes())
    entries = [catalog_entry(package, artifact=package.path.name) for package in (app, core)]
    index = build_catalog(
        entries,
        directory / "skeleton-index.json",
        keys.managed_private,
        publisher=MANAGED,
        generation=1,
        expires_at=(datetime.now(UTC) + timedelta(days=30)).isoformat(),
    )
    source = {"id": "acme", "path": str(index), "publisher": MANAGED}
    service.config["catalogue_sources"] = [source]
    assert refresh_sources(service)["sources"] == [{"id": "acme", "state": "available", "error_code": None}]
    assert [entry["kind"] for entry in cached_entries(service, source)] == ["app"]
    core_id = core.manifest["component_id"]
    assert code_of(lambda: service.fetch_release(core_id, core.manifest["version"], "acme")) == (
        "publisher_not_allowed_for_kind",
        409,
    )
    fetched = service.fetch_release(app.manifest["app_id"], app.manifest["version"], "acme")
    assert fetched["kind"] == "app"


def test_withdrawing_a_publisher_leaves_only_its_source_unavailable(service, keys, monkeypatch):
    register(service, keys)
    sources.set_source(service, {"id": "fork", "github": "acme/apps", "publisher": MANAGED}, actor_id=ACTOR)
    sources.set_source(service, {"id": "kept", "github": "org/apps", "publisher": "org.example"}, actor_id=ACTOR)
    listing = publishers.listing(service)
    assert {row["id"]: row["sources"] for row in listing["publishers"]} == {"org.example": ["kept"], MANAGED: ["fork"]}
    publishers.remove_publisher(service, MANAGED, actor_id=ACTOR)
    rows = {row["id"]: row for row in sources.listing(service)["sources"]}
    assert rows["fork"]["problem"] == "publisher_not_approved" and rows["kept"]["problem"] is None
    service.config["catalogue_sources"] = []
    from deployment_agent import catalogue

    reads = []

    def read(service, source):
        reads.append(source["id"])
        raise AgentError("catalogue_unavailable", 409)  # No network in the unit tests.

    monkeypatch.setattr(catalogue, "_source_content", read)
    result = refresh_sources(service)
    states = {row["id"]: row for row in result["sources"]}
    assert states["fork"] == {"id": "fork", "state": "unavailable", "error_code": "publisher_not_approved"}
    assert "fork" not in reads and "kept" in reads
    assert code_of(lambda: service.fetch_release("x.app", "1.0.0", "fork")) == ("publisher_not_approved", 409)


# ---------------------------------------------------------------------------- the cluster


class Coordinator:
    def __init__(self, role, rows=(), *, primary=False):
        self.settings = SimpleNamespace(role=role, candidate=role == "candidate")
        self.rows, self.is_primary, self.mirrored = list(rows), primary, []

    def publishers(self):
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    def set_publishers(self, rows):
        self.mirrored.append(rows)


def test_the_primary_mirrors_public_keys_only(service, keys):
    service.coordinator = Coordinator("candidate", primary=True)
    register(service, keys)
    (rows,) = service.coordinator.mirrored
    assert rows == [{"id": MANAGED, "public_key_pem": keys.managed_pem, "fingerprint": keys.managed_fingerprint}]
    service.coordinator.mirrored.clear()
    publishers.publish_mirror(service)
    assert service.coordinator.mirrored == [rows]
    service.config["platform_publishers"] = False
    publishers.publish_mirror(service)
    assert service.coordinator.mirrored[-1] == []


def test_a_follower_copies_the_mirror_and_still_applies_its_own_switch(service, keys):
    good = {"id": MANAGED, "public_key_pem": keys.managed_pem, "fingerprint": keys.managed_fingerprint}
    shadowed = {**good, "id": "org.example"}
    tampered = {**good, "id": "other", "fingerprint": "0" * 64}
    service.coordinator = Coordinator("follower", [good, shadowed, tampered])
    publishers.sync_mirror(service)
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example", MANAGED}
    service.coordinator.rows = RuntimeError("bus down")
    publishers.sync_mirror(service)  # Keeps the previous copy.
    assert MANAGED in publishers.trust_store(service.store.root, service.config)
    service.coordinator.rows = []
    publishers.sync_mirror(service)
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}
    service.coordinator.rows = [good]
    publishers.sync_mirror(service)
    service.config["platform_publishers"] = False
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}


def test_a_candidate_never_writes_the_shared_file_from_the_bus(service, keys):
    good = {"id": MANAGED, "public_key_pem": keys.managed_pem, "fingerprint": keys.managed_fingerprint}
    service.coordinator = Coordinator("candidate", [good])
    publishers.sync_mirror(service)
    assert not (service.store.root / "publishers.json").exists()


# ---------------------------------------------------------------------------- the last valid copy (#1235)


def test_restore_brings_back_the_publishers_the_agent_wrote(service, keys):
    register(service, keys)
    path = service.store.root / "publishers.json"
    path.write_text("not json")
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example"}
    listing = publishers.restore_publishers(service, actor_id=ACTOR)
    assert listing["error"] is None
    assert [row["id"] for row in listing["publishers"]] == ["org.example", MANAGED]
    assert set(publishers.trust_store(service.store.root, service.config)) == {"org.example", MANAGED}
    assert [entry["action"] for entry in listing["history"]][:2] == ["restore", "add"]
    assert [entry["reason"] for entry in service.store.quarantined()] == ["invalid_managed_publishers"]


def test_restore_of_publishers_is_refused_while_valid_or_turned_off(service, keys):
    register(service, keys)
    assert code_of(lambda: publishers.restore_publishers(service, actor_id=ACTOR)) == (
        "managed_publishers_valid",
        409,
    )
    service.config["platform_publishers"] = False
    assert code_of(lambda: publishers.restore_publishers(service, actor_id=ACTOR)) == (
        "platform_publishers_disabled",
        409,
    )
