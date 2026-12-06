"""A divergent catalogue digest the administrator accepts (#1139).

The package is verified in full before the refusal; only a verified package with the expected
identity is overridable, and only for the exact digest of the bytes downloaded again.
"""

import hashlib
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import catalogue as catalogue_module  # noqa: E402
from deployment_agent import digest_overrides, planning, releases, selfupdate  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton_protocol import archive as archive_module  # noqa: E402
from skeleton_protocol import release as release_module  # noqa: E402
from skeleton_protocol.errors import PackageError  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402

pytestmark = pytest.mark.posix
ACTOR = "6f1c2b3a-4d5e-4f60-8a7b-9c0d1e2f3a4b"
PLAN = "2a1b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d"
CONTENT = b"rebuilt package bytes"
FOUND = hashlib.sha256(CONTENT).hexdigest()
EXPECTED = "0" * 64
MANIFEST = {"kind": "app", "app_id": "org.example.notes", "version": "1.0.0", "publisher": "org.example"}


@pytest.fixture
def service(tmp_path, monkeypatch):
    service = bare_service(tmp_path)

    def validate_catalog(envelope, publishers, *, minimum_generation, channels):
        return envelope["body"]

    monkeypatch.setattr(catalogue_module, "validate_catalog", validate_catalog)
    folder = tmp_path / "catalogue"
    folder.mkdir()
    index = {
        "signed": True,
        "body": {
            "generation": 1,
            "entries": [
                {
                    "component_id": "org.example.notes",
                    "version": "1.0.0",
                    "compatibility": {"skeleton": ">=0.1", "python": ">=3", "django": ">=5"},
                    "notes": "",
                    "channel": "stable",
                    "digest": EXPECTED,
                    "publisher": "org.example",
                    "signature": "index-signature",
                    "artifact": "notes-1.0.0.skapp",
                    "kind": "app",
                }
            ],
        },
    }
    (folder / "index.json").write_text(json.dumps(index))
    (folder / "notes-1.0.0.skapp").write_bytes(CONTENT)
    service.config["catalogue_sources"] = [{"id": "local", "path": str(folder / "index.json")}]
    service.verify = SimpleNamespace(manifest=dict(MANIFEST), error=None)

    def validate_package(path, trust, **options):
        if service.verify.error:
            raise PackageError(service.verify.error)
        return SimpleNamespace(manifest=service.verify.manifest, digest=FOUND)

    # The agent reads packages with the protocol library (#1152).
    monkeypatch.setattr(release_module, "package_kind", lambda path: "app")
    monkeypatch.setattr(archive_module, "validate_package", validate_package)
    service.uploads = []

    def upload(content, origin=None):
        service.uploads.append(content)
        return {"digest": hashlib.sha256(content).hexdigest(), "kind": "app", "manifest": service.verify.manifest}

    service.upload = upload
    return service


def test_a_verified_package_with_another_digest_is_overridable(service):
    with pytest.raises(AgentError) as refused:
        service.fetch_release("org.example.notes", "1.0.0", "local")
    error = refused.value
    assert (error.code, error.status) == ("catalogue_artifact_hash_conflict", 409)
    assert error.details == [
        {
            "code": "catalogue_artifact_hash_conflict",
            "component": "org.example.notes",
            "version": "1.0.0",
            "publisher": "org.example",
            "expected_digest": EXPECTED,
            "found_digest": FOUND,
            "size": len(CONTENT),
            "source_id": "local",
            "overridable": True,
        }
    ]
    assert service.uploads == []  # Nothing kept before the administrator decides.
    assert digest_overrides.lookup(service.store, FOUND) is None


def test_the_accepted_digest_installs_and_is_recorded(service):
    result = service.fetch_release("org.example.notes", "1.0.0", "local", accept_digest=FOUND, actor_id=ACTOR)
    assert service.uploads == [CONTENT]
    override = digest_overrides.lookup(service.store, FOUND)
    assert override["expected"] == EXPECTED and override["accepted"] == FOUND
    assert override["actor_sysid"] == ACTOR and override["at"]
    assert result["digest_override"] == override


def test_another_accepted_digest_is_refused_without_installing(service):
    with pytest.raises(AgentError) as refused:
        service.fetch_release("org.example.notes", "1.0.0", "local", accept_digest="f" * 64, actor_id=ACTOR)
    assert refused.value.code == "catalogue_artifact_hash_conflict"
    assert refused.value.details[0]["found_digest"] == FOUND
    assert service.uploads == []
    assert digest_overrides.lookup(service.store, FOUND) is None


@pytest.mark.parametrize(
    "change, code",
    [
        ({"error": "bad signature"}, "package_verification_failed"),
        ({"error": "unknown publisher"}, "package_verification_failed"),
        ({"manifest": {**MANIFEST, "version": "1.0.1"}}, "catalogue_artifact_identity_conflict"),
        ({"manifest": {**MANIFEST, "app_id": "org.other"}}, "catalogue_artifact_identity_conflict"),
        ({"manifest": {**MANIFEST, "publisher": "org.other"}}, "catalogue_artifact_identity_conflict"),
    ],
    ids=["signature", "publisher", "version", "component", "identity-publisher"],
)
def test_no_acceptance_overrides_signature_publisher_or_identity(service, change, code):
    for key, value in change.items():
        setattr(service.verify, key, value)
    with pytest.raises(AgentError) as refused:
        service.fetch_release("org.example.notes", "1.0.0", "local", accept_digest=FOUND, actor_id=ACTOR)
    assert refused.value.code == code
    assert not (refused.value.details or [{}])[0].get("overridable")
    assert service.uploads == []


def test_a_malformed_accepted_digest_is_refused(service):
    with pytest.raises(AgentError, match="invalid_catalogue_selection"):
        service.fetch_release("org.example.notes", "1.0.0", "local", accept_digest="ABC")


def test_the_agent_never_updates_itself_from_an_accepted_digest(service):
    digest_overrides.record(
        service,
        digests=[FOUND],
        expected=EXPECTED,
        accepted=FOUND,
        component_id="django-skeleton",
        version="1.0.0",
        source_id="local",
        publisher="org.example",
        actor_id=ACTOR,
    )
    with pytest.raises(AgentError, match="agent_update_digest_not_indexed"):
        selfupdate.update(service, FOUND, actor_id=ACTOR)


def test_inventory_entry_carries_the_accepted_digest(service, monkeypatch):
    digest_overrides.record(
        service,
        digests=[FOUND],
        expected=EXPECTED,
        accepted=FOUND,
        component_id="org.example.notes",
        version="1.0.0",
        source_id="local",
        publisher="org.example",
        actor_id=ACTOR,
    )
    manifests = {FOUND: dict(MANIFEST), "a" * 64: {**MANIFEST, "app_id": "org.example.other"}}
    monkeypatch.setattr(releases, "verified", lambda store, config, value: SimpleNamespace(manifest=manifests[value]))
    monkeypatch.setattr(releases, "_app_from_package", lambda manifest, previous, artifact: {"digest": artifact})
    entries = {}
    releases._apply_artifacts(service.config, service.store, [FOUND, "a" * 64], entries, {})
    assert entries["org.example.notes"]["digest_override"]["accepted"] == FOUND
    assert "digest_override" not in entries["org.example.other"]


def test_plan_set_passes_the_accepted_digest_to_the_matching_fetch(service):
    accepted, actor = catalogue_module.accepted_digests(
        {
            "kind": "app_install",
            "accept_digests": [{"component_id": "org.example.notes", "version": "1.0.0", "digest": FOUND}],
            "actor_id": ACTOR,
        }
    )
    assert actor == ACTOR
    service.store.put(
        "plans",
        PLAN,
        {
            "state": "preparing",
            "request": {
                "action": "install",
                "artifacts": [],
                "fetch": [
                    {"component_id": "org.example.base", "version": "2.0.0", "source_id": "local"},
                    {"component_id": "org.example.notes", "version": "1.0.0", "source_id": "local"},
                ],
                "accept_digests": accepted,
                "actor_id": actor,
            },
        },
    )
    calls = []

    def fetch_release(component_id, version, source_id, **options):
        calls.append((component_id, options))
        return {"kind": "app", "digest": hashlib.sha256(component_id.encode()).hexdigest()}

    service.fetch_release = fetch_release
    assert planning.fetch_set(service, PLAN) is True
    assert calls == [
        ("org.example.base", {}),
        ("org.example.notes", {"accept_digest": FOUND, "actor_id": ACTOR}),
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "apps_update_all", "accept_digests": [], "actor_id": ACTOR},
        {"kind": "apps_update_all", "accept_digests": [{"component_id": "a", "version": "1", "digest": FOUND}]},
        {
            "kind": "apps_update_all",
            "accept_digests": [{"component_id": "a", "version": "1", "digest": "x"}],
            "actor_id": ACTOR,
        },
        {"kind": "apps_update_all", "accept_digests": [{"component_id": "a", "digest": FOUND}], "actor_id": ACTOR},
        {"kind": "apps_update_all", "accept_digests": "x", "actor_id": ACTOR},
    ],
    ids=["empty", "no-actor", "bad-digest", "missing-version", "not-a-list"],
)
def test_plan_set_refuses_malformed_acceptances(body):
    with pytest.raises(AgentError, match="invalid_set_request"):
        catalogue_module.accepted_digests(body)
    assert catalogue_module.set_request(body)["kind"] == "apps_update_all"
