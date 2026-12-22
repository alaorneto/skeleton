"""What the rescue console says of a pending operation (#1493): one sentence, the way out and why.

Pure functions over the operation and its plan record, as the journal keeps them: no request, no
command, no database. The stages stay the only source: a moment the journal does not have is left
out of the sentence, never guessed. The agent does not know the instance's time zone, so every
hour says it is UTC.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .types import JSON

# Where the operation was after each stage it had reached, in the order it goes through them.
_PLACES = (
    ("cluster_preparing", "na preparação dos nós"),
    ("maintenance_entering", "ao colocar o site em manutenção"),
    ("drained", "no backup do banco"),
    ("backup_ready", "nas mudanças do banco"),
    ("migration_started", "nas mudanças do banco"),
    ("migrated", "na conferência antes da troca"),
    ("runtime_checked", "na troca da versão"),
    ("rolling_started", "na troca dos nós"),
    ("cutover_started", "na troca da versão"),
    ("release_switched", "na troca da versão"),
    ("workers_started", "na conferência da versão nova"),
    ("health_verified", "ao liberar o site"),
    ("committed", "ao liberar o site"),
    ("traffic_release_started", "ao liberar o site"),
)
_ENDS = ("failed", "interrupted", "auto_rollback_started")
STAGES = {
    "approved": "Aprovada",
    "cluster_preparing": "Preparação dos nós",
    "maintenance_entering": "Site em manutenção",
    "drained": "Serviços parados",
    "backup_ready": "Backup do banco pronto",
    "migration_started": "Mudanças no banco começaram",
    "migrated": "Mudanças no banco aplicadas",
    "runtime_checked": "Conferência antes da troca",
    "rolling_started": "Troca nó a nó",
    "cutover_started": "Troca da versão começou",
    "release_switched": "Versão trocada",
    "workers_started": "Serviços iniciados",
    "health_verified": "Versão nova conferida",
    "committed": "Mudança confirmada",
    "traffic_release_started": "Site liberado",
    "ready": "Concluída",
    "failed": "Falha",
    "interrupted": "Interrompida",
    "auto_rollback_started": "Volta automática começou",
    "auto_rollback_failed": "Volta automática não terminou",
    "operator_completion": "Conclusão pedida",
    "restore_started": "Restauração do backup começou",
    "recovery_failed": "Recuperação não terminou",
    "restored": "Backup restaurado",
    "aborted": "Versão anterior de volta",
}
# Why the automatic rule names no way back (``recovery.way_back``), for who has to choose.
UNDECIDED = {
    "traffic_released": (
        "O site já tinha voltado a receber dados depois da troca. Voltar à versão anterior perde o que foi "
        "gravado desde então; concluir a atualização mantém tudo. A escolha é sua."
    ),
    "committed": (
        "A troca já tinha sido confirmada, e o site pode ter recebido dados. Voltar à versão anterior perde o "
        "que tiver sido gravado; concluir a atualização mantém tudo. A escolha é sua."
    ),
    "nothing_stopped": "A operação parou antes de tirar o site do ar. Reinicie o agente e confira de novo.",
    "external_backup": (
        "O backup desta instalação é o contínuo da infraestrutura. Restaure o banco por ela, no ponto de "
        "restauração desta operação, e depois volte à versão anterior."
    ),
    "no_backup": "O banco já mudou e esta operação não tem backup do agente. Corrija a causa e conclua a atualização.",
    "migration_in_progress": "As mudanças no banco ainda estão em andamento. Aguarde e recarregue a página.",
    "settled_elsewhere": "Outro nó do cluster já resolveu esta operação. Recarregue a página em instantes.",
}


def moment(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def clock(value: Any, *, bare: bool = False) -> str:
    """``às 09:37 (UTC)``, with the day when it is another one; empty when there is no moment.

    ``bare`` leaves the prepositions out, for "desde 09:31 (UTC)".
    """
    parsed = value if isinstance(value, datetime) else moment(value)
    if parsed is None:
        return ""
    today = parsed.date() == datetime.now(UTC).date()
    if bare:
        return f"{'' if today else f'{parsed:%d/%m/%Y} '}{parsed:%H:%M} (UTC)"
    return f"{'' if today else f'em {parsed:%d/%m/%Y} '}às {parsed:%H:%M} (UTC)"


def stages(operation: JSON) -> list[tuple[str, Any]]:
    """``[(stage, at)]`` of the journal, the oldest first; a malformed event is skipped."""
    return [
        (event["stage"], event.get("at"))
        for event in operation.get("events") or []
        if isinstance(event, dict) and isinstance(event.get("stage"), str)
    ]


def at(operation: JSON, *names: str) -> Any:
    """The first moment one of these stages was recorded, or None."""
    return next((when for stage, when in stages(operation) if stage in names), None)


def _core(record: JSON | None, key: str) -> str:
    inventory = (record or {}).get(key)
    core = inventory.get("core") if isinstance(inventory, dict) else None
    version = core.get("version") if isinstance(core, dict) else None
    return version if isinstance(version, str) else ""


def versions(operation: JSON, record: JSON | None) -> tuple[str, str]:
    """``(previous, target)`` of the core in a core update; empty for any other operation."""
    if operation.get("action") != "core_update":
        return "", ""
    return _core(record, "previous_inventory"), _core(record, "inventory")


def subject(operation: JSON, record: JSON | None) -> str:
    target = versions(operation, record)[1]
    if target:
        return f"A atualização para {target}"
    return {
        "core_update": "A atualização do núcleo",
        "update": "A atualização dos aplicativos",
        "install": "A instalação do aplicativo",
        "uninstall": "A retirada do código do aplicativo",
        "reinstall": "A reinstalação do aplicativo",
        "cluster_restart": "A reinicialização dos nós",
    }.get(str(operation.get("action")), "A operação")


def where(operation: JSON) -> str:
    """Where the operation stopped (or is), after the last stage of its first attempt."""
    reached = []
    for stage, _when in stages(operation):
        if stage in _ENDS:
            break
        reached.append(stage)
    if not reached:
        return ""
    place = next((text for stage, text in reversed(_PLACES) if stage in reached), "na conferência inicial")
    if place == "nas mudanças do banco" and not (operation.get("plan") or {}).get("migrations"):
        return "nas mudanças do banco" if "migration_started" in reached else "na conferência antes da troca"
    return place


def without_new_data(operation: JSON) -> bool:
    """Nothing was written since the site stopped: the gate stayed closed and nothing was committed."""
    return not operation.get("traffic_released") and all(stage != "committed" for stage, _at in stages(operation))


def sentence(operation: JSON, record: JSON | None, *, untouched: bool) -> str:
    """What happened, in one paragraph: what stopped, when, where, the database, the way back, the data."""
    seen = {stage for stage, _when in stages(operation)}
    name, place = subject(operation, record), where(operation)
    if operation.get("state") in ("queued", "running"):
        return f"{name} está em andamento{', ' + place if place else ''}."
    end = next((stage for stage, _when in stages(operation) if stage in _ENDS), "failed")
    first = f"{name} {'foi interrompida' if end == 'interrupted' else 'falhou'}"
    when = clock(at(operation, *_ENDS))
    if when:
        first += f" {when}"
    if place:
        first += f", {place}"
    if "migrated" in seen:
        first += ", depois de mudar o banco"
    elif "migration_started" in seen:
        first += ", e o banco ficou como estava" if untouched else ", depois de começar a mudar o banco"
    elif "maintenance_entering" in seen:
        first += ", antes de mudar o banco"
    text = [first + "."]
    if "auto_rollback_failed" in seen:
        text.append("A volta automática não terminou.")
    if "recovery_failed" in seen:
        text.append("A última tentativa de recuperação também não terminou.")
    if operation.get("traffic_released"):
        text.append("O site já tinha voltado a receber dados.")
    elif "maintenance_entering" not in seen:
        text.append("Ela não tinha tirado o site do ar.")
    elif without_new_data(operation):
        text.append("O site não recebeu dados desde então.")
    return " ".join(text)


def recommendation(name: str, operation: JSON | None, record: JSON | None) -> tuple[str, str]:
    """``(title, why)`` of the recommended action."""
    previous = versions(operation, record)[0] if operation else ""
    back = f"voltar para {previous}" if previous else "voltar à versão anterior"
    if name == "restore" and operation is not None:
        when = clock(at(operation, "backup_ready"))
        made = f"Usa o backup feito {when}, com o site já parado." if when else "Usa o backup feito com o site parado."
        return f"Restaurar o backup e {back}", f"{made} Pode levar alguns minutos, e nenhum dado se perde."
    if name == "abort":
        return (
            f"{back[0].upper()}{back[1:]} sem restaurar o backup",
            "O banco não mudou: a versão anterior volta como estava, e nenhum dado se perde.",
        )
    if name == "repoint":
        return (
            "Repor o release registrado como ativo",
            "O release em uso é outro. O agente aponta os serviços de volta, reinicia-os e confere a saúde.",
        )
    return (
        "Conferir de novo o release ativo",
        "Compara o que está em uso com o registro do agente. Se conferem, a manutenção termina; nada mais muda.",
    )


LIFTED = "O site sai da manutenção quando o agente conferir que está tudo certo"


def consequences(name: str, operation: JSON | None, record: JSON | None, agent: str = "") -> list[str]:
    """What changes with an action, one line each; ``agent`` is the version it leaves the agent at."""
    previous, target = versions(operation, record) if operation else ("", "")
    back = f"O núcleo volta para a versão {previous}" if previous else "O código volta ao que estava antes da operação"
    if name == "restore" and operation is not None:
        when = clock(at(operation, "backup_ready"))
        return [
            f"O banco volta ao backup feito {when}" if when else "O banco volta ao backup da operação",
            back,
            LIFTED,
        ]
    if name == "abort":
        return ["O banco fica como está, sem restaurar o backup", back, LIFTED]
    if name == "complete":
        final = f" e termina na versão {target}" if target else " e vai até o fim"
        return [f"A operação continua de onde parou{final}", "O banco recebe as mudanças que faltam", LIFTED]
    if name == "recheck":
        return [
            "Nada muda na instalação: o agente só compara o que está em uso com o registro",
            "Se conferem, o site sai da manutenção",
        ]
    if name == "repoint":
        return ["Os serviços reiniciam no release registrado como ativo", LIFTED]
    changed = f"O agente passa para a versão {agent}" if agent else "O agente muda de versão"
    if name == "agent_rollback":
        changed = f"O agente volta para a versão {agent}" if agent else "O agente volta à versão anterior"
    lines = [] if name == "agent_restart" else [changed]
    return [*lines, "Só o agente reinicia; o site e o banco ficam como estão"]
