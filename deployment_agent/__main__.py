"""Standalone CLI stays usable when the managed Django release cannot start."""

import argparse
import json
import sys
import time
from typing import Any

from . import bootstrap, selfupdate
from .config import Config
from .server import StatusTickets, refused_start, serve
from .service import DeploymentService
from .storage import AgentError
from .types import JSON


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skeleton-deployment-agent")
    parser.add_argument("--config", required=True, help="Private operator-owned JSON configuration")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    initialize = commands.add_parser(
        "initialize", help="Adopt an explicitly inventoried signed base, refusing modified/unknown forks"
    )
    initialize.add_argument("--inventory", required=True)
    initialize.add_argument("--core-package", required=True)
    initialize.add_argument("--app-package", action="append", default=[])
    bootstrap = commands.add_parser(
        "bootstrap", help="Install generation 0 from a signed release package, without adoption (#652)"
    )
    bootstrap.add_argument("--release-file", help="A local release package instead of a catalogue source")
    bootstrap.add_argument("--version", help="The core version to install (default: the newest published)")
    bootstrap.add_argument("--source", help="The catalogue source id to fetch from")
    commands.add_parser("inventory")
    journal = commands.add_parser("journal")
    journal.add_argument("--offline", action="store_true", help="Read the journal on disk (the daemon may be up)")
    status = commands.add_parser("operation")
    status.add_argument("operation_id")
    upload = commands.add_parser("upload")
    upload.add_argument("artifact")
    preview = commands.add_parser("preview")
    preview.add_argument("action", choices=("install", "update", "uninstall", "reinstall", "core_update"))
    preview.add_argument("--artifact", action="append", default=[], help="Previously uploaded artifact digest")
    preview.add_argument("--app-id", action="append", default=[])
    preview_set = commands.add_parser(
        "preview-set", help="Prepare a plan chosen from the verified catalogues: the agent computes the set (#1091)"
    )
    preview_set.add_argument(
        "kind",
        choices=("core_step", "app_install", "apps_update_all", "suite_install", "suite_update", "suite_uninstall"),
    )
    preview_set.add_argument("--version")
    preview_set.add_argument("--source-id")
    preview_set.add_argument("--scope", choices=("required", "all"))
    preview_set.add_argument("--component-id")
    preview_set.add_argument("--suite-id")
    preview_set.add_argument(
        "--optional", action="append", default=None, help="An optional member of the suite to install (#1140)"
    )
    preview_set.add_argument(
        "--keep", action="append", default=None, help="A member the new suite version drops, kept as an app of its own"
    )
    submit = commands.add_parser("submit")
    submit.add_argument("--plan-id", required=True)
    submit.add_argument("--plan-digest", required=True)
    submit.add_argument("--generation", required=True, type=int)
    submit.add_argument("--operation-id", required=True)
    submit.add_argument("--actor-id", required=True)
    submit.add_argument("--request-id", required=True)
    commands.add_parser("check-updates")
    commands.add_parser("sources", help="Release sources: the agent file's and the ones registered on the page")
    commands.add_parser(
        "publishers", help="Trusted publishers: the agent file's and the app ones registered on the page"
    )
    commands.add_parser("update-status", help="Last check of the sources and the update paths, without network")
    fetch = commands.add_parser("fetch-release")
    fetch.add_argument("component_id")
    fetch.add_argument("version")
    fetch.add_argument("source_id")
    recovery = commands.add_parser(
        "recover", help="Recovery through the running daemon (#1005); --offline only with the daemon stopped"
    )
    recovery.add_argument("--offline", action="store_true", help="Without the daemon: refused while it runs")
    recovery.add_argument("operation_id")
    recovery.add_argument("action", choices=("restore", "complete", "abort"))
    recovery.add_argument(
        "--acknowledge-new-writes",
        action="store_true",
        help="Operator reviewed loss/reconciliation of writes after cutover",
    )
    recovery.add_argument(
        "--external-restored",
        action="store_true",
        help="abort after the operator restored the database to the restore point (#683)",
    )
    commands.add_parser("revoke-status-tickets")
    commands.add_parser(
        "rescue-code", help="Print a new single-use code of the rescue console; works with the daemon up (#1228)"
    )
    commands.add_parser("revoke-rescue-sessions", help="End every session of the rescue console (#1228)")
    commands.add_parser("selfcheck", help="Load the configuration and the agent modules; print the version")
    control = commands.add_parser(
        "control", help="Ask application containers to stop or restart and wait (service_control, #651)"
    )
    control.add_argument("action", choices=("stop", "restart"))
    control.add_argument("services", nargs="+")
    control.add_argument("--release", default="")
    control.add_argument("--operation", default="")
    rollback = commands.add_parser(
        "agent-rollback", help="Point the agent back at its previous version and restart it (through the daemon)"
    )
    rollback.add_argument("--offline", action="store_true", help="Without the daemon: refused while it runs")
    rollback.add_argument("--root", help="Agent root directory instead of agent_root")
    cluster = commands.add_parser("cluster", help="The agents of a cluster: status, handover, forget (#678)")
    cluster_actions = cluster.add_subparsers(dest="cluster_action", required=True)
    cluster_actions.add_parser("status", help="The primary, its epoch and every node")
    handover = cluster_actions.add_parser("handover", help="Ask the idle primary to give the lock to a candidate")
    handover.add_argument("--to", required=True, dest="target")
    forget = cluster_actions.add_parser("forget", help="Remove a node that left the cluster (never the primary)")
    forget.add_argument("node_id")
    admit = cluster_actions.add_parser(
        "admit", help="Take a forgotten candidate back, with SKELETON_INSTANCE_MODE=replicated (#1531)"
    )
    admit.add_argument("node_id")
    cluster_actions.add_parser("restart", help="Restart every node with the same release, one at a time (#682)")
    prune = commands.add_parser(
        "prune", help="Offline: list, and with --apply remove, releases, plans, images and backups no operation needs"
    )
    prune.add_argument("--offline", action="store_true", help="Without the daemon: refused while it runs")
    prune.add_argument("--plan-days", type=int, default=7, help="Unsubmitted previews older than N days")
    prune.add_argument("--backup-days", type=int, default=None, help="Also backups and logs older than N days")
    prune.add_argument("--apply", action="store_true", help="Remove; without it, only list")
    return parser


def revoke_status_tickets(service: DeploymentService) -> JSON:
    StatusTickets(service).revoke()
    return {"state": "revoked"}


# Offline commands act on the journal directly; the agent daemon must be stopped for initialize
# and recover. Each returns the JSON printed on success.
OFFLINE = {
    "initialize": lambda service, options: service.initialize(
        options.inventory, core_package=options.core_package, app_packages=options.app_package
    ),
    "bootstrap": lambda service, options: bootstrap.install_initial(
        service, release_file=options.release_file, version=options.version, source_id=options.source
    ),
    "recover": lambda service, options: service.recover(
        options.operation_id,
        options.action,
        acknowledge_new_writes=options.acknowledge_new_writes,
        external_restored=options.external_restored,
    ),
    "journal": lambda service, options: {
        "operations": [service.public_operation(row) for row in service.store.operations()]
    },
    "prune": lambda service, options: service.prune(
        plan_days=options.plan_days, backup_days=options.backup_days, apply=options.apply
    ),
    "revoke-status-tickets": lambda service, options: revoke_status_tickets(service),
    "agent-rollback": lambda service, options: selfupdate.rollback(service.config, root=options.root),
}
# The offline commands that write the journal, the releases or the agent's code: each holds the node's
# life lock for its whole run, so it refuses with agent_running while the daemon is up (#1002).
EXCLUSIVE = ("initialize", "bootstrap", "recover", "prune", "revoke-status-tickets", "agent-rollback")
ONLINE = {
    "inventory": lambda client, options: client.inventory(),
    "operation": lambda client, options: client.operation(options.operation_id),
    "upload": lambda client, options: client.upload(options.artifact),
    "submit": lambda client, options: client.submit(
        options.plan_id,
        options.plan_digest,
        options.generation,
        options.operation_id,
        options.actor_id,
        options.request_id,
    ),
    "check-updates": lambda client, options: client.check_updates(),
    "sources": lambda client, options: client.sources(),
    "publishers": lambda client, options: client.publishers(),
    "update-status": lambda client, options: client.update_status(),
    "fetch-release": lambda client, options: client.fetch_release(
        options.component_id, options.version, options.source_id
    ),
}


# The commands that run through the daemon by default (#1005); --offline keeps the old way.
THROUGH_DAEMON = ("recover", "prune", "journal", "agent-rollback")
RECOVERY_DONE = ("restored", "aborted", "ready", "recovery_failed")


def through_daemon(client: Any, options: argparse.Namespace) -> JSON:
    """``recover``, ``prune``, ``journal`` and ``agent-rollback`` with the daemon up (#1005)."""
    if options.command == "journal":
        return client.journal()
    if options.command == "prune":
        return client.prune(plan_days=options.plan_days, backup_days=options.backup_days, apply=options.apply)
    if options.command == "agent-rollback":
        return client.agent_rollback()
    started = client.recover(
        options.operation_id,
        options.action,
        acknowledge_new_writes=options.acknowledge_new_writes,
        external_restored=options.external_restored,
    )
    stage = started.get("stage")
    while True:  # The recovery runs in the daemon: follow it until its own final stage.
        result = client.operation(options.operation_id)
        if result.get("stage") != stage and result.get("stage") in RECOVERY_DONE:
            return result
        time.sleep(2)


def rescue_command(config: Config, command: str) -> JSON:
    """``rescue-code`` and ``revoke-rescue-sessions``: the last resort of who lost every code (#1228)."""
    from pathlib import Path

    from .rescue import PREFIX, RescueCodes, RescueSessions

    root = Path(config["storage_root"])
    if not root.is_dir():
        raise AgentError("storage_root_missing")
    if command == "revoke-rescue-sessions":
        from .rescue import record_event

        RescueSessions(root).revoke()
        record_event(root, "sessions_revoked")
        return {"state": "revoked"}
    return {**RescueCodes(root).add(), "path": PREFIX}


def control_services(config: Config, options: argparse.Namespace) -> JSON:
    """Write one request per service and wait for every confirmation (deployment_agent.control)."""
    from pathlib import Path

    from .control import ControlError, request_and_wait
    from .storage import AgentError

    settings = config.get("service_control")
    if not settings:
        raise AgentError("service_control_not_configured")
    try:
        states = request_and_wait(
            Path(settings["control_root"]),
            Path(settings["state_root"]),
            list(options.services),
            options.action,
            timeout=float(settings.get("timeout", config.get("command_timeout", 1800))),
            release=options.release,
            operation=options.operation,
        )
    except ControlError as error:
        raise AgentError(error.code, 409) from None
    return {"action": options.action, "services": states}


def cluster_command(config: Config, options: argparse.Namespace) -> JSON:
    """``cluster status|handover|forget|admit``: straight to the coordination state, without the daemon."""
    from . import joins
    from .coordination import coordinator_for
    from .storage import AgentError, Store

    if options.cluster_action == "restart":  # Through the daemon, which holds the primary's lock.
        from skeleton_protocol.client import AgentClient

        client = AgentClient(config["socket_path"], config["token_file"], timeout=config.get("command_timeout", 1800))
        return client.cluster_restart()
    coordinator = coordinator_for(config)
    if coordinator is None:
        raise AgentError("cluster_not_configured")
    try:
        if options.cluster_action == "status":
            return coordinator.status()
        if options.cluster_action == "forget":
            joins.forget(coordinator, options.node_id)
            return {"state": "forgotten", "node_id": options.node_id}
        if options.cluster_action == "admit":
            joins.readmit(coordinator, options.node_id)
            return {"state": "admitted", "node_id": options.node_id}
        states = Store(config["storage_root"]).operation_states().values()
        busy = any(state in ("queued", "running", "interrupted") for state in states)
        return coordinator.request_handover(options.target, busy=busy)
    finally:
        coordinator.close()


SET_OPTIONS = ("version", "source_id", "scope", "component_id", "suite_id", "optional", "keep")


def set_body(options: argparse.Namespace) -> JSON:
    """The ``/plan-set`` body of ``preview-set``: the kind and the options given; the agent checks them."""
    return {
        "kind": options.kind,
        **{name: getattr(options, name) for name in SET_OPTIONS if getattr(options, name) is not None},
    }


def follow_preview(client: Any, options: argparse.Namespace) -> Any:
    """The plan is prepared in the agent (#298): follow it until it is ready (plan) or failed (None)."""
    if options.command == "preview-set":
        result = client.preview_set(**set_body(options))
    else:
        result = client.preview(options.action, artifacts=options.artifact, app_ids=options.app_id)
    while result.get("state") == "preparing":
        time.sleep(2)
        result = client.plan(result["id"])
    if result.get("state") == "failed":
        failure = {"error": result.get("error"), "details": result.get("details")}
        print(json.dumps(failure), file=sys.stderr)
        return None
    return result.get("plan", result)


def main() -> int:
    options = build_parser().parse_args()
    if options.command == "selfcheck":
        # Writes nothing: not even the service's directories. A refusal is a JSON report on stdout
        # too, the code the agent that builds this version shows (#1236).
        try:
            print(json.dumps(selfupdate.selfcheck(Config.load(options.config)), sort_keys=True))
        except ValueError as error:
            code = getattr(error, "code", None)
            print(json.dumps({"ok": False, "error": code if isinstance(code, str) else "config_invalid"}))
            return 1
        return 0
    try:
        config = Config.load(options.config)
        if options.command in ("rescue-code", "revoke-rescue-sessions"):
            # Only the console's own files in storage_root (#1228): with the daemon up or down.
            print(json.dumps(rescue_command(config, options.command), indent=2, sort_keys=True))
            return 0
        if options.command == "control":  # A fixed hook: no journal, no service state.
            print(json.dumps(control_services(config, options), sort_keys=True))
            return 0
        if options.command == "cluster":
            print(json.dumps(cluster_command(config, options), indent=2, sort_keys=True))
            return 0
        if options.command in THROUGH_DAEMON and not options.offline:
            from skeleton_protocol.client import AgentClient

            client = AgentClient(
                config["socket_path"], config["token_file"], timeout=config.get("command_timeout", 1800)
            )
            print(json.dumps(through_daemon(client, options), indent=2, sort_keys=True))
            return 0
        if options.command in EXCLUSIVE:
            from .storage import hold_agent_lock

            hold_agent_lock(config)
        service = DeploymentService(config)
        if options.command == "serve":
            try:
                return serve(service)
            except AgentError as error:
                refused = refused_start(config, error)
                if refused is None:
                    raise
                return refused
        if options.command in OFFLINE:
            result = OFFLINE[options.command](service, options)
        else:
            # Online commands go through the same bounded authenticated interface as the platform admin.
            from skeleton_protocol.client import AgentClient

            client = AgentClient(
                config["socket_path"], config["token_file"], timeout=config.get("command_timeout", 1800)
            )
            if options.command in ("preview", "preview-set"):
                result = follow_preview(client, options)
                if result is None:
                    return 1
            else:
                result = ONLINE[options.command](client, options)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except ValueError as error:
        print(json.dumps({"error": getattr(error, "code", type(error).__name__)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
