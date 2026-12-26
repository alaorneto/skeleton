"""The remedy of every agent error code the screen can show (#1240), and the two justified exception lists.

Each code of ``ERROR_TEXT`` (``updates_text.py``) sits in exactly one group of ``REMEDY_CODES``: what the
operator does next, as a code of a closed vocabulary. The web turns the remedy into a link (``updates._remedy``).
A code the agent or the protocol library raises is either in ``ERROR_TEXT`` or in one of the two lists below,
each with its reason; ``tests/unit/test_updates_codes.py`` keeps it so and stops the lists from growing.

- ``INFRASTRUCTURE_ONLY``: what only the server fixes. By decision (#1227) only trust and infrastructure stay
  there: the publishers of the core and of the agent, credentials, the image, the volumes and the agent's file.
- ``INTERNAL_CODES``: codes that never reach this screen.
"""

# What the operator does next. ``none``: nothing to do or only read; ``publisher``: only a new package fixes it.
REMEDIES = frozenset(
    {
        "retry",
        "prepare_again",
        "recovery",
        "rescue_console",
        "diagnostics",
        "prune",
        "repair_release",
        "restart_services",
        "agent_update",
        "sources",
        "publishers",
        "settings",
        "nodes",
        "upload_package",
        "publisher",
        "instance",
        "infrastructure",
        "none",
    }
)

_DEPENDENCIES = (
    "duplicate_locked_dependency",
    "invalid_requirements_lock",
    "invalid_wheel",
    "missing_core_dependencies",
    "missing_core_wheel",
    "unlocked_dependency",
    "wheel_filename_collision",
    "wheel_set_conflict",
)
_SUITE_PACKAGE = (
    "suite_identity_conflict",
    "suite_member_digest_mismatch",
    "suite_member_not_declared",
    "suite_member_set_mismatch",
    "suite_signature_invalid",
)

REMEDY_CODES = {
    # What the instance lacks (#1545, #1546): /platform/instance/ has the settings.
    "instance": frozenset(
        {
            "configuration_check_failed",
            "configuration_checks_failed",
            "deployment_checks_failed",
            "instance_requirements_unmet",
        }
    ),
    "retry": frozenset(
        {
            "agent_unavailable",
            "agent_busy",
            "deployment_busy",
            "deployment_lock_unavailable",
            "token_transport_unavailable",
            "catalogue_unavailable",
            "github_rate_limited",
            "source_index_missing",
            "not_primary",
            "cluster_busy",
            "primary_upgrading",
            "migration_in_progress",
            "stale_epoch",
            "repair_failed",
            "settings_conflict",
            "invalid_settings_revision",
            "rescue_not_on_this_node",
            "invalid_status_ticket",
            "too_many_forwarded_requests",
            "idempotency_conflict",
            "stale_execution",
            "plan_not_ready",
            "command_output_too_large",
            "instance_conflict",
            "invalid_instance_change",
            "unknown_instance_key",
            "instance_not_ready",
            "instance_key_rotating",
            "instance_revision_missing",
            "node_join_invalid",
            "node_join_selector_taken",
        }
    ),
    "prepare_again": frozenset(
        {
            "deployment_document_changed",
            "version_jump_forbidden",
            "unsupported_core_upgrade",
            "generation_changed",
            "migration_plan_changed",
            "stale_approval",
            "invalid_preview",
            "already_installed_or_wrong_action",
            "set_step_not_first",
            "set_unavailable",
            "release_inputs_missing",
            "repair_release_cluster",
            "repair_release_mismatch",
            "dependency_unsatisfied",
        }
    ),
    "recovery": frozenset(
        {
            "follower_cutover_failed",
            "rolling_node_failed",
            "recovery_or_operation_pending",
            "cluster_settled_elsewhere",
            "application_smoke_failed",
            "database_restore_required",
            "external_backup_required",
            "external_restore_incomplete",
            "new_writes_require_explicit_reconciliation",
            "recovery_migration_plan_changed",
            "backup_not_available",
            "backup_invalid",
            "backup_hash_conflict",
            "repair_release_unavailable",
        }
    ),
    "rescue_console": frozenset({"active_pointer_conflict", "rescue_code_limit", "previous_primary_holds_operation"}),
    "diagnostics": frozenset(
        {
            "database_check_failed",
            "backup_rehearsal_failed",
            "invalid_state",
            "active_release_missing",
            "invalid_agent_response",
            "agent_response_too_large",
        }
    ),
    "prune": frozenset({"insufficient_backup_space", "insufficient_disk_space"}),
    "repair_release": frozenset({"local_file_drift"}),
    "restart_services": frozenset({"worker_release_mismatch"}),
    "agent_update": frozenset(
        {
            "agent_update_required",
            "deployment_protocol_unsupported",
            "agent_build_failed",
            "agent_selfcheck_failed",
            "unknown_bundled_app",
        }
    ),
    "sources": frozenset(
        {
            "invalid_source",
            "source_id_reserved",
            "too_many_sources",
            "source_not_found",
            "github_token_missing",
            "github_token_rejected",
            "invalid_github_token",
            "token_transport_failed",
            "invalid_managed_sources",
            "catalogue_publisher_mismatch",
            "github_release_not_found",
            "unapproved_catalogue_url",
            "invalid_catalogue_source",
            "suite_package_unavailable",
        }
    ),
    "publishers": frozenset(
        {
            "invalid_publisher",
            "publisher_key_private",
            "publisher_key_not_ed25519",
            "invalid_publisher_key",
            "publisher_fingerprint_mismatch",
            "publisher_exists",
            "too_many_publishers",
            "publisher_not_found",
            "invalid_managed_publishers",
            "publisher_not_approved",
            "package_verification_failed",
        }
    ),
    "settings": frozenset(
        {
            "invalid_update_check_interval",
            "invalid_rehearsal_max_bytes",
            "invalid_auto_rollback",
            "invalid_backup_config",
            "external_backup_not_acknowledged",
            "invalid_recovery_path",
            "recovery_path_forbidden",
            "invalid_settings_file",
        }
    ),
    "nodes": frozenset(
        {
            "node_recently_seen",
            "handover_target_invalid",
            "handover_target_behind",
            "cannot_forget_primary",
            "no_primary",
            "primary_unreachable",
            "artifact_source_unreachable",
            "artifact_source_unknown",
            "out_of_pool",
            "follower_prepare_failed",
            "follower_drain_failed",
            "agent_versions_differ",
            "agent_protocol_unsupported",
            "agent_update_followers_timeout",
            "follower_release_mismatch",
            "follower_base_mismatch",
            "instance_key_mismatch",
            "instance_key_missing",
            "node_key_unreadable",
            "invalid_node_key",
            "sealed_value_unreadable",
            "instance_not_applied",
            "node_mode_single",
            "database_missing",
            "database_local",
            "database_without_tls",
            "database_ca_path",
            "cache_missing",
            "cache_not_redis",
            "cache_local",
            "cache_without_tls",
            "cache_ca_path",
            "files_local",
            "files_unwritable",
            "node_agents_old",
            "node_credential_missing",
            "agent_role_refused",
            "agent_role_privileges",
            "node_preparation_incomplete",
            "node_already_admitted",
            "node_join_running",
            "node_join_limit",
            "node_join_ended",
            "node_join_changed",
            "join_refused",
            "node_join_attempts",
            "node_join_silent",
            "node_join_taken",
            "node_join_package_invalid",
            "node_join_database_unreachable",
            "node_join_cache_unreachable",
            "node_join_files_unreachable",
            "node_join_files_local",
            "node_join_configuration_unreadable",
            "node_join_write_failed",
            "node_join_failed",
            "node_not_admitted",
            "node_join_state_unreadable",
            "instance_change_pending",
        }
    ),
    "upload_package": frozenset(
        {
            "stored_artifact_corrupted",
            "artifact_unavailable",
            "agent_update_digest_not_indexed",
            "invalid_upload_size",
            "unidentified_core_base",
        }
    ),
    "publisher": frozenset(
        {
            "release_without_agent",
            "deployment_document_invalid",
            "deployment_command_missing",
            "agent_target_unavailable",
            "agent_publisher_not_allowed",
            "release_environment_conflict",
            "github_asset_missing",
            "github_asset_url_rejected",
            "catalogue_artifact_path_rejected",
            "catalogue_artifact_hash_conflict",
            "catalogue_artifact_identity_conflict",
            "catalogue_download_too_large",
            "catalogue_redirect_rejected",
            "publisher_not_allowed_for_kind",
            "catalogue_artifact_digest_mismatch",
            "catalogue_artifact_off_origin",
            "catalogue_artifact_signature_conflict",
            "catalogue_release_not_unique",
            "catalogue_verification_failed",
            "catalogue_generation_content_changed",
            "component_identity_changed",
            "core_migration_history_modified",
            "migration_history_modified",
            "retained_schema_hash_conflict",
            "unsafe_release_archive",
            "plan_check_invalid",
            "bundled_map_unavailable",
            "target_runtime_incompatible",
            "locked_wheel_unavailable",
            "unsupported_app_upgrade",
            "set_unsatisfiable",
            "suite_member_dropped",
            "suite_member_missing",
            *_DEPENDENCIES,
            *_SUITE_PACKAGE,
        }
    ),
    "none": frozenset(
        {
            "agent_already_current",
            # The page of the configuration (#1528) already has the field and the button.
            "instance_ca_private_key",
            "instance_ca_unreadable",
            "instance_cache_unreachable",
            "instance_database_unreachable",
            "instance_key_required",
            "instance_not_replicated",
            "agent_downgrade_forbidden",
            "managed_sources_valid",
            "managed_publishers_valid",
            "release_intact",
            "plan_not_preparing",
            "preparation_cancelled",
            "setting_not_overridden",
            "cluster_not_configured",
            "node_not_found",
            "invalid_node_id",
            "rescue_ticket_unavailable",
            "agent_rollback_unavailable",
            "rolling_not_eligible",
            "not_found",
            "explicit_reinstall_required",
            "not_installed_use_install",
            "not_retained",
            "nothing_to_update",
            "plan_already_submitted",
            "operation_not_recoverable",
            "operation_superseded",
            "no_active_state_conflict",
            "downgrade_forbidden",
            "installed_dependents",
            "suite_member",
            "suite_member_kept",
            "suite_not_installed",
        }
    ),
}

# Reasons for what only the server fixes: one per kind of thing, so each code says which.
_CONFIG = "configuração do agente (agent.json ou variáveis do container): com ela errada o agente nem sobe"
_TRUST = "publicadores do núcleo e do agente: por decisão só o arquivo do agente os define"
_IMAGE = "ferramenta, imagem, volume ou permissão do sistema de arquivos: só um novo deploy os troca"
_PROJECT = "arquivos do projeto derivado no servidor, fora dos pacotes que o agente instala"
_DATABASE = "configuração do servidor PostgreSQL, fora do alcance do agente"
_EXTERNAL = "backup externo escolhido pelo operador: só a ferramenta dele restaura o banco"

INFRASTRUCTURE_ONLY = {
    # Configuration of the agent and of the container.
    "agent_not_configured": _CONFIG,
    "backup_database_identity_mismatch": _CONFIG,
    "deployment_not_initialized": _CONFIG,
    "follower_has_owner": _CONFIG,
    "insecure_status_listener": _CONFIG,
    "instance_configuration_unreadable": _CONFIG,
    "invalid_agent_config": _CONFIG,
    "invalid_agent_root": _CONFIG,
    "invalid_agent_token": _CONFIG,
    "invalid_backend": _CONFIG,
    "invalid_backup_environment_path": _CONFIG,
    "invalid_boolean_setting": _CONFIG,
    "invalid_bootstrap_path": _CONFIG,
    "invalid_bootstrap_value": _CONFIG,
    "invalid_catalogue_sources": _CONFIG,
    "invalid_cluster_config": _CONFIG,
    "invalid_cluster_node_id": _CONFIG,
    "invalid_cluster_role": _CONFIG,
    "invalid_config_path": _CONFIG,
    "invalid_database_host": _CONFIG,
    "invalid_drain_grace": _CONFIG,
    "invalid_drain_marker": _CONFIG,
    "invalid_environment_file": _CONFIG,
    "invalid_environment_key": _CONFIG,
    "invalid_environment_value": _CONFIG,
    "invalid_github_settings": _CONFIG,
    "invalid_health_url": _CONFIG,
    "invalid_numeric_setting": _CONFIG,
    "invalid_platform_publishers": _CONFIG,
    "invalid_project_path": _CONFIG,
    "invalid_rehearsal_configuration": _CONFIG,
    "invalid_service_control": _CONFIG,
    "invalid_smoke_token_path": _CONFIG,
    "invalid_socket_gid": _CONFIG,
    "invalid_tool_path": _CONFIG,
    "migration_secret_in_runtime": _CONFIG,
    "missing_agent_config": _CONFIG,
    "missing_bootstrap_variable": _CONFIG,
    "missing_coordination_credentials": _CONFIG,
    "missing_health_checks": _CONFIG,
    "missing_migration_credentials": _CONFIG,
    "missing_project_paths": _CONFIG,
    "missing_runtime_credentials": _CONFIG,
    "missing_service_control": _CONFIG,
    "platform_publishers_disabled": _CONFIG,
    "rehearsal_database_is_production": _CONFIG,
    "rehearsal_not_configured": _CONFIG,
    "service_control_not_configured": _CONFIG,
    "setting_not_editable": _CONFIG,
    "shared_database_credentials": _CONFIG,
    "socket_path_collision": _CONFIG,
    "storage_root_missing": _CONFIG,
    "unauthorized": _CONFIG,
    "unsupported_backend": _CONFIG,
    "unsupported_backup_database_option": _CONFIG,
    "unsupported_database": _CONFIG,
    # Trust.
    "invalid_agent_publishers": _TRUST,
    "missing_publishers": _TRUST,
    "publisher_id_reserved": _TRUST,
    # Image, volumes and file permissions.
    "agent_self_update_unavailable": _IMAGE,
    "agent_update_manual": _IMAGE,
    "backup_client_older_than_server": _IMAGE,
    "backup_tool_unavailable": _IMAGE,
    "cluster_storage_not_shared": _IMAGE,
    "insecure_private_file": _IMAGE,
    "insecure_storage_root": _IMAGE,
    # Files of the derived project.
    "dependency_version_conflict": _PROJECT,
    "local_app_not_preserved": _PROJECT,
    "local_app_outside_project": _PROJECT,
    "project_local_collision": _PROJECT,
    "project_local_removal": _PROJECT,
    "project_path_missing_or_link": _PROJECT,
    "project_symlink": _PROJECT,
    "recovery_path_symlink": _PROJECT,
    "release_path_is_symlink": _PROJECT,
    "unowned_app_path_collision": _PROJECT,
    "unsupported_file_type": _PROJECT,
    # The database server and the external backup.
    "restore_lock_capacity": _DATABASE,
    "restore_point_not_permitted": _DATABASE,
    "external_restore_required": _EXTERNAL,
}

# Reasons for codes that never reach this screen.
_REQUEST = "pedido que o web ou o console montam de valores já conferidos: só um defeito deles o produz"
_FIRST_START = "só na adoção ou na primeira partida, pela linha de comando ou pelo inicializador, antes da tela"
_CLI = "só na linha de comando do agente, que a tela não usa"
_CONSOLE = "só no console de resgate, que mostra a própria frase"
_CAUSE = "vira a causa de agent_selfcheck_failed, que a tela explica com a frase da causa"
_BUS = "só entre os agentes do cluster, pelo barramento; a tela vê o código do primário"

INTERNAL_CODES = {
    # Requests the web builds.
    "content_length_required": _REQUEST,
    "duplicate_component_or_missing_core": _REQUEST,
    "duplicate_or_invalid_components": _REQUEST,
    "incomplete_request": _REQUEST,
    "invalid_action_targets": _REQUEST,
    "invalid_agent_update_fields": _REQUEST,
    "invalid_catalogue_selection": _REQUEST,
    "invalid_content_type": _REQUEST,
    "invalid_control_path": _REQUEST,
    "invalid_digest": _REQUEST,
    "invalid_generation": _REQUEST,
    "invalid_json": _REQUEST,
    "invalid_prune_fields": _REQUEST,
    "invalid_recover_fields": _REQUEST,
    "invalid_recovery_action": _REQUEST,
    "invalid_rollout_mode": _REQUEST,
    "invalid_set_request": _REQUEST,
    "invalid_status_ticket_fields": _REQUEST,
    "invalid_submit_fields": _REQUEST,
    "invalid_suite_plan": _REQUEST,
    "invalid_uninstall_target": _REQUEST,
    "invalid_uuid": _REQUEST,
    "request_too_large": _REQUEST,
    "rolling_requires_cluster": _REQUEST,
    "unknown_fields": _REQUEST,
    "unsupported_transfer_encoding": _REQUEST,
    # First start and adoption.
    "adopt_retained_requires_existing_journal": _FIRST_START,
    "already_initialized": _FIRST_START,
    "cluster_first_start_timeout": _FIRST_START,
    "core_artifact_required": _FIRST_START,
    "core_fork_or_unknown_base": _FIRST_START,
    "duplicate_initial_component": _FIRST_START,
    "initial_active_pointer_conflict": _FIRST_START,
    "initial_app_artifact_conflict": _FIRST_START,
    "initial_app_artifact_required": _FIRST_START,
    "initial_app_local_drift": _FIRST_START,
    "initial_local_app_missing": _FIRST_START,
    "initial_local_app_outside_project": _FIRST_START,
    "initial_release_unavailable": _FIRST_START,
    "initial_release_version_conflict": _FIRST_START,
    "invalid_component_state": _FIRST_START,
    "invalid_initial_inventory": _FIRST_START,
    "release_package_required": _FIRST_START,
    "release_target_unavailable": _FIRST_START,
    # The agent's command line.
    "agent_already_running": _CLI,
    "agent_running": _CLI,
    # The rescue console.
    "acknowledge_required": _CONSOLE,
    "agent_update_not_offered": _CONSOLE,
    "invalid_rescue_event": _CONSOLE,
    "invalid_rescue_request": _CONSOLE,
    "invalid_rescue_session": _CONSOLE,
    # Causes of another code.
    "selfcheck_active_unreadable": _CAUSE,
    "selfcheck_socket_failed": _CAUSE,
    # Between agents.
    "invalid_artifact": _BUS,
    "invalid_forward": _BUS,
}


def remedy_of(code):
    """The remedy code of an error code, or None for a code without one."""
    if code in INFRASTRUCTURE_ONLY:
        return "infrastructure"
    return next((remedy for remedy, codes in REMEDY_CODES.items() if code in codes), None)
