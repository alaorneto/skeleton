"""The deployment document of a core release (#1143): protocol and steps, a closed vocabulary.

The document travels inside the core wheel (``skeleton/system/packaging/deployment.json``), so
the signature of the core package covers it and the release package keeps the shape every agent
already reads. It says which deployment protocol (``MAJOR.MINOR``) the release needs and which
management commands of the release run in each phase; the agent owns everything else (order of
the phases, backup, journal, cutover, health and rollback).

Every step is ``{"command", "args", "stage", "failure_code", "role"}``: a management command of
the release with literal arguments (never a shell, a path or a placeholder), the stage the
journal records once it succeeds, the code of its failure and the database role it runs with.
The owner role is accepted only in ``migrate``.
"""

import json
import re
from typing import NoReturn

from .errors import PackageError

DOCUMENT_PATH = "skeleton/system/packaging/deployment.json"
PROTOCOL_RE = re.compile(r"(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\Z")
PHASES = ("pre_migrate", "migrate", "post_migrate", "runtime_checks")
DOCUMENT_FIELDS = ("protocol", "migration_mode", "phases")
STEP_FIELDS = ("command", "args", "stage", "failure_code", "role")
MIGRATION_MODES = ("atomic", "one_by_one")
ROLES = ("owner", "runtime")
# The stages a step may record; the agent records every other stage itself.
STEP_STAGES = {"migrated": "migrate", "runtime_checked": "runtime_checks"}
MIGRATE_COMMAND = "migrate"
COMMAND_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
FAILURE_CODE_RE = re.compile(r"[a-z][a-z0-9_]{2,63}\Z")
ARGUMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.,:=-]{0,127}\Z|--?[a-z][a-z0-9-]{0,63}(=[A-Za-z0-9_.,:-]{1,64})?\Z")
# Options that would load other code or settings into a management command.
FORBIDDEN_OPTIONS = ("--settings", "--pythonpath")
MAX_STEPS = 32
MAX_ARGUMENTS = 16
MAX_DOCUMENT_BYTES = 64 * 1024


class DeploymentDocumentError(PackageError):
    pass


def _refuse(message) -> NoReturn:
    raise DeploymentDocumentError(message)


def parse_protocol(value):
    """``(major, minor)`` of a ``MAJOR.MINOR`` protocol, refusing any other text."""
    if not isinstance(value, str):
        _refuse("Deployment protocol must be MAJOR.MINOR.")
    match = PROTOCOL_RE.fullmatch(value)
    if match is None:
        _refuse("Deployment protocol must be MAJOR.MINOR.")
    return int(match.group(1)), int(match.group(2))


def protocol_supported(required, supported):
    """A ``required`` protocol is supported by an agent of ``supported`` (same major, minor at most)."""
    need, have = parse_protocol(required), parse_protocol(supported)
    return need[0] == have[0] and need[1] <= have[1]


def _step(value, phase):
    if not isinstance(value, dict) or set(value) != set(STEP_FIELDS):
        _refuse("A deployment step has exactly command, args, stage, failure_code and role.")
    command = value["command"]
    if not isinstance(command, str) or not COMMAND_RE.fullmatch(command):
        _refuse("A deployment step runs one management command of the release.")
    arguments = value["args"]
    if not isinstance(arguments, list) or len(arguments) > MAX_ARGUMENTS:
        _refuse("Deployment step arguments must be a short list.")
    for argument in arguments:
        if not isinstance(argument, str) or not ARGUMENT_RE.fullmatch(argument):
            _refuse("Deployment step arguments must be literal.")
        if argument.split("=", 1)[0] in FORBIDDEN_OPTIONS:
            _refuse("Deployment step arguments may not choose settings or import paths.")
    stage = value["stage"]
    if stage is not None and STEP_STAGES.get(stage) != phase:
        _refuse("Unknown deployment stage for this phase.")
    if not isinstance(value["failure_code"], str) or not FAILURE_CODE_RE.fullmatch(value["failure_code"]):
        _refuse("Invalid deployment failure code.")
    if value["role"] not in ROLES:
        _refuse("Unknown deployment role.")
    if value["role"] == "owner" and phase != "migrate":
        _refuse("The owner role runs only in the migrate phase.")
    if command == MIGRATE_COMMAND and (phase != "migrate" or value["role"] != "owner" or stage != "migrated"):
        _refuse("migrate runs in the migrate phase, as the owner, and records the stage migrated.")
    return {key: value[key] for key in STEP_FIELDS} | {"args": list(arguments)}


def validate_deployment_document(value):
    """The document, checked against the closed schema; raises ``DeploymentDocumentError``."""
    if not isinstance(value, dict) or set(value) != set(DOCUMENT_FIELDS):
        _refuse("The deployment document has exactly protocol, migration_mode and phases.")
    parse_protocol(value["protocol"])
    if value["migration_mode"] not in MIGRATION_MODES:
        _refuse("Unknown deployment migration mode.")
    phases = value["phases"]
    if not isinstance(phases, dict) or set(phases) != set(PHASES):
        _refuse("The deployment document has exactly the phases pre_migrate, migrate, post_migrate and runtime_checks.")
    if any(not isinstance(phases[phase], list) for phase in PHASES):
        _refuse("A deployment phase is a list of steps.")
    if sum(len(phases[phase]) for phase in PHASES) > MAX_STEPS:
        _refuse("Too many deployment steps.")
    clean = {phase: [_step(step, phase) for step in phases[phase]] for phase in PHASES}
    if [step["command"] for step in clean["migrate"]].count(MIGRATE_COMMAND) != 1:
        _refuse("The migrate phase runs migrate exactly once.")
    stages = [step["stage"] for phase in PHASES for step in clean[phase] if step["stage"] is not None]
    if sorted(stages) != sorted(STEP_STAGES):
        _refuse("The stages migrated and runtime_checked are recorded exactly once.")
    if not clean["runtime_checks"] or clean["runtime_checks"][-1]["stage"] != "runtime_checked":
        _refuse("The last runtime check records the stage runtime_checked.")
    return {"protocol": value["protocol"], "migration_mode": value["migration_mode"], "phases": clean}


def load_deployment_document(data):
    """Parse and validate the bytes of a deployment document."""
    if not isinstance(data, (bytes, str)) or len(data) > MAX_DOCUMENT_BYTES:
        _refuse("The deployment document is too large.")
    try:
        value = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        _refuse("The deployment document is not JSON.")
    return validate_deployment_document(value)


def document_commands(document):
    """The management commands a validated document runs, in order."""
    return [step["command"] for phase in PHASES for step in document["phases"][phase]]


__all__ = [
    "DOCUMENT_PATH",
    "MIGRATE_COMMAND",
    "PHASES",
    "DeploymentDocumentError",
    "document_commands",
    "load_deployment_document",
    "parse_protocol",
    "protocol_supported",
    "validate_deployment_document",
]
