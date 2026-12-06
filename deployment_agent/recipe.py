"""The deployment steps of a release (#1143): its signed document, or the legacy recipe.

A core release says in its deployment document (inside the signed core wheel, read by the probe
in the prepared release) which deployment protocol it needs and which management commands run
in each phase. The agent supports one protocol range, checks the document and every command
before any maintenance, and runs the steps in the order of the phases; it keeps the rest (backup,
journal, cutover, health and rollback). A release without the document is a release made before
it: the legacy recipe below is exactly what the agent ran for it until then.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version

from skeleton.system.packaging.deployment import (
    MIGRATE_COMMAND,
    PHASES,
    DeploymentDocumentError,
    document_commands,
    load_deployment_document,
    protocol_supported,
)

from .storage import AgentError
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

# The deployment protocol this agent runs: every 1.x up to 1.0.
AGENT_PROTOCOL = "1.0"
# The protocol the legacy recipe stands for.
LEGACY_PROTOCOL = "1.0"
# First core release whose apps are closed by default and that ships ``upgrade_app_activation`` (#22).
APP_ACTIVATION_UPGRADE_CORE = Version("0.1.0")
# First core release that ships ``check_application_configuration``.
APPLICATION_CONFIGURATION_CORE = Version("0.2.0")
# First core release that ships ``migrate_atomic``: every pending migration in one transaction (#1000).
MIGRATE_ATOMIC_CORE = Version("0.13.0")
MIGRATION_LOCK_TIMEOUT_S = 60
PROFILES = {"owner": "migration", "runtime": "runtime"}


def _step(command: str, args: list[str], code: str, role: str = "runtime", stage: str | None = None) -> JSON:
    return {"command": command, "args": args, "stage": stage, "failure_code": code, "role": role}


def legacy_document(core_version: str) -> JSON:
    """The steps of a release without a document, as the agent ran them before #1143."""
    try:
        version = Version(core_version)
    except InvalidVersion:
        raise AgentError("deployment_document_invalid", 409) from None
    post_migrate = []
    if version >= APP_ACTIVATION_UPGRADE_CORE:
        post_migrate.append(_step("upgrade_app_activation", [], "app_activation_upgrade_failed"))
    checks = [_step("check_skeleton_schema", [], "runtime_schema_failed")]
    if version >= APPLICATION_CONFIGURATION_CORE:
        checks.append(_step("check_application_configuration", [], "application_configuration_invalid"))
    checks += [
        _step("validate_provider_bindings", ["--database", "default"], "provider_bindings_failed"),
        _step("check", ["--deploy"], "deployment_checks_failed", stage="runtime_checked"),
    ]
    return {
        "protocol": LEGACY_PROTOCOL,
        "migration_mode": "atomic" if version >= MIGRATE_ATOMIC_CORE else "one_by_one",
        "phases": {
            "pre_migrate": [],
            "migrate": [
                _step(MIGRATE_COMMAND, ["--noinput"], "migration_failed", "owner", "migrated"),
                _step("sync_table_catalog", [], "catalogue_sync_failed", "owner"),
            ],
            "post_migrate": post_migrate,
            "runtime_checks": checks,
        },
    }


def resolve(graph: Mapping[str, Any], core_version: str, *, supported: str = AGENT_PROTOCOL) -> JSON:
    """The steps of the prepared release, checked before any maintenance.

    ``graph`` is the probe of the release: ``deployment`` (the document text, or None for a
    release made before #1143) and ``commands`` (the management commands it has). Refuses a
    document out of the closed schema, a protocol this agent does not run and a command the
    release does not have, with the release untouched.
    """
    text = graph.get("deployment")
    if text is None:
        document, source = legacy_document(core_version), "legacy"
    else:
        try:
            document, source = load_deployment_document(text), "document"
        except DeploymentDocumentError:
            raise AgentError("deployment_document_invalid", 409) from None
    if not protocol_supported(document["protocol"], supported):
        raise AgentError(
            "deployment_protocol_unsupported",
            409,
            {"required_protocol": document["protocol"], "supported": supported},
        )
    commands = graph.get("commands")
    if not isinstance(commands, list):
        raise AgentError("deployment_document_invalid", 409)
    needed = set(document_commands(document)) | (
        {"migrate_atomic"} if document["migration_mode"] == "atomic" else set()
    )
    missing = sorted(needed - set(commands))
    if missing:
        raise AgentError("deployment_command_missing", 409, {"commands": missing[:8]})
    return {"source": source, **document}


def migration_arguments(document: Mapping[str, Any], plan: Mapping[str, Any], step: Mapping[str, Any]) -> list[str]:
    """``migrate`` as the approved plan runs it: in one transaction when the plan says ``atomic``."""
    if plan.get("migration_mode") == "atomic" and document.get("migration_mode") == "atomic":
        return ["migrate_atomic", "--noinput", "--lock-timeout", str(MIGRATION_LOCK_TIMEOUT_S)]
    return [MIGRATE_COMMAND, *step["args"]]


def run(
    service: "DeploymentService",
    release: Path,
    document: Mapping[str, Any],
    *,
    plan: Mapping[str, Any],
    operation: JSON | None = None,
    with_migrations: bool = True,
) -> None:
    """Run the steps phase by phase; a failure raises the step's code (the caller rolls back).

    The stage of a step is recorded once it succeeds, only with an ``operation`` (a rolling patch
    records its own). Without migrations (a rolling patch) ``migrate`` itself is skipped.
    """
    for phase in PHASES:
        for step in document["phases"][phase]:
            if step["command"] == MIGRATE_COMMAND:
                if not with_migrations:
                    continue
                arguments = migration_arguments(document, plan, step)
            else:
                arguments = [step["command"], *step["args"]]
            if step["role"] == "owner":
                service.assert_primary()  # Fenced by the epoch before the owner writes (#678).
            service.backend.manage(release, arguments, PROFILES[step["role"]], code=step["failure_code"])
            if operation is not None and step["stage"] is not None:
                service.stage(operation, step["stage"])


def of_plan(plan: Mapping[str, Any], core_version: str) -> JSON:
    """The steps the plan approved; a plan made before #1143 runs the legacy recipe."""
    document = plan.get("deployment")
    if isinstance(document, dict):
        return dict(document)
    return {"source": "legacy", **legacy_document(core_version)}


def supported_protocol() -> JSON:
    """What this agent tells the platform: the deployment protocol it runs."""
    return {"protocol": AGENT_PROTOCOL}
