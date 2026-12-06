"""The agent's own updates from the publishers' agent index (#1153). No network: path sources."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import agent_index, catalogue, selfupdate  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import build_catalog  # noqa: E402
from skeleton_protocol.agent_package import (  # noqa: E402
    agent_index_entry,
    build_agent_index,
    build_agent_package,
    validate_agent_package,
)
from tests.unit.agent_helpers import bare_service  # noqa: E402
from tests.unit.release_helpers import LINUX, PUBLISHER, lock_for, make_wheel, private_key, public_pem  # noqa: E402

pytestmark = pytest.mark.posix


def expires(days=30):
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Publisher:
    """A path source: a (empty) core index and, beside it, the agent packages and their index."""

    def __init__(self, tmp_path):
        self.private, self.public = private_key(tmp_path / "publisher.pem")
        self.directory = tmp_path / "source"
        self.directory.mkdir()
        self.index = build_catalog(
            [], self.directory / "skeleton-index.json", self.private, publisher=PUBLISHER, generation=1,
            expires_at=expires(),
        )  # fmt: skip
        self.tmp = tmp_path

    def package(self, version, protocol=None, *, security=False):
        folder = self.tmp / f"build-{version}"
        wheel = make_wheel(folder / "agent", "skeleton-deployment-agent", version)
        wheels = [make_wheel(folder / "w", "packaging", "26.4")]
        target = {"id": "x86", "environment": LINUX, "lock": lock_for(folder / "lock.txt", wheels), "wheels": wheels}
        path = build_agent_package(
            wheel,
            self.directory / f"skeleton-deployment-agent-{version}.agent.skapp",
            self.private,
            publisher=PUBLISHER,
            protocol=protocol or f"{version.split('.')[0]}.0",
            targets=[target],
            security=security,
        )
        return validate_agent_package(path, {PUBLISHER: self.public})

    def publish(self, packages, *, generation=1):
        output = self.directory / "skeleton-agent-index.json"
        output.unlink(missing_ok=True)
        entries = [agent_index_entry(package, artifact=package.path.name) for package in packages]
        build_agent_index(
            entries, output, self.private, publisher=PUBLISHER, generation=generation, expires_at=expires()
        )
        return output


@pytest.fixture
def publisher(tmp_path):
    return Publisher(tmp_path)


@pytest.fixture
def service(tmp_path, publisher, monkeypatch):
    service = bare_service(tmp_path)
    service.config["approved_publishers"] = {PUBLISHER: str(public_pem(publisher.public, tmp_path / "pub.pem"))}
    service.config["catalogue_sources"] = [{"id": "official", "path": str(publisher.index), "publisher": PUBLISHER}]
    monkeypatch.setattr(selfupdate, "agent_version", lambda: "1.0.0")
    return service


def source(service):
    return service.catalogue_sources()[0]


def test_the_newer_agents_of_the_index_are_offered_newest_first(service, publisher):
    publisher.publish(
        [publisher.package("0.9.0"), publisher.package("1.0.0"), publisher.package("1.0.1", security=True),
         publisher.package("2.0.0")]
    )  # fmt: skip
    assert catalogue.refresh_sources(service)["sources"][0]["state"] == "available"
    offers = catalogue.update_status(service)["agents"]
    assert [(row["version"], row["patch"], row["security"], row["protocol"]) for row in offers] == [
        ("2.0.0", False, False, "2.0"),
        ("1.0.1", True, True, "1.0"),
    ]
    assert {row["source_id"] for row in offers} == {"official"} and offers[0]["publisher"] == PUBLISHER


def test_a_source_without_an_agent_index_keeps_working_and_offers_no_agent(service):
    assert catalogue.refresh_sources(service)["sources"][0]["state"] == "available"
    assert catalogue.update_status(service)["agents"] == []


def test_without_a_known_agent_version_nothing_is_offered(service, publisher, monkeypatch):
    publisher.publish([publisher.package("1.0.1")])
    catalogue.refresh_sources(service)
    monkeypatch.setattr(selfupdate, "agent_version", lambda: None)
    assert agent_index.offers(service) == []


def test_an_older_generation_or_a_changed_index_is_refused_and_the_kept_copy_stays(service, publisher):
    publisher.publish([publisher.package("1.0.1")], generation=2)
    assert agent_index.refresh(service, source(service), "now") is None
    publisher.publish([publisher.package("1.0.2")], generation=1)
    assert agent_index.refresh(service, source(service), "now") == "catalogue_verification_failed"
    publisher.publish([publisher.package("1.0.3")], generation=2)
    assert agent_index.refresh(service, source(service), "now") == "catalogue_generation_content_changed"
    assert [row["version"] for row in agent_index.offers(service)] == ["1.0.1"]


def test_a_source_whose_publisher_may_not_sign_the_agent_offers_no_agent(service, publisher):
    publisher.publish([publisher.package("1.0.1")])
    service.config["catalogue_sources"] = [{**source(service), "publisher": "registered-on-the-page"}]
    assert agent_index.refresh(service, source(service), "now") is None
    assert agent_index.cached(service, source(service)) is None and agent_index.offers(service) == []


def test_fetching_an_agent_keeps_the_verified_package(service, publisher):
    package = publisher.package("1.0.1")
    publisher.publish([package])
    catalogue.refresh_sources(service)
    fetched = catalogue.fetch_release(service, "skeleton-deployment-agent", "1.0.1", "official")
    assert (fetched["kind"], fetched["digest"], fetched["manifest"]["version"]) == ("agent", package.digest, "1.0.1")
    assert service.store.path("uploads", package.digest).is_file()


def test_fetching_an_agent_refuses_other_bytes_or_a_digest_override(service, publisher, subtests):
    package = publisher.package("1.0.1")
    publisher.publish([package])
    catalogue.refresh_sources(service)
    with subtests.test("accepting another digest"), pytest.raises(AgentError) as raised:
        catalogue.fetch_release(service, "skeleton-deployment-agent", "1.0.1", "official", accept_digest="0" * 64)
    assert raised.value.code == "invalid_catalogue_selection"
    with subtests.test("unknown version"), pytest.raises(AgentError) as raised:
        catalogue.fetch_release(service, "skeleton-deployment-agent", "9.0.0", "official")
    assert raised.value.code == "catalogue_release_not_unique"
    with subtests.test("changed bytes"), pytest.raises(AgentError) as raised:
        other = publisher.package("1.0.9")
        Path(package.path).write_bytes(Path(other.path).read_bytes())
        catalogue.fetch_release(service, "skeleton-deployment-agent", "1.0.1", "official")
    assert raised.value.code == "catalogue_artifact_digest_mismatch"


def test_the_kept_agent_index_is_verified_again_on_every_read(service, publisher):
    publisher.publish([publisher.package("1.0.1")])
    catalogue.refresh_sources(service)
    cache = agent_index.cache_path(service, source(service))
    saved = json.loads(cache.read_text())
    saved["envelope"]["index"]["entries"][0]["security"] = True
    cache.write_text(json.dumps(saved))
    assert agent_index.cached(service, source(service)) is None and agent_index.offers(service) == []


def test_a_transition_agent_is_offered_the_first_own_version_as_a_patch(service, publisher, monkeypatch):
    """A 0.x agent that runs protocol 1 (#1154) is offered agent 1.x as an optional update."""
    publisher.publish([publisher.package("1.0.0"), publisher.package("2.0.0")])
    catalogue.refresh_sources(service)
    monkeypatch.setattr(selfupdate, "agent_version", lambda: "0.21.0")
    assert [(row["version"], row["patch"]) for row in agent_index.offers(service)] == [
        ("2.0.0", False),
        ("1.0.0", True),
    ]
