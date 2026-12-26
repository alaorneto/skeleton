"""Write catalog keys to the instance SQLite, validated and with secrets encrypted.

Shared by ``manage.py instance set``, the first-access setup (#146) and
``/platform/instance/`` (#147). The change log records the key, the action and the source,
never the value.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import crypto
from .resolve import instance_paths, is_cluster, is_replicated
from .schema import SettingSpec, spec_for
from .store import InstanceStore


class InstanceClusterMode(RuntimeError):
    """In cluster mode (#673) the configuration comes from the environment: nothing writes it here."""

    code = "instance_cluster_mode"

    def __init__(self) -> None:
        super().__init__(
            "instance_cluster_mode: no modo cluster a configuração vem do ambiente, igual em todos os nós; "
            "mude o arquivo de ambiente (ou o cofre de segredos) e reinicie os nós."
        )


def refuse_in_cluster(environment: Mapping[str, str] | None = None) -> None:
    if is_cluster(environment):
        raise InstanceClusterMode


def open_store(base_dir: Path, environment: Mapping[str, str] | None = None) -> tuple[InstanceStore, Path]:
    database, key = instance_paths(base_dir, os.environ if environment is None else environment)
    return InstanceStore(database), key


class InstanceReplicatedSetup(RuntimeError):
    """In ``replicated`` (#1528) the setup already ran on the first node: no token opens it again."""

    code = "instance_replicated"

    def __init__(self) -> None:
        super().__init__("instance_replicated: com vários nós o setup já foi feito no primeiro; inclua o nó pela tela.")


def write_replicated(
    base_dir: Path, raw: Mapping[str, str | None], *, source: str, expected_revision: int | None = None
) -> dict[str, int]:
    """Save changes of a ``replicated`` instance (#1528) as one new revision; None clears a key.

    Validated and encrypted here, with this node's master key, and handed to the agent, which gives it to
    the primary. Nothing changes in this node's file until ``cluster restart`` applies the revision.
    """
    _, key_path = open_store(base_dir)
    changes: dict[str, str | None] = {}
    for name, value in raw.items():
        spec = spec_for(name)
        if value is None:
            changes[spec.key] = None
            continue
        cleaned = spec.clean(value)
        changes[spec.key] = crypto.encrypt(crypto.load_key(key_path), cleaned) if spec.secret else cleaned
    client = agent_client()
    if expected_revision is None:
        expected_revision = client.instance_config()["revision"]
    result: dict[str, int] = client.set_instance_config(changes, expected_revision=expected_revision, actor_id=source)
    return result


def agent_client() -> Any:
    """The agent of this node, from the variables of the container: the settings may not be the runtime's."""
    from skeleton_protocol.client import AgentClient

    return AgentClient(os.environ.get("SKELETON_AGENT_SOCKET", ""), os.environ.get("SKELETON_AGENT_TOKEN_FILE", ""))


class KeyringExists(ValueError):
    """The keyring already has a key: a generated one would leave what it ciphered unreadable (#1544)."""

    def __init__(self) -> None:
        super().__init__(
            "Já existe uma chave gravada. Trocá-la por outra tornaria ilegível o que ela cifrou; para girar a chave, "
            "informe a nova seguida da atual, separadas por vírgula."
        )


def generate_keyring(base_dir: Path, key: str, *, source: str, expected_revision: int | None = None) -> SettingSpec:
    """Create the Fernet key of an empty keyring (#1544); one that has a key is never touched.

    The setup generates every keyring, but a keyring born in a later release is empty in an instance
    that already existed. The key is written encrypted and never returned, shown nor logged. The refusal
    is decided inside the write, so of two requests at once only one creates the key.
    """
    from cryptography.fernet import Fernet

    refuse_in_cluster()
    spec = spec_for(key)
    if not spec.keyring:
        raise ValueError("Esta configuração não é um chaveiro: informe o valor.")
    if spec.env in os.environ:
        raise ValueError("Esta chave vem do ambiente e não pode ser gerada aqui.")
    generated = Fernet.generate_key().decode()
    if is_replicated():
        # The revision settles two writes at once: the second one is refused by the agent.
        state = agent_client().instance_config()
        if spec.key in state["settings"]:
            raise KeyringExists
        revision = state["revision"] if expected_revision is None else expected_revision
        write_replicated(base_dir, {spec.key: generated}, source=source, expected_revision=revision)
        return spec
    if not _put(base_dir, spec, generated, source=source, only_new=True):
        raise KeyringExists
    return spec


def write_setting(
    base_dir: Path, key: str, raw: str, *, source: str, expected_revision: int | None = None
) -> SettingSpec:
    """Validate ``raw`` with the catalog and store it; a secret is encrypted with the master key."""
    refuse_in_cluster()
    spec = spec_for(key)
    if is_replicated():
        write_replicated(base_dir, {spec.key: raw}, source=source, expected_revision=expected_revision)
        return spec
    _put(base_dir, spec, raw, source=source)
    return spec


def _put(base_dir: Path, spec: SettingSpec, raw: str, *, source: str, only_new: bool = False) -> bool:
    value = spec.clean(raw)
    store, key_path = open_store(base_dir)
    if spec.secret:
        if not key_path.is_file() and any(secret for _, secret in store.settings().values()):
            raise crypto.MasterKeyMissing(
                f"Chave mestra ausente em {key_path} e há segredos gravados com ela: restaure o arquivo de backup "
                "antes de gravar outro segredo."
            )
        value = crypto.encrypt(crypto.load_key(key_path, create=True), value)
    return store.put(spec.key, value, secret=spec.secret, source=source, only_new=only_new)


def _quoted(name: str, value: str) -> str:
    """``NAME="value"`` read the same by Compose ``env_file`` and by the shell."""
    if any(mark in value for mark in ("\n", "\r", "\x00")):
        raise ValueError(f"export_value_multiline: {name} tem quebra de linha e não cabe num arquivo de ambiente.")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'{name}="{escaped}"'


def export_environment(base_dir: Path, output: Path, *, source: str) -> list[str]:
    """Write every effective catalog value (secrets decrypted) to a new 0600 file (#673).

    For moving a standalone instance to cluster mode: the file goes to the secret store and becomes
    the ``env_file`` of every node. Only in standalone mode, never over an existing file, never to
    the terminal. The change log records the export without any value.
    """
    from .resolve import LayeredEnviron, resolve_instance_settings

    refuse_in_cluster()
    store, key_path = open_store(base_dir)
    layered = LayeredEnviron(os.environ, store.settings(), key_path)
    lines, names = ["# Configuração da instância exportada por manage.py instance export-env (#673)."], []
    for item in resolve_instance_settings(base_dir):
        if item.origin == "default":
            continue
        lines.append(_quoted(item.env, layered[item.env]))
        names.append(item.key)
    try:
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError(f"export_target_exists: {output} já existe; escolha outro arquivo.") from None
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    if store.exists():
        store.log_change("*", "export-env", source)
    return names


REQUIRED_KEY_MESSAGE = "Esta chave é obrigatória para a instância iniciar: grave um novo valor em vez de removê-la."


def can_clear(spec: SettingSpec, environment: Mapping[str, str] | None = None) -> bool:
    """A required key may leave the store only while the environment supplies it (#267).

    Without it the next start falls into setup mode, whose pages answer 404 once the setup
    is complete: the whole site would be unreachable until someone edits the host.
    """
    environment = os.environ if environment is None else environment
    return not spec.required_for_setup or spec.env in environment


def clear_setting(
    base_dir: Path, key: str, *, source: str, allow_required: bool = False, expected_revision: int | None = None
) -> bool:
    refuse_in_cluster()
    spec = spec_for(key)
    if is_replicated():
        # A required key never leaves the configuration of every node: the agent refuses it too.
        if spec.required_for_setup:
            raise ValueError(REQUIRED_KEY_MESSAGE)
        write_replicated(base_dir, {spec.key: None}, source=source, expected_revision=expected_revision)
        return True
    if not allow_required and not can_clear(spec):
        raise ValueError(REQUIRED_KEY_MESSAGE)
    store, _ = open_store(base_dir)
    return store.delete(spec.key, source=source)
