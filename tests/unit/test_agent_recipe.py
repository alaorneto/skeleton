"""The deployment steps the agent runs (#1143): the release's document, or the legacy recipe."""

import json
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import recipe  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import RELEASE_COMMANDS  # noqa: E402

pytestmark = pytest.mark.posix
TEXT = files("skeleton.system.packaging").joinpath("deployment.json").read_text(encoding="utf-8")


def graph(**values):
    return {"deployment": TEXT, "commands": RELEASE_COMMANDS, **values}


def test_the_document_and_the_legacy_recipe_run_the_same_steps_today():
    from skeleton.versioning import core_version

    document = recipe.resolve(graph(), "0.20.0")
    legacy = recipe.resolve(graph(deployment=None), core_version()["version"])
    assert document["source"] == "document" and legacy["source"] == "legacy"
    assert {key: document[key] for key in ("protocol", "migration_mode", "phases")} == {
        key: legacy[key] for key in ("protocol", "migration_mode", "phases")
    }


def test_the_legacy_recipe_follows_the_old_versions():
    old = recipe.legacy_document("0.1.5")
    commands = [step["command"] for phase in old["phases"].values() for step in phase]
    assert "check_application_configuration" not in commands and "upgrade_app_activation" in commands
    assert old["migration_mode"] == "one_by_one"
    assert recipe.legacy_document("0.13.0")["migration_mode"] == "atomic"
    with pytest.raises(AgentError):
        recipe.legacy_document("not a version")


def test_a_release_is_refused_before_any_maintenance(subtests):
    document = json.loads(TEXT)
    cases = {
        "invalid document": (graph(deployment="{}"), "deployment_document_invalid"),
        "missing commands": (graph(commands=None), "deployment_document_invalid"),
        "protocol out of range": (
            graph(deployment=json.dumps({**document, "protocol": "1.1"})),
            "deployment_protocol_unsupported",
        ),
        "next major": (
            graph(deployment=json.dumps({**document, "protocol": "2.0"})),
            "deployment_protocol_unsupported",
        ),
        "command the release lacks": (
            graph(commands=[name for name in RELEASE_COMMANDS if name != "check_skeleton_schema"]),
            "deployment_command_missing",
        ),
        "atomic without migrate_atomic": (
            graph(commands=[name for name in RELEASE_COMMANDS if name != "migrate_atomic"]),
            "deployment_command_missing",
        ),
    }
    for name, (probe, code) in cases.items():
        with subtests.test(name), pytest.raises(AgentError) as refused:
            recipe.resolve(probe, "0.20.0")
        assert refused.value.code == code
    with pytest.raises(AgentError) as unsupported:
        recipe.resolve(graph(deployment=json.dumps({**document, "protocol": "1.4"})), "0.20.0")
    assert unsupported.value.details == {"required_protocol": "1.4", "supported": recipe.AGENT_PROTOCOL}


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.stages, self.fail, self.fenced = [], [], fail, 0

    def manage(self, release, arguments, profile, *, code):
        self.calls.append((list(arguments), profile, code))
        if arguments[0] == self.fail:
            raise AgentError(code, 409)


def _service(backend):
    service = SimpleNamespace(backend=backend)
    service.assert_primary = lambda: setattr(backend, "fenced", backend.fenced + 1)
    service.stage = lambda operation, stage: backend.stages.append(stage)
    return service


def test_the_steps_run_in_the_order_of_the_phases_with_their_roles_and_stages():
    backend = Recorder()
    document = recipe.resolve(graph(), "0.20.0")
    recipe.run(_service(backend), Path("/r"), document, plan={"migration_mode": "atomic"}, operation={})
    assert [call[0][0] for call in backend.calls] == [
        "migrate_atomic",
        "sync_table_catalog",
        "upgrade_app_activation",
        "check_skeleton_schema",
        "check_application_configuration",
        "validate_provider_bindings",
        "check",
    ]
    assert backend.calls[0] == (
        ["migrate_atomic", "--noinput", "--lock-timeout", "60"],
        "migration",
        "migration_failed",
    )
    assert [call[1] for call in backend.calls] == ["migration"] * 2 + ["runtime"] * 5
    assert backend.stages == ["migrated", "runtime_checked"] and backend.fenced == 2
    one_by_one = Recorder()
    recipe.run(_service(one_by_one), Path("/r"), document, plan={"migration_mode": "one_by_one"}, operation={})
    assert one_by_one.calls[0][0] == ["migrate", "--noinput"]


def test_a_failing_step_stops_with_its_code_and_a_rolling_patch_skips_migrate():
    document = recipe.resolve(graph(), "0.20.0")
    failing = Recorder(fail="upgrade_app_activation")
    with pytest.raises(AgentError) as failed:
        recipe.run(_service(failing), Path("/r"), document, plan={}, operation={})
    assert failed.value.code == "app_activation_upgrade_failed"
    assert failing.stages == ["migrated"] and failing.calls[-1][0] == ["upgrade_app_activation"]
    rolling = Recorder()
    recipe.run(_service(rolling), Path("/r"), document, plan={}, with_migrations=False)
    assert "migrate" not in [call[0][0] for call in rolling.calls] and rolling.stages == []


def test_a_plan_made_before_the_document_runs_the_legacy_recipe():
    plan = {"deployment": recipe.resolve(graph(), "0.20.0")}
    assert recipe.of_plan(plan, "0.20.0") == plan["deployment"]
    assert recipe.of_plan({}, "0.19.1")["source"] == "legacy"
