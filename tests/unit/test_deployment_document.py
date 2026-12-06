"""The deployment document of a core release (#1143): closed schema and the steps of today."""

import copy
import json
from importlib.resources import files

import pytest

from skeleton.system.packaging.deployment import (
    DeploymentDocumentError,
    document_commands,
    load_deployment_document,
    parse_protocol,
    protocol_supported,
    validate_deployment_document,
)

DOCUMENT = json.loads(files("skeleton.system.packaging").joinpath("deployment.json").read_text(encoding="utf-8"))


def test_the_core_ships_a_valid_document_with_the_steps_of_today():
    document = validate_deployment_document(copy.deepcopy(DOCUMENT))
    assert document["protocol"] == "1.0" and document["migration_mode"] == "atomic"
    assert document_commands(document) == [
        "migrate",
        "sync_table_catalog",
        "upgrade_app_activation",
        "check_skeleton_schema",
        "check_application_configuration",
        "validate_provider_bindings",
        "check",
    ]
    owner = [step["command"] for phase in document["phases"].values() for step in phase if step["role"] == "owner"]
    assert owner == ["migrate", "sync_table_catalog"]


def test_the_core_wheel_carries_the_document():
    import tomllib
    from pathlib import Path

    data = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    assert "*.json" in data["tool"]["setuptools"]["package-data"]["*"]


def _with(change):
    value = copy.deepcopy(DOCUMENT)
    change(value)
    return value


def _step(value, phase, index=0):
    return value["phases"][phase][index]


REFUSED = {
    "unknown field": lambda v: v.update(extra=1),
    "missing field": lambda v: v.pop("migration_mode"),
    "unknown phase": lambda v: v["phases"].update(cleanup=[]),
    "missing phase": lambda v: v["phases"].pop("pre_migrate"),
    "unknown step field": lambda v: _step(v, "post_migrate").update(script="x"),
    "command with a path": lambda v: _step(v, "post_migrate").update(command="../evil"),
    "argument with a placeholder": lambda v: _step(v, "post_migrate").update(args=["{release}"]),
    "argument with a shell": lambda v: _step(v, "post_migrate").update(args=["; rm -rf /"]),
    "argument with a path": lambda v: _step(v, "post_migrate").update(args=["/etc/passwd"]),
    "settings option": lambda v: _step(v, "post_migrate").update(args=["--settings=evil"]),
    "pythonpath option": lambda v: _step(v, "post_migrate").update(args=["--pythonpath", "x"]),
    "owner outside migrate": lambda v: _step(v, "post_migrate").update(role="owner"),
    "unknown role": lambda v: _step(v, "post_migrate").update(role="root"),
    "unknown stage": lambda v: _step(v, "post_migrate").update(stage="cutover_started"),
    "stage in another phase": lambda v: _step(v, "post_migrate").update(stage="migrated"),
    "migrate as runtime": lambda v: _step(v, "migrate").update(role="runtime"),
    "migrate twice": lambda v: v["phases"]["migrate"].append(copy.deepcopy(_step(v, "migrate"))),
    "migrate outside its phase": lambda v: v["phases"]["post_migrate"].append(copy.deepcopy(_step(v, "migrate"))),
    "no migrate": lambda v: v["phases"].update(migrate=[_step(v, "migrate", 1)]),
    "runtime_checked not last": lambda v: v["phases"]["runtime_checks"].reverse(),
    "protocol not MAJOR.MINOR": lambda v: v.update(protocol="1"),
    "protocol with a patch": lambda v: v.update(protocol="1.0.0"),
    "unknown migration mode": lambda v: v.update(migration_mode="parallel"),
    "invalid failure code": lambda v: _step(v, "post_migrate").update(failure_code="Bad Code"),
    "too many steps": lambda v: v["phases"].update(
        post_migrate=[copy.deepcopy(_step(v, "post_migrate")) for _ in range(40)]
    ),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_document_out_of_the_schema_is_refused(name):
    with pytest.raises(DeploymentDocumentError):
        validate_deployment_document(_with(REFUSED[name]))


def test_load_refuses_what_is_not_a_small_json_document():
    for data in (b"{", b"[]", b"x" * (64 * 1024 + 1)):
        with pytest.raises(DeploymentDocumentError):
            load_deployment_document(data)
    assert load_deployment_document(json.dumps(DOCUMENT).encode())["protocol"] == "1.0"


def test_protocols():
    assert parse_protocol("1.0") == (1, 0) and parse_protocol("12.3") == (12, 3)
    for value in ("1", "01.0", "1.0.0", "v1.0", 1.0, None, "1.-1"):
        with pytest.raises(DeploymentDocumentError):
            parse_protocol(value)
    assert protocol_supported("1.0", "1.2") and protocol_supported("1.2", "1.2")
    assert not protocol_supported("1.3", "1.2") and not protocol_supported("2.0", "1.9")
    assert not protocol_supported("0.9", "1.0")
