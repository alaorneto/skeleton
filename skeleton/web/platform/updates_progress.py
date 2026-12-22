"""What the pages of one update say (#1492): its title, its steps and where the site stands.

Pure functions over the plan and the agent's answer kept in ``DeploymentOperation.result``: no
request and no agent call. The agent reports the stages it went through in ``steps`` (stage and
moment only); an agent from before #1492 sends only the current one, and the page then shows the
steps without their times.
"""

from datetime import datetime

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy, ngettext

from .updates_common import ACTIVE_STATES, CORE_COMPONENT, describe_plan
from .updates_text import _text

# How each page names a plan, by operation: the plan under review, running, done, failed and undone.
_TITLES = {
    "core_update": {
        "ready": gettext_lazy("Atualizar o núcleo para %(target)s"),
        "review": gettext_lazy("Conferir a atualização para %(target)s"),
        "approve": gettext_lazy("Aprovar a atualização para %(target)s"),
        "stale": gettext_lazy("O plano da atualização para %(target)s venceu"),
        "running": gettext_lazy("Atualizando para %(target)s"),
        "done": gettext_lazy("Núcleo atualizado para %(target)s"),
        "failed": gettext_lazy("A atualização para %(target)s falhou"),
        "undone": gettext_lazy("A atualização para %(target)s foi desfeita"),
        "closed": gettext_lazy("Plano da atualização para %(target)s"),
        "log": gettext_lazy("Log da atualização para %(target)s"),
    },
    "update": {
        "ready": gettext_lazy("Atualizar %(target)s"),
        "review": gettext_lazy("Conferir a atualização de %(target)s"),
        "approve": gettext_lazy("Aprovar a atualização de %(target)s"),
        "stale": gettext_lazy("O plano da atualização de %(target)s venceu"),
        "running": gettext_lazy("Atualizando %(target)s"),
        "done": gettext_lazy("Atualização concluída: %(target)s"),
        "failed": gettext_lazy("A atualização de %(target)s falhou"),
        "undone": gettext_lazy("A atualização de %(target)s foi desfeita"),
        "closed": gettext_lazy("Plano da atualização de %(target)s"),
        "log": gettext_lazy("Log da atualização de %(target)s"),
    },
    "install": {
        "ready": gettext_lazy("Instalar %(target)s"),
        "review": gettext_lazy("Conferir a instalação de %(target)s"),
        "approve": gettext_lazy("Aprovar a instalação de %(target)s"),
        "stale": gettext_lazy("O plano da instalação de %(target)s venceu"),
        "running": gettext_lazy("Instalando %(target)s"),
        "done": gettext_lazy("Instalação concluída: %(target)s"),
        "failed": gettext_lazy("A instalação de %(target)s falhou"),
        "undone": gettext_lazy("A instalação de %(target)s foi desfeita"),
        "closed": gettext_lazy("Plano da instalação de %(target)s"),
        "log": gettext_lazy("Log da instalação de %(target)s"),
    },
    "uninstall": {
        "ready": gettext_lazy("Retirar o código de %(target)s"),
        "review": gettext_lazy("Conferir a retirada do código de %(target)s"),
        "approve": gettext_lazy("Aprovar a retirada do código de %(target)s"),
        "stale": gettext_lazy("O plano da retirada do código de %(target)s venceu"),
        "running": gettext_lazy("Retirando o código de %(target)s"),
        "done": gettext_lazy("Código retirado: %(target)s"),
        "failed": gettext_lazy("A retirada do código de %(target)s falhou"),
        "undone": gettext_lazy("A retirada do código de %(target)s foi desfeita"),
        "closed": gettext_lazy("Plano da retirada do código de %(target)s"),
        "log": gettext_lazy("Log da retirada do código de %(target)s"),
    },
    "reinstall": {
        "ready": gettext_lazy("Reinstalar %(target)s"),
        "review": gettext_lazy("Conferir a reinstalação de %(target)s"),
        "approve": gettext_lazy("Aprovar a reinstalação de %(target)s"),
        "stale": gettext_lazy("O plano da reinstalação de %(target)s venceu"),
        "running": gettext_lazy("Reinstalando %(target)s"),
        "done": gettext_lazy("Reinstalação concluída: %(target)s"),
        "failed": gettext_lazy("A reinstalação de %(target)s falhou"),
        "undone": gettext_lazy("A reinstalação de %(target)s foi desfeita"),
        "closed": gettext_lazy("Plano da reinstalação de %(target)s"),
        "log": gettext_lazy("Log da reinstalação de %(target)s"),
    },
}
# Without a plan to name (still preparing, or an answer the page cannot read).
_UNNAMED = {
    "ready": gettext_lazy("Uma atualização"),
    "review": gettext_lazy("Conferir a atualização"),
    "approve": gettext_lazy("Aprovar a atualização"),
    "stale": gettext_lazy("O plano venceu"),
    "running": gettext_lazy("Atualização em andamento"),
    "done": gettext_lazy("Atualização concluída"),
    "failed": gettext_lazy("A atualização falhou"),
    "undone": gettext_lazy("A atualização foi desfeita"),
    "closed": gettext_lazy("Plano de atualização"),
    "log": gettext_lazy("Log da atualização"),
}


def plan_title(plan, kind, names=None):
    """The title of a page of one plan: "Conferir a atualização para 0.29.0" (``kind`` of ``_UNNAMED``)."""
    plan = plan if isinstance(plan, dict) else {}
    action = plan.get("action")
    if action == "core_update":
        target = core_target(plan)
    else:
        target = describe_plan(plan, names)
    if action not in _TITLES or not target:
        return str(_UNNAMED[kind])
    return _TITLES[action][kind] % {"target": target}


def core_target(plan):
    """The version of the core a plan leaves installed, or ``None``."""
    for component in plan.get("components") or () if isinstance(plan, dict) else ():
        if isinstance(component, dict) and component.get("component_id") == CORE_COMPONENT:
            return _text(component.get("version"), 64)
    return None


def outcome(row):
    """Where an operation stands: ``preview``, ``running``, ``done``, ``failed`` or ``undone``.

    An operation the agent took back keeps the error that caused it: it failed. One an operator took
    back, without an error, was undone.
    """
    if row.state == "preview":
        return "preview"
    if row.state in ("failed", "interrupted"):
        return "failed"
    if row.state in ACTIVE_STATES:
        return "running"
    if row.state in ("restored", "cancelled"):
        return "failed" if row.error_code else "undone"
    return "done"


def ready_plan_card(row, *, core_version, installed, names=None):
    """The first card of an area while a plan waits for approval (#1492): what it does and what it costs.

    ``installed`` is ``{component id: version}`` as the database knows it: no agent call.
    """
    plan = row.plan if isinstance(row.plan, dict) else {}
    title, target = plan_title(plan, "ready", names), core_target(plan)
    if plan.get("action") == "core_update" and target and core_version and core_version != target:
        title = gettext("Atualizar o núcleo de %(current)s para %(target)s") % {
            "current": core_version,
            "target": target,
        }
    parts = [
        gettext("Preparado em %(moment)s.") % {"moment": date_format(timezone.localtime(row.created_at), "d/m/Y H:i")}
    ]
    if plan.get("rollout_mode") == "rolling":
        parts.append(gettext("Num cluster, o site continua no ar durante a troca."))
    elif plan.get("backup_required", True) is not False:
        parts.append(gettext("O site fica alguns minutos em manutenção, com backup antes."))
    else:
        parts.append(gettext("O site fica alguns minutos em manutenção."))
    chips = []
    if plan.get("action") == "core_update":
        for component in plan.get("components") or ():
            component_id = component.get("component_id") if isinstance(component, dict) else None
            version = _text(component.get("version"), 64) if component_id else None
            if version and installed.get(component_id) not in (None, version) and component_id != CORE_COMPONENT:
                name = (names or {}).get(component_id) or component_id
                chips.append(
                    {
                        "code": "running",
                        "text": gettext("%(name)s %(version)s vai junto") % {"name": name, "version": version},
                    }
                )
    return {
        "label": gettext("Plano pronto"),
        "title": title,
        "body": " ".join(parts),
        "chips": chips[:MAX_CHIPS],
        "operation": row,
    }


def new_version_card(card, core_version):
    """The first card when a newer core can be reached and no plan waits (#1492), or ``None``."""
    if not card or not card.get("steps"):
        return None
    version = card["steps"][0]["version"]
    text = gettext("A conferência leva alguns instantes e não toca no site.")
    if core_version:
        text = gettext("Você está na %(version)s.") % {"version": core_version} + " " + text
    return {
        "label": gettext("Versão nova"),
        "title": gettext("O núcleo %(version)s está disponível") % {"version": version},
        "body": text,
        "chips": [],
    }


# Each step the person sees and the agent's stage that ends it. A step in progress began when the
# one before it ended.
_WINDOW = (
    ("maintenance", gettext_lazy("Site em manutenção"), "drained"),
    ("backup", gettext_lazy("Backup do banco"), "backup_ready"),
    ("database", gettext_lazy("Mudanças no banco"), "migrated"),
    ("checks", gettext_lazy("Conferência antes da troca"), "runtime_checked"),
    ("switch", gettext_lazy("Troca da versão"), "workers_started"),
    ("health", gettext_lazy("Conferência da versão nova"), "health_verified"),
    ("traffic", gettext_lazy("Site no ar de novo"), "ready"),
)
_ROLLING = (
    ("nodes", gettext_lazy("Preparação dos nós"), "runtime_checked"),
    ("rolling", gettext_lazy("Troca nó a nó, com o site no ar"), "health_verified"),
    ("traffic", gettext_lazy("Conferência final"), "ready"),
)
# The order in which the agent goes through its stages, for an agent that only tells the current one.
_WINDOW_ORDER = (
    "cluster_preparing",
    "maintenance_entering",
    "drained",
    "backup_ready",
    "migration_started",
    "migrated",
    "runtime_checked",
    "cutover_started",
    "release_switched",
    "workers_started",
    "health_verified",
    "committed",
    "traffic_release_started",
    "ready",
)
_ROLLING_ORDER = (
    "cluster_preparing",
    "runtime_checked",
    "rolling_started",
    "release_switched",
    "health_verified",
    "committed",
    "ready",
)
_NOW = {
    "nodes": gettext_lazy("Preparando os nós"),
    "rolling": gettext_lazy("Trocando nó a nó, com o site no ar"),
    "maintenance": gettext_lazy("Colocando o site em manutenção"),
    "backup": gettext_lazy("Fazendo o backup do banco"),
    "database": gettext_lazy("Aplicando as mudanças no banco"),
    "checks": gettext_lazy("Conferindo a versão nova"),
    "switch": gettext_lazy("Trocando a versão"),
    "health": gettext_lazy("Conferindo a versão nova"),
    "traffic": gettext_lazy("Liberando o site"),
}
_STOPPED = {
    "start": gettext_lazy("A operação parou na conferência inicial, antes de mudar qualquer coisa."),
    "nodes": gettext_lazy("A operação parou na preparação dos nós."),
    "rolling": gettext_lazy("A operação parou na troca dos nós."),
    "maintenance": gettext_lazy("A operação parou ao colocar o site em manutenção."),
    "backup": gettext_lazy("A operação parou no backup do banco."),
    "database": gettext_lazy("A operação parou nas mudanças do banco."),
    "checks": gettext_lazy("A operação parou na conferência antes da troca."),
    "switch": gettext_lazy("A operação parou na troca da versão."),
    "health": gettext_lazy("A operação parou na conferência da versão nova."),
    "traffic": gettext_lazy("A operação parou ao liberar o site."),
}
_BACK = ("restored", "aborted")
MAX_STAGES = 200
MAX_CHIPS = 6


def _moment(value):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if timezone.is_aware(moment) else None


def reported_stages(row):
    """``[(stage, moment or None)]`` as the agent told them, the oldest first; ``[]`` when it did not.

    ``steps`` comes from the agent's answer; ``events`` is the same trail in the journal that
    ``sync_deployment_state`` mirrors. Only the stage and the moment are read of either.
    """
    result = row.result if isinstance(row.result, dict) else {}
    raw = result.get("steps") if isinstance(result.get("steps"), list) else result.get("events")
    stages = []
    for item in (raw if isinstance(raw, list) else [])[-MAX_STAGES:]:
        if isinstance(item, dict) and _text(item.get("stage"), 64):
            stages.append((item["stage"], _moment(item.get("at"))))
    return stages


def _seen(row):
    """``({stage: last moment}, rolling, reported)``: what the operation went through."""
    stages = reported_stages(row)
    if stages:
        seen = dict(stages)
        rolling = "rolling_started" in seen or (
            (row.plan or {}).get("rollout_mode") == "rolling" and "maintenance_entering" not in seen
        )
        return seen, rolling, True
    # Only the current stage: every one before it is behind, without a moment.
    rolling = (row.plan or {}).get("rollout_mode") == "rolling" and row.stage != "maintenance_entering"
    order = _ROLLING_ORDER if rolling and row.stage in _ROLLING_ORDER else _WINDOW_ORDER
    rolling = order is _ROLLING_ORDER
    stage = "ready" if row.state == "succeeded" else row.stage
    seen = dict.fromkeys(order[: order.index(stage) + 1]) if stage in order else {}
    return seen, rolling, False


def operation_steps(row):
    """``[{key, label, state, at}]`` of an operation; ``state``: ``done``, ``running``, ``failed`` or ``waiting``.

    ``[]`` when the agent has not said anything to list: before it starts, or a failure told by an
    agent from before #1492, whose answer no longer says where it stopped.
    """
    seen, rolling, reported = _seen(row)
    where = outcome(row)
    failed = where in ("failed", "undone")
    if failed and not reported:
        return []
    steps = _ROLLING if rolling else _WINDOW
    if not rolling and not (row.plan or {}).get("migrations"):
        steps = tuple(step for step in steps if step[0] != "database")
    if not rolling and "cluster_preparing" in seen:
        steps = (("nodes", gettext_lazy("Preparação dos nós"), "maintenance_entering"), *steps)
    if failed and not {"maintenance_entering", "cluster_preparing"} & set(seen):
        return [
            {
                "key": "start",
                "label": gettext("Conferência inicial"),
                "state": "failed",
                "at": seen.get("failed") or seen.get("interrupted"),
            }
        ]
    order = _ROLLING_ORDER if rolling else _WINDOW_ORDER
    # A release names the stages of its own commands: a later stage also proves an earlier one.
    reached = max((order.index(stage) for stage in seen if stage in order), default=-1)
    rows, stopped = [], reached < 0  # Approved and not started: every step still waits.
    for key, label, stage in steps:
        done = order.index(stage) <= reached
        if stopped and failed:
            break  # What was never reached is not pending: the operation is over.
        state = "done" if done else "waiting" if stopped else "failed" if failed else "running"
        at = seen.get(stage)
        if key == "maintenance":
            at = seen.get("maintenance_entering") or at  # When the site left, not when it was still.
        if state == "failed":
            at = seen.get("failed") or seen.get("interrupted")
        rows.append({"key": key, "label": str(label), "state": state, "at": at})
        stopped = stopped or not done
    if failed:
        back = next((name for name in _BACK if name in seen), None)
        problem = next((name for name in ("auto_rollback_failed", "recovery_failed") if name in seen), None)
        if back or problem or "auto_rollback_started" in seen or "restore_started" in seen:
            rows.append(
                {
                    "key": "back",
                    "label": gettext("Volta para a versão anterior"),
                    "state": "done" if back else "failed" if problem else "running",
                    "at": seen.get(back or problem or "auto_rollback_started"),
                }
            )
        if back and "maintenance_entering" in seen:
            rows.append(
                {"key": "back_online", "label": gettext("Site no ar de novo"), "state": "done", "at": seen[back]}
            )
    return rows


def operation_facts(row):
    """The moments the page cites: approval, backup and the site back; ``None`` when the agent did not say."""
    seen, _rolling, _reported = _seen(row)
    return {
        "approved_at": seen.get("approved"),
        "backup_at": seen.get("backup_ready"),
        "released_at": seen.get("traffic_release_started") or seen.get("ready"),
    }


def maintenance_minutes(row):
    """How long the site stayed in maintenance, in whole minutes (at least 1), or ``None`` when unknown."""
    seen, _rolling, reported = _seen(row)
    start = seen.get("maintenance_entering")
    end = next((seen[name] for name in ("traffic_release_started", *_BACK) if seen.get(name)), None)
    if not reported or start is None or end is None or end < start:
        return None
    return max(1, round((end - start).total_seconds() / 60))


def _clock(value):
    return timezone.localtime(value).strftime("%H:%M") if value else None


def current_step(row, steps=None):
    """The key of the step in progress, which the status route compares to know when to redraw."""
    steps = operation_steps(row) if steps is None else steps
    return next((step["key"] for step in steps if step["state"] == "running"), "")


def running_message(row, steps=None):
    """What the box of an operation in progress says: where it is and what remains."""
    steps = operation_steps(row) if steps is None else steps
    key = current_step(row, steps)
    if row.state != "running" or not key:
        return gettext("O agente recebeu a aprovação e começa em instantes. Você não precisa fazer nada.")
    seen, rolling, _reported = _seen(row)
    waiting = sum(1 for step in steps if step["state"] == "waiting")
    parts = []
    if not rolling:
        since = _clock(seen.get("maintenance_entering"))
        if "drained" in seen and since:
            parts.append(gettext("O site está em manutenção desde %(time)s.") % {"time": since})
        elif "maintenance_entering" not in seen:
            parts.append(gettext("O site continua no ar por enquanto."))
    if waiting:
        parts.append(ngettext("Falta %(count)d etapa.", "Faltam %(count)d etapas.", waiting) % {"count": waiting})
    else:
        parts.append(gettext("É a última etapa."))
    parts.append(gettext("Você não precisa fazer nada; esta página se atualiza sozinha."))
    return " ".join(parts)


def now_card(row, core_version, steps):
    """The first thing the page says of an operation: ``{label, title, body, chips, state}``, or ``None``.

    ``core_version`` is the core answering this very page, so "the site is up" is a fact, not a guess
    from the operation: with the maintenance gate closed this page would not be drawn.
    """
    where = outcome(row)
    if where == "running" and row.state != "submission_failed":
        key = current_step(row, steps)
        return {
            "label": gettext("Agora"),
            "title": str(_NOW[key]) if row.state == "running" and key else gettext("Aprovada, na fila do agente"),
            "body": running_message(row, steps),
            "chips": [],
            "state": "running",
        }
    if where not in ("done", "failed", "undone") or row.state == "submission_failed":
        return None
    if core_version:
        title = gettext("O site está no ar, com o núcleo %(version)s") % {"version": core_version}
    else:
        title = gettext("O site está no ar")
    minutes = maintenance_minutes(row)
    seen, _rolling, _reported = _seen(row)
    result = row.result if isinstance(row.result, dict) else {}
    parts, chips = [], []
    if where == "failed":
        stopped = next((step["key"] for step in steps if step["state"] == "failed"), None)
        if stopped in _STOPPED:
            parts.append(str(_STOPPED[stopped]))
        back = row.state in ("restored", "cancelled")
        if back and result.get("rollback"):
            parts.append(
                gettext("O agente desfez tudo e voltou sozinho para a versão anterior. Você não precisa agir agora.")
            )
        elif back:
            parts.append(gettext("A versão anterior voltou pela recuperação."))
        elif stopped == "start":
            parts.append(gettext("Nada mudou na instalação."))
        else:
            parts.append(gettext("A atualização não voltou sozinha: escolha como recuperar."))
        if back:
            if not result.get("traffic_released"):
                chips.append({"code": "done", "text": gettext("Nenhum dado perdido")})
            if result.get("rollback") == "abort":
                chips.append({"code": "done", "text": gettext("Banco como antes")})
            elif result.get("rollback") == "restore":
                chips.append({"code": "done", "text": gettext("Banco restaurado do backup")})
    elif where == "undone":
        parts.append(gettext("A versão anterior voltou pela recuperação."))
    else:
        finished = _clock(seen.get("ready"))
        if finished:
            parts.append(gettext("Terminou às %(time)s.") % {"time": finished})
    if minutes is not None:
        parts.append(
            ngettext(
                "O site ficou %(count)d minuto em manutenção.",
                "O site ficou %(count)d minutos em manutenção.",
                minutes,
            )
            % {"count": minutes}
        )
    elif where == "done" and seen and "maintenance_entering" not in seen and _reported_rolling(row):
        parts.append(gettext("O site não saiu do ar."))
    return {
        "label": gettext("Resultado"),
        "title": title,
        "body": " ".join(parts),
        "chips": chips,
        "state": where,
    }


def _reported_rolling(row):
    _seen_stages, rolling, reported = _seen(row)
    return rolling and reported
