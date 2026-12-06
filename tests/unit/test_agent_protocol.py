"""One agent per major (#1145): the agent is asked to update only for a protocol it does not run."""

import json
from importlib.resources import files
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import planning, recipe, rollout  # noqa: E402
from deployment_agent.coordination import Coordinator  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import build_artifact  # noqa: E402
from skeleton_protocol.archive import validate_package  # noqa: E402
from skeleton_protocol.contract import ENVELOPE  # noqa: E402
from tests.unit.release_helpers import PUBLISHER, core_manifest, make_wheel, private_key  # noqa: E402

DOCUMENT = json.loads(files("skeleton.system.packaging").joinpath("deployment.json").read_text(encoding="utf-8"))


def core(tmp_path, version, *, protocol="1.0", document=True, raw=None):
    """A signed core package whose wheel carries a deployment document of ``protocol`` (or none)."""
    contents = {"skeleton/__init__.py": ""}
    if raw is not None:
        contents["skeleton/system/packaging/deployment.json"] = raw
    elif document:
        contents["skeleton/system/packaging/deployment.json"] = json.dumps({**DOCUMENT, "protocol": protocol})
    directory = tmp_path / f"core-{version}-{protocol}-{document}-{raw is not None}"
    wheel = make_wheel(directory, "django-skeleton", version, files=contents)
    private, public = private_key(tmp_path / "publisher.pem")
    path = build_artifact(
        core_manifest(wheel, version, from_versions=f">=0.1.0,<={version}"),
        {"wheels/" + wheel.name: wheel},
        directory / "core.skapp",
        private,
    )
    return validate_package(path, {PUBLISHER: public}, contract=ENVELOPE)


@pytest.fixture
def old_agent(monkeypatch):
    """An agent of an earlier minor line than the cores below."""
    monkeypatch.setattr(planning.selfupdate, "agent_version", lambda: "0.21.0")


def test_a_new_minor_with_a_protocol_this_agent_runs_needs_no_agent_update(tmp_path, old_agent):
    planning.check_agent_support([core(tmp_path, "0.22.0")])


def test_a_protocol_this_agent_does_not_run_asks_for_the_agent(tmp_path, old_agent, subtests):
    for protocol in ("1.9", "2.0"):
        with subtests.test(protocol), pytest.raises(AgentError) as raised:
            planning.check_agent_support([core(tmp_path, "0.22.0", protocol=protocol)])
        assert (raised.value.code, raised.value.status) == ("agent_update_required", 409)
        assert raised.value.details == [
            {
                "code": "agent_protocol_unsupported",
                "component": "skeleton-deployment-agent",
                "required_protocol": protocol,
                "supported": recipe.AGENT_PROTOCOL,
            }
        ]


def test_a_release_before_the_document_keeps_the_line_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(planning.selfupdate, "agent_version", lambda: "0.18.2")
    with pytest.raises(AgentError) as raised:
        planning.check_agent_support([core(tmp_path, "0.19.1", document=False)])
    assert raised.value.code == "agent_update_required" and raised.value.details[0]["required"] == ">=0.19.0"
    planning.check_agent_support([core(tmp_path, "0.18.5", document=False)])  # Same line.


def test_a_document_missing_or_out_of_its_schema_is_refused(tmp_path, old_agent, subtests):
    for name, options in {"out of schema": {"raw": '{"protocol": "1.0"}'}, "missing": {"document": False}}.items():
        with subtests.test(name), pytest.raises(AgentError) as raised:
            planning.check_agent_support([core(tmp_path, "0.22.0", **options)])
        assert raised.value.code == "deployment_document_invalid"


def test_an_uploaded_release_says_whether_this_agent_runs_its_protocol(tmp_path, monkeypatch, subtests):
    from deployment_agent import releases
    from deployment_agent.service import DeploymentService

    service = DeploymentService.__new__(DeploymentService)
    service.store, service.config = None, {}
    cases = {
        "runs it": (core(tmp_path, "0.22.0"), {"required": "1.0", "agent": recipe.AGENT_PROTOCOL, "supported": True}),
        "another major": (
            core(tmp_path, "0.22.0", protocol="2.0"),
            {"required": "2.0", "agent": recipe.AGENT_PROTOCOL, "supported": False},
        ),
        "before the document": (core(tmp_path, "0.19.1", document=False), None),
    }
    for name, (package, expected) in cases.items():
        with subtests.test(name):
            monkeypatch.setattr(releases, "verified", lambda store, config, digest, package=package: package)
            assert service._protocol("c" * 64) == expected


def test_a_catalogue_step_is_checked_by_its_line_only_before_the_document(subtests):
    for version, documented in {"0.19.9": False, "0.20.0": False, "0.21.0": True, "1.4.0": True, "bad": False}.items():
        with subtests.test(version):
            assert planning.documented(version) is documented


def node(name, version, protocol):
    return {"node_id": name, "alive": True, "agent_version": version, "agent_protocol": protocol}


def test_every_node_must_run_the_release_s_protocol_whatever_its_version(subtests):
    documented = {"deployment": {"source": "document", "protocol": "1.0"}}
    legacy = {"deployment": {"source": "legacy", "protocol": "1.0"}}
    with subtests.test("mixed versions, same protocol"):
        rollout.check_node_agents([node("a", "0.21.0", "1.0"), node("b", "0.22.3", "1.2")], documented)
    with subtests.test("a node without the protocol"), pytest.raises(AgentError) as raised:
        rollout.check_node_agents([node("a", "0.21.0", "1.0"), node("b", "0.19.0", "")], documented)
    assert raised.value.code == "agent_protocol_unsupported"
    assert raised.value.details == [
        {"code": "agent_protocol_unsupported", "component": "b", "required_protocol": "1.0", "supported": ""}
    ]
    with subtests.test("another major"), pytest.raises(AgentError):
        rollout.check_node_agents([node("a", "1.0.0", "2.0")], documented)
    with subtests.test("legacy release, versions differ"), pytest.raises(AgentError) as raised:
        rollout.check_node_agents([node("a", "0.21.0", "1.0"), node("b", "0.22.0", "1.0")], legacy)
    assert raised.value.code == "agent_versions_differ"
    with subtests.test("plan made before the document"):
        rollout.check_node_agents([node("a", "0.19.0", ""), node("b", "0.19.0", "")], {})


class Connection:
    def __init__(self, error=None):
        self.error, self.closed, self.statements = error, False, []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if self.error is not None and "agent_protocol" in sql:
            raise self.error
        return self

    def close(self):
        self.closed = True


class MissingColumn(Exception):
    sqlstate = "42703"


def coordinator(connection):
    from deployment_agent.coordination import ClusterSettings

    settings = ClusterSettings(node_id="node-a", role="follower", preferred=False, database_url="postgres://x/y")
    return Coordinator(
        settings, storage_root=Path("/nonexistent"), agent_protocol="1.0", connect=lambda url: connection
    )


def test_a_node_records_its_protocol_once_the_schema_has_the_column(subtests):
    with subtests.test("column present"):
        connection = Connection()
        coordinator(connection)._record_protocol()
        assert "SET agent_protocol" in connection.statements[-1]
    with subtests.test("schema of an older primary"):
        coordinator(Connection(MissingColumn()))._record_protocol()  # Skipped, not raised.
    with subtests.test("any other error"), pytest.raises(RuntimeError):
        coordinator(Connection(RuntimeError("down")))._record_protocol()
