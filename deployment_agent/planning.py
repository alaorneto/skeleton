"""Preview of an operation: quick checks, then the release prepared in a thread (#298, #317)."""

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from packaging.version import InvalidVersion, Version

from skeleton_protocol.archive import core_deployment_document
from skeleton_protocol.deployment import protocol_supported
from skeleton_protocol.errors import PackageError
from skeleton_protocol.versioning import release_line

from . import recipe, requirements, selfupdate
from .releases import (
    check_drift,
    check_plan_dependencies,
    create_release,
    file_diff,
    freeze,
    owned_snapshot,
    parse_lock,
    presentation_diff,
    remove_release,
    verified,
)
from .storage import (
    AgentError,
    artifact_id,
    atomic_json,
    deployment_lock,
    digest,
    file_hash,
    identifier,
    load_json,
    log_internal_error,
    now,
)
from .types import JSON, Plan

if TYPE_CHECKING:
    from skeleton_protocol.archive import VerifiedPackage

    from .service import DeploymentService


def plan_status(service: "DeploymentService", plan_id: str) -> JSON:
    """Public view of a plan record: never the inventory, owned files or previous_* (#298)."""
    record = service.store.get("plans", identifier(plan_id))
    state = record.get("state", "ready")  # Records written before #298 are ready plans.
    result = {"id": plan_id, "state": state, "created_at": record.get("created_at")}
    if isinstance(record.get("request"), dict):
        # fetch and set: a plan chosen from the catalogue (#1091); absent on the older path.
        keys = ("action", "artifacts", "app_ids", "fetch", "set", "accept_digests", "suite_plan")
        result["request"] = {key: record["request"][key] for key in keys if key in record["request"]}
    if isinstance(record.get("progress"), dict):
        result["progress"] = record["progress"]
    if state == "ready":
        result["plan"] = record["plan"]
        result["created_at"] = result["created_at"] or record["plan"].get("created_at")
    elif state == "failed":
        result["error"] = record.get("error")
        result["details"] = record.get("details")
    return result


def preview_request(action: object, artifacts: Any, app_ids: Any) -> tuple[list[str], list[str]]:
    """Shape of a preview request: action, artifact digests and app ids (no state read)."""
    artifacts = artifacts or []
    app_ids = app_ids or []
    if (
        action not in ("install", "update", "uninstall", "reinstall", "core_update")
        or not isinstance(artifacts, list)
        or not isinstance(app_ids, list)
        or len(artifacts) > 64
        or len(app_ids) > 64
    ):
        raise AgentError("invalid_preview")
    artifacts = [artifact_id(item) for item in artifacts]
    if (
        len(artifacts) != len(set(artifacts))
        or len(app_ids) != len(set(app_ids))
        or not all(isinstance(value, str) for value in app_ids)
    ):
        raise AgentError("duplicate_or_invalid_components")
    if action == "uninstall" and (not app_ids or artifacts) or action != "uninstall" and (not artifacts or app_ids):
        raise AgentError("invalid_action_targets")
    return artifacts, app_ids


# The first core whose wheel carries the deployment document (#1143): from it on, the agent is
# asked to update only for a protocol it does not run (#1145); older releases keep the line rule.
DOCUMENT_CORE = "0.21.0"


def documented(version: str) -> bool:
    """Whether the core release ``version`` carries the deployment document."""
    try:
        return Version(version) >= Version(DOCUMENT_CORE)
    except InvalidVersion:
        return False


def check_agent_support(packages: Sequence["VerifiedPackage"]) -> None:
    """One agent per major (#1145): an update only for a deployment protocol this agent does not run.

    A core released before the deployment document (#1143) keeps the line rule of #497; a later
    core without it is refused, as the publication tool never builds one.
    """
    for package in packages:
        if package.manifest["kind"] != "core":
            continue
        if not documented(package.manifest["version"]):
            check_agent_line([package.manifest])
            continue
        try:
            document = core_deployment_document(package)
        except PackageError:
            document = None
        if document is None:
            raise AgentError("deployment_document_invalid", 409)
        if not protocol_supported(document["protocol"], recipe.AGENT_PROTOCOL):
            raise AgentError(
                "agent_update_required",
                409,
                details=[
                    {
                        "code": "agent_protocol_unsupported",
                        "component": selfupdate.DISTRIBUTION,
                        "required_protocol": document["protocol"],
                        "supported": recipe.AGENT_PROTOCOL,
                    }
                ],
            )


def check_agent_line(manifests: list[JSON]) -> None:
    """A release without the deployment document: the agent must be on its core's line or newer (#497)."""
    agent = selfupdate.agent_version()
    if agent is None:
        return  # A source checkout of the agent: no lock.
    for manifest in manifests:
        if manifest["kind"] != "core":
            continue
        line = release_line(manifest["version"])
        if release_line(agent) < line:
            required = f">={line[0]}.{line[1]}.0"
            raise AgentError(
                "agent_update_required",
                409,
                details=[
                    {
                        "code": "agent_update_required",
                        "component": selfupdate.DISTRIBUTION,
                        "required": required,
                        "found": agent,
                    }
                ],
            )


def check_preview(
    service: "DeploymentService",
    action: str,
    artifacts: list[str],
    app_ids: list[str],
    *,
    ignore_plan: str | None = None,
    suites: Sequence[JSON] = (),
) -> tuple[Any, Path, JSON]:
    """Checks that need the journal and the active release; the caller holds deployment_lock.

    Dependency problems leave here with their details, synchronously in preview (#298). ``suites``
    are the plan's suite directives (#1140): a member moves only with its suite (``suite_member``).
    """
    from .suites import directives, member_refusal, preview_suites

    suite_plan = directives(list(suites))
    service.ensure_available(ignore_plan=ignore_plan)
    state = service.state()
    source = service.backend.active()
    if str(source) != state["release"]:
        raise AgentError("active_pointer_conflict", 409)
    check_drift(source, state["owned_files"])
    service.backend.preflight(source)  # The operation would fail after maintenance otherwise (#246).
    inventory = state["inventory"]
    old_apps = {entry["manifest"]["app_id"]: entry for entry in inventory["apps"]}
    kinds = []
    manifests = []
    packages = []
    covered = {item["suite_id"] for item in suite_plan}
    installed_suites = inventory.get("suites") or {}
    for app_id in app_ids:  # A member leaves only with its suite (#1140).
        suite_id = (old_apps.get(app_id) or {}).get("suite_id")
        if suite_id and suite_id not in covered:
            raise member_refusal(suite_id, app_id, installed_suites)
    for value in artifacts:
        package = verified(service.store, service.config, value)
        manifest = package.manifest
        packages.append(package)
        manifests.append(manifest)
        kind = manifest["kind"]
        component = manifest.get("app_id", "django-skeleton")
        kinds.append(component)
        existing = old_apps.get(component)
        if manifest.get("suite"):
            if manifest["suite"] not in covered:  # Never installed, updated or reinstalled alone (#1140).
                raise member_refusal(manifest["suite"], component, installed_suites)
            continue  # A member returns, joins or moves with its suite, whatever its state.
        if action == "install" and kind == "app" and existing:
            raise AgentError("already_installed_or_wrong_action", 409)
        if action == "reinstall" and (not existing or existing["state"] != "schema_retained"):
            raise AgentError("not_retained", 409)
        if action in ("update", "core_update") and existing and existing["state"] == "schema_retained":
            raise AgentError("explicit_reinstall_required", 409)
    if len(kinds) != len(set(kinds)) or action == "core_update" and "django-skeleton" not in kinds:
        raise AgentError("duplicate_component_or_missing_core")
    check_agent_support(packages)
    # An update may bring new dependencies along, but must update something installed.
    if action == "update" and not suite_plan and not any(component in old_apps for component in kinds):
        raise AgentError("not_installed_use_install", 409)
    target_suites = preview_suites(
        service.store, service.config, inventory, list(zip(artifacts, manifests, strict=True)), app_ids, suite_plan
    )
    # Resolve the resulting component set before any copy, extraction or lock work.
    core_digest = next(
        (value for value, manifest in zip(artifacts, manifests, strict=True) if manifest["kind"] == "core"),
        (inventory.get("core") or {}).get("digest"),
    )
    check_plan_dependencies(
        service.config,
        service.backend,
        inventory,
        manifests,
        app_ids,
        suggest=service.catalogue_suggestions,
        store=service.store,
        core_digest=core_digest,
        suites=target_suites,
    )
    # What the apps need from the instance (#1546): nothing is prepared for a plan that cannot run.
    requirements.refuse_unmet(
        requirements.evaluate(service.config, requirements.target(inventory, manifests, app_ids)),
        service.backend,
        source,
    )
    return state, source, inventory


def planned_digest(result: JSON) -> str:
    """The digest a plan names for a fetch or upload result (#1129).

    A release package is planned through the core package it carries (the agent kept both), as
    ``skeleton.system.releases.plan_artifact`` does for the page: the plan checks packages, and a
    release package is not one.
    """
    if result.get("kind") == "release":
        return result["core"]["digest"]
    return result["digest"]


def fetch_set(service: "DeploymentService", plan_id: str) -> bool:
    """Download the packages of a plan chosen from the catalogue (#1091), outside the lock.

    Each package goes through ``fetch_release`` (the signed index, digest, signature and
    identity checks of any fetch; an uploaded package is not downloaded again) and its digest
    (the carried core package's, for a release package) joins ``request.artifacts``;
    ``progress`` counts them for the page. False when the plan failed or is no longer
    ``preparing``.
    """
    try:
        record = service.store.get("plans", plan_id)
    except AgentError:
        return False
    request = record.get("request") or {}
    fetch = request.get("fetch") or []
    wanted_suites = request.get("suites") or []
    if record.get("state") != "preparing":
        return False
    if not wanted_suites and (not fetch or len(request.get("artifacts") or []) == len(fetch)):
        return True
    request_record = {key: record.get(key) for key in ("request", "generation", "created_at")}
    artifacts: list[str] = []

    def accepted(component_id: str, version: str) -> JSON:
        accept = next(
            (
                value["digest"]
                for value in request.get("accept_digests") or ()
                if (value["component_id"], value["version"]) == (component_id, version)
            ),
            None,
        )
        return {"accept_digest": accept, "actor_id": request.get("actor_id")} if accept else {}

    from .catalogue import check_suite_member

    fetched: list[tuple[JSON, JSON]] = []
    try:
        # Each signed suite pins its members: verified before any member (#1148), then a directive (#1140).
        for wanted in wanted_suites:
            suite = service.fetch_suite(
                wanted["suite_id"],
                wanted["version"],
                wanted["source_id"],
                **accepted(wanted["suite_id"], wanted["version"]),
            )
            fetched.append((wanted, suite))
        for index, item in enumerate(fetch):
            options = accepted(item["component_id"], item["version"])
            result = service.fetch_release(item["component_id"], item["version"], item["source_id"], **options)
            for _wanted, suite in fetched:
                if item["component_id"] in suite["members"]:
                    check_suite_member(suite, result)
            artifacts.append(planned_digest(result))
            current = service.store.get("plans", plan_id)
            if current.get("state") != "preparing":
                return False
            service.store.put("plans", plan_id, {**current, "progress": {"fetched": index + 1, "total": len(fetch)}})
    except Exception as error:  # noqa: BLE001 - any failure marks the plan failed with its code or class
        preparation_failed(service, plan_id, request_record, error)
        return False
    current = service.store.get("plans", plan_id)
    done = {**current["request"], "artifacts": artifacts, "suites": []}
    done["suite_plan"] = [
        *(done.get("suite_plan") or []),
        *(
            {
                "suite_id": wanted["suite_id"],
                "artifact": suite["digest"],
                "optional": list(wanted.get("optional") or ()),
                "keep": list(wanted.get("keep") or ()),
            }
            for wanted, suite in fetched
        ),
    ]
    service.store.put("plans", plan_id, {**current, "request": done})
    return True


def _skipped_core_versions(service: "DeploymentService", inventory: JSON, artifacts: Sequence[str]) -> list[str]:
    """Intermediate core versions skipped on a verified signed lineage, or [] (#1126)."""
    if not (inventory.get("core") or {}).get("version"):
        return []
    for artifact in artifacts:
        manifest = verified(service.store, service.config, artifact).manifest
        if manifest["kind"] == "core":
            from .catalogue import core_jump_skipped

            return core_jump_skipped(service, inventory, manifest["version"]) or []
    return []


def prepare(service: "DeploymentService", plan_id: str) -> Plan | None:
    """Build the release and the plan of a ``preparing`` record; ``ready`` or ``failed`` at the end."""
    if not fetch_set(service, plan_id):
        return None
    # The commands of the preparation write their output under logs/<plan> (#1232), read on the screen.
    with deployment_lock(service.store.root, blocking=True), service.backend.logging_to(plan_id):
        try:
            request_record = service.store.get("plans", plan_id)
        except AgentError:
            return None
        if request_record.get("state", "ready") != "preparing":
            return None
        request_record = {key: request_record.get(key) for key in ("request", "generation", "created_at", "progress")}
        action = request_record["request"]["action"]
        artifacts, app_ids = request_record["request"]["artifacts"], request_record["request"]["app_ids"]
        suite_plan = list(request_record["request"].get("suite_plan") or ())
        try:
            # The lock was released between preview() and here: everything is checked again.
            state, source, inventory = check_preview(
                service, action, artifacts, app_ids, ignore_plan=plan_id, suites=suite_plan
            )
            if inventory["generation"] != request_record["generation"]:
                raise AgentError("generation_changed", 409)
            service.backend.manage(source, ["check_skeleton_schema"], "runtime", code="current_schema_invalid")
            required = service.config.get("minimum_free_bytes", 512 * 1024 * 1024)
            if shutil.disk_usage(service.config["releases_root"]).free < required:
                raise AgentError("insufficient_disk_space", 409)
        except Exception as error:  # noqa: BLE001 - any failure marks the plan failed with its code or class
            preparation_failed(service, plan_id, request_record, error)
            return None
        release = Path(service.config["releases_root"]) / f"{inventory['generation'] + 1}-{plan_id}"
        try:
            skipped_versions = _skipped_core_versions(service, inventory, artifacts) if action == "core_update" else []
            create_kwargs: dict[str, Any] = {"skipped_versions": skipped_versions} if skipped_versions else {}
            if suite_plan:
                create_kwargs["suites"] = suite_plan
            target = create_release(
                service.config, service.store, service.backend, inventory, artifacts, app_ids, release, **create_kwargs
            )
            graph = service.backend.probe(release)
            from . import recipe

            # The deployment steps of the release, checked before the plan exists (#1143).
            deployment = recipe.resolve(graph, target["core"]["version"])
            service.backend.configuration_checks(release)  # Before the person approves, not after (#1545).
            infrastructure = release / "infrastructure.json"
            service.backend.export_infrastructure(release, infrastructure)
            target["frozen_infrastructure"] = {"path": str(infrastructure), "sha256": file_hash(infrastructure)}
            atomic_json(release / "inventory.json", target, 0o644)
            owned = owned_snapshot(release)
            atomic_json(release / "owned-files.json", owned, 0o644)
            from .assembly import record_inputs

            # What the followers need to build this same release themselves (#935).
            record_inputs(
                service,
                release,
                artifacts=list(artifacts),
                app_ids=list(app_ids),
                base_generation=inventory["generation"],
                skipped_versions=skipped_versions,
                **({"suites": suite_plan} if suite_plan else {}),
            )
            components = [
                {
                    "component_id": "django-skeleton",
                    **{key: target["core"][key] for key in ("version", "digest", "publisher")},
                }
            ]
            components += [
                {
                    "component_id": entry["manifest"]["app_id"],
                    "version": entry["manifest"]["version"],
                    "digest": entry.get("digest"),
                    "state": entry["state"],
                    "publisher": entry["manifest"]["publisher"],
                }
                for entry in target["apps"]
            ]
            retained_impact = [
                load_json(reference["path"]).get("impact", {}) for reference in target["retained_schema_paths"]
            ]
            plan: Plan = {
                "id": plan_id,
                "generation": inventory["generation"],
                "action": action,
                "components": components,
                "files": file_diff(state["owned_files"], owned),
                "migrations": graph["migrations"],
                "applied_migrations": graph["applied"],
                "migration_targets": graph["targets"],
                "impact": {**graph["impact"], "retained_schema": retained_impact},
                "maintenance": True,
                "backup_required": True,
                "recovery": "restore_database_and_previous_release_before_new_writes; operator_repair_to_complete",
                "release": str(release),
                "release_digest": digest(owned),
                "artifacts": artifacts,
                "app_ids": app_ids,
                "created_at": now(),
                "backend": service.config["backend"],
            }
            plan["presentation_changes"] = presentation_diff(inventory, target)
            plan["rollout_mode"], plan["rollout_reason"] = rollout_eligibility(plan, inventory, target)
            plan["deployment"] = deployment  # Part of the approved digest: what the agent will run.
            plan["migration_mode"], plan["migration_mode_reason"] = migration_mode(graph, target, deployment)
            # What would fail the backup or the restore, before any maintenance (#1007).
            # Only a cluster rolls; whoever then chooses the window is still refused before it.
            rolls = plan["rollout_mode"] == "rolling" and getattr(service, "coordinator", None) is not None
            plan["preflight"] = service.backend.database_checks(
                source, int(graph.get("added_relations", 0)), restores=not rolls
            )
            plan["rehearsal"] = rehearsal(service, release, source, plan)  # A failure refuses the plan (#1010).
            plan["dropped_dependencies"] = dropped_dependencies(source, release)
            # What the apps need and how the instance stands (#1546); the required ones are all met here.
            rows = requirements.evaluate(service.config, requirements.installed(target))
            plan["requirements"] = requirements.plan_rows(
                requirements.confirm(rows, service.backend, release), inventory
            )
            if skipped_versions:
                plan["skipped_versions"] = skipped_versions
            if suite_plan:  # What the plan does with each suite (#1140): part of the approved digest.
                plan["suites"] = suite_changes(suite_plan, inventory, target)
            plan["resources"] = [
                {
                    "resource": service.config["active_link"],
                    "owner": "deployment",
                    "action": "replace_symlink",
                    "before": str(source),
                    "after": str(release),
                },
                {
                    "resource": "database",
                    "owner": "deployment",
                    "action": "migrate",
                    "before": digest(graph["applied"]),
                    "after": digest(graph["targets"]),
                },
                {"resource": "maintenance", "owner": "deployment", "action": "gate_and_drain"},
            ]
            plan["digest"] = digest(plan)
            # Frozen before it is ready (#1338): ``ready`` is the last write under the lock, so an
            # approval sent the moment the screen shows the plan never finds the lock still held.
            freeze(release)
            if service.store.get("plans", plan_id).get("state") != "preparing":
                raise AgentError("preparation_cancelled", 409)  # Cancelled while it ran (#1234).
            service.store.put(
                "plans",
                plan_id,
                {
                    **request_record,
                    "state": "ready",
                    "plan": plan,
                    "inventory": target,
                    "owned_files": owned,
                    "source_owned_digest": digest(state["owned_files"]),
                    "previous_release": str(source),
                    "previous_inventory": inventory,
                    "previous_owned_files": state["owned_files"],
                },
            )
            return plan
        except Exception as error:  # noqa: BLE001 - any failure removes the partial release and fails the plan
            if release.exists():
                # Preparation has not touched live state; retain no unsigned/partial executable release.
                remove_release(release)
            preparation_failed(service, plan_id, request_record, error)
            return None


def suite_changes(suite_plan: Sequence[JSON], before: JSON, after: JSON) -> list[JSON]:
    """Each suite directive with the versions it moves between and its members (#1140)."""
    old, new = before.get("suites") or {}, after.get("suites") or {}
    changes = []
    for item in suite_plan:
        suite_id = item["suite_id"]
        record = new.get(suite_id) or {}
        previous = old.get(suite_id) or {}
        changes.append(
            {
                **item,
                "operation": "uninstall" if item.get("remove") else "update" if previous else "install",
                "installed": previous.get("version"),
                "version": record.get("version"),
                "name": record.get("name") or previous.get("name") or suite_id,
                "members": record.get("members") or previous.get("members") or {"required": [], "optional": []},
            }
        )
    return changes


# Locks one operation may take (its table, indexes, sequence, TOAST, triggers' targets); with the
# relations already in the schema, the estimate must fit in half the shared lock table (#1000).
LOCKS_PER_OPERATION = 8


def migration_mode(
    graph: Mapping[str, Any], target: JSON, document: Mapping[str, Any] | None = None
) -> tuple[str, str | None]:
    """``("atomic", None)`` when every pending migration can run in one transaction (#1000).

    Otherwise ``("one_by_one", reason)``, the way ``migrate`` always ran: the release's deployment
    document (#1143), or the legacy recipe by the core version, does not run migrations in one
    transaction (``core_without_atomic_migrate``); a pending migration is not atomic,
    such as ``AddIndexConcurrently`` (``non_atomic_migration``); or one transaction could exhaust
    the database's lock table (``lock_capacity``). With no migration, ``("none", None)``.
    """
    from . import recipe

    migrations = graph["migrations"]
    if not migrations:
        return "none", None
    version = (target.get("core") or {}).get("version")
    if document is None:
        document = recipe.legacy_document(version) if version else {"migration_mode": "one_by_one"}
    if document.get("migration_mode") != "atomic":
        return "one_by_one", "core_without_atomic_migrate"
    if any(not migration["atomic"] for migration in migrations):
        return "one_by_one", "non_atomic_migration"
    locks = graph.get("locks") or {}
    operations = sum(len(migration["operations"]) for migration in migrations)
    needed = int(locks.get("relations", 0)) + LOCKS_PER_OPERATION * operations
    if not locks.get("capacity") or needed > int(locks["capacity"]) // 2:
        return "one_by_one", "lock_capacity"
    return "atomic", None


REHEARSAL_MAX_BYTES = 2 * 1024**3  # Above, the plan says the rehearsal was skipped.


def rehearsal(service: "DeploymentService", release: Path, source: Path, plan: Plan) -> JSON:
    """The migrations of the plan over a copy of the production data, before any maintenance (#1010).

    ``not_configured`` without ``rehearsal_env_file``; ``not_needed`` without migrations; ``skipped``
    (``too_large``) above ``rehearsal_max_bytes`` of tables; ``passed`` with its duration and the size
    of the dump. A rehearsal that fails raises its code: the plan fails and cannot be approved.
    """
    if not service.config.get("rehearsal_env_file"):
        return {"state": "not_configured"}
    if not plan["migrations"]:
        return {"state": "not_needed"}
    tables = (plan.get("preflight") or {}).get("table_bytes")
    maximum = service.config.get("rehearsal_max_bytes", REHEARSAL_MAX_BYTES)
    if isinstance(tables, int) and tables > maximum:
        return {"state": "skipped", "reason": "too_large", "table_bytes": tables}
    return service.backend.rehearse(release, source, atomic=plan.get("migration_mode") == "atomic")


def rollout_eligibility(plan: Mapping[str, Any], before: JSON, after: JSON) -> tuple[str, str | None]:
    """``("rolling", None)`` when old and new release can serve the same database at once (#682).

    Only a patch of the same ``major.minor`` line, without any migration and without an app added
    or removed: then a cluster switches node by node with no maintenance window. Anything else
    keeps the window, with the reason shown in the preview.
    """
    from packaging.version import Version

    if plan["migrations"]:
        return "window", "migrations_present"
    old_version = (before.get("core") or {}).get("version")
    new_version = (after.get("core") or {}).get("version")
    if not old_version or not new_version:
        return "window", "minor_change"  # An unidentified core never rolls.
    old, new = Version(old_version), Version(new_version)
    if (old.major, old.minor) != (new.major, new.minor):
        return "window", "minor_change"

    def apps(inventory: JSON) -> set[str]:
        return {
            entry["manifest"]["app_id"] for entry in inventory.get("apps", []) if entry["state"] != "schema_retained"
        }

    if apps(before) != apps(after):
        return "window", "app_set_changed"
    return "rolling", None


def dropped_dependencies(active: Path, release: Path) -> list[str]:
    """Distributions the active release installs and the new one no longer does (#495)."""
    before, after = Path(active) / "requirements.lock", Path(release) / "requirements.lock"
    if not before.is_file() or not after.is_file():
        return []
    return sorted(set(parse_lock(before)) - set(parse_lock(after)))


def preparation_failed(service: "DeploymentService", plan_id: str, request_record: JSON, error: BaseException) -> None:
    """Record the error code (AgentError) or the class name; the message never leaves the agent."""
    if not isinstance(error, AgentError):
        log_internal_error(error)
    try:
        if service.store.get("plans", plan_id).get("state") != "preparing":
            return  # Cancelled from the screen (#1234): that outcome stays.
    except AgentError:
        return
    details = getattr(error, "details", None)
    service.store.put(
        "plans",
        plan_id,
        {
            **request_record,
            "state": "failed",
            "error": getattr(error, "code", None) or type(error).__name__,
            "details": details if details else None,
        },
    )


def request_preview(service: "DeploymentService", action: str, artifacts: Any, app_ids: Any) -> str:
    """The quick checks of a preview and its ``preparing`` record, under the lock; the plan id."""
    artifacts, app_ids = preview_request(action, artifacts, app_ids)
    with deployment_lock(service.store.root):
        action, artifacts, app_ids, suite_plan = uploaded_suite(service, action, artifacts, app_ids)
        state, _, _ = check_preview(service, action, artifacts, app_ids, suites=suite_plan)
        plan_id = str(uuid4())
        service.store.put(
            "plans",
            plan_id,
            {
                "state": "preparing",
                "request": {
                    "action": action,
                    "artifacts": artifacts,
                    "app_ids": app_ids,
                    **({"suite_plan": suite_plan} if suite_plan else {}),
                },
                "generation": state["inventory"]["generation"],
                "created_at": now(),
                "error": None,
                "details": None,
            },
        )
    return plan_id


def uploaded_suite(
    service: "DeploymentService", action: str, artifacts: list[str], app_ids: list[str]
) -> tuple[str, list[str], list[str], list[JSON]]:
    """An uploaded ``.sksuite`` among the packages (#1140): ``(action, artifacts, removals, directives)``.

    The suite's members come as the other packages of the request, or are already installed at
    the version and digest it pins. The optional members are those sent (and, on an update,
    those installed that the new version still has); a member the new version no longer has
    is removed with the update.
    """
    from .suites import suite_package

    found = [(value, suite_package(service.store, service.config, value)) for value in artifacts]
    suites = [(value, package) for value, package in found if package is not None]
    if not suites:
        return action, artifacts, app_ids, []
    if len(suites) != 1 or action not in ("install", "update"):
        raise AgentError("invalid_action_targets")
    artifact, package = suites[0]
    suite_id = package.manifest["suite_id"]
    rest = [value for value in artifacts if value != artifact]
    sent = {verified(service.store, service.config, value).manifest.get("app_id") for value in rest}
    inventory = service.state()["inventory"]
    record = (inventory.get("suites") or {}).get(suite_id)
    optional_members = {app_id for app_id, member in package.members.items() if member["optional"]}
    chosen = optional_members & (sent | set((record or {}).get("members", {}).get("optional", ())))
    wanted = {app_id for app_id, member in package.members.items() if not member["optional"]} | chosen
    leaving = sorted(
        entry["manifest"]["app_id"]
        for entry in inventory["apps"]
        if entry.get("suite_id") == suite_id and entry["manifest"]["app_id"] not in wanted
    )
    has_update = record is not None or any(
        entry["manifest"]["app_id"] in sent and entry["state"] == "installed" for entry in inventory["apps"]
    )
    directive = {"suite_id": suite_id, "artifact": artifact, "optional": sorted(chosen), "keep": []}
    return ("update" if has_update else "install"), rest, leaving, [directive]


def request_set_preview(service: "DeploymentService", body: object) -> str:
    """A plan chosen from the catalogue (#1091): the ``preparing`` record of its set; the plan id.

    The set comes from the verified caches, never from the body. A core above the agent's line
    is refused before any download; the packages are fetched by the preparation thread.
    """
    from .catalogue import accepted_digests, set_request, set_selection

    request = set_request(body)
    accepted, actor = accepted_digests(body)
    with deployment_lock(service.store.root):
        service.ensure_available()
        state = service.state()
        selection = set_selection(service, request)
        if selection["core"] is not None and not documented(selection["core"]):
            # A documented core is checked by its protocol once its package is fetched (#1145).
            check_agent_line([{"kind": "core", "version": selection["core"]}])
        plan_id = str(uuid4())
        service.store.put(
            "plans",
            plan_id,
            {
                "state": "preparing",
                "request": {
                    "action": selection["action"],
                    "artifacts": [],
                    "app_ids": selection["removals"],
                    "fetch": selection["fetch"],
                    "set": {**request, "changes": selection["changes"]},
                    "suites": selection["suites"],
                    "suite_plan": selection["suite_plan"],
                    **({"accept_digests": accepted, "actor_id": actor} if accepted else {}),
                },
                "generation": state["inventory"]["generation"],
                "created_at": now(),
                "progress": {"fetched": 0, "total": len(selection["fetch"])},
                "error": None,
                "details": None,
            },
        )
    return plan_id
