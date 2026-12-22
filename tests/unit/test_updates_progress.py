"""What the page of an operation says at each point (#1492), from the stages the agent reports."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from skeleton.web.platform import updates_progress as progress

PLAN = {
    "action": "core_update",
    "rollout_mode": "window",
    "migrations": [{"app_label": "x"}],
    "components": [{"component_id": "django-skeleton", "version": "0.29.0"}],
}
RUN = ("approved", "maintenance_entering", "drained", "backup_ready", "migration_started")


def row(state="running", stage=None, stages=RUN, *, plan=PLAN, error="", **result):
    steps = [{"stage": name, "at": f"2026-12-21T12:{30 + index}:00+00:00"} for index, name in enumerate(stages)]
    if stages:
        result["steps"] = steps
    return SimpleNamespace(
        state=state, stage=stage or (stages[-1] if stages else ""), plan=plan, error_code=error, result=result
    )


def states(operation):
    return {step["key"]: step["state"] for step in progress.operation_steps(operation)}


def test_a_running_update_shows_what_was_done_and_what_remains():
    running = row()
    assert states(running) == {
        "maintenance": "done",
        "backup": "done",
        "database": "running",
        "checks": "waiting",
        "switch": "waiting",
        "health": "waiting",
        "traffic": "waiting",
    }
    first = progress.operation_steps(running)[0]
    assert first["at"] == datetime(2026, 12, 21, 12, 31, tzinfo=UTC)  # When the site left.
    card = progress.now_card(running, "0.28.0", progress.operation_steps(running))
    assert card["title"] == "Aplicando as mudanças no banco" and "Faltam 4 etapas." in card["body"]
    assert "em manutenção desde" in card["body"] and progress.current_step(running) == "database"


def test_without_migrations_the_database_is_not_a_step():
    assert "database" not in states(row(plan={**PLAN, "migrations": []}))


def test_an_approved_operation_waits_for_every_step():
    approved = row("approved", "approved", ("approved",))
    assert set(states(approved).values()) == {"waiting"}
    card = progress.now_card(approved, "0.28.0", progress.operation_steps(approved))
    assert card["title"] == "Aprovada, na fila do agente"


def test_an_agent_without_the_stages_still_shows_the_steps_without_times():
    old = row(stage="backup_ready", stages=())
    assert states(old)["backup"] == "done" and states(old)["database"] == "running"
    assert all(step["at"] is None for step in progress.operation_steps(old))
    failed = row("failed", "failed", (), error="migration_failed")
    assert progress.operation_steps(failed) == []  # It no longer says where it stopped: nothing is made up.
    assert progress.maintenance_minutes(row("succeeded", "ready", ())) is None


@pytest.mark.parametrize("journal", ["steps", "events"])
def test_a_rollback_says_the_site_is_up_first_then_why_and_nothing_to_do(journal):
    stages = (*RUN, "failed", "auto_rollback_started", "aborted")
    undone = row("cancelled", "aborted", stages, error="migration_failed", rollback="abort", traffic_released=False)
    if journal == "events":  # The mirrored journal of the agent carries the same trail under another key.
        undone.result["events"] = undone.result.pop("steps")
    assert states(undone) == {
        "maintenance": "done",
        "backup": "done",
        "database": "failed",
        "back": "done",
        "back_online": "done",
    }
    card = progress.now_card(undone, "0.28.0", progress.operation_steps(undone))
    assert card["title"] == "O site está no ar, com o núcleo 0.28.0" and progress.outcome(undone) == "failed"
    assert "parou nas mudanças do banco" in card["body"] and "Você não precisa agir agora" in card["body"]
    assert [chip["text"] for chip in card["chips"]] == ["Nenhum dado perdido", "Banco como antes"]
    assert progress.maintenance_minutes(undone) == 6


def test_a_failure_without_a_way_back_asks_for_a_decision():
    stages = (*RUN, "failed", "auto_rollback_started", "auto_rollback_failed")
    broken = row("failed", "auto_rollback_failed", stages, error="migration_failed")
    assert states(broken)["back"] == "failed" and "back_online" not in states(broken)
    card = progress.now_card(broken, "0.28.0", progress.operation_steps(broken))
    assert "escolha como recuperar" in card["body"] and card["chips"] == []


def test_a_refusal_before_the_maintenance_changed_nothing():
    refused = row("failed", "failed", ("approved", "failed"), error="insufficient_disk_space")
    assert states(refused) == {"start": "failed"}
    assert "Nada mudou" in progress.now_card(refused, "0.28.0", progress.operation_steps(refused))["body"]


def test_a_finished_update_says_how_long_the_site_was_down():
    stages = (*RUN, "migrated", "runtime_checked", "cutover_started", "release_switched", "workers_started")
    stages = (*stages, "health_verified", "committed", "traffic_release_started", "ready")
    done = row("succeeded", "ready", stages)
    assert set(states(done).values()) == {"done"}
    card = progress.now_card(done, "0.29.0", progress.operation_steps(done))
    assert card["title"].endswith("0.29.0") and "11 minutos em manutenção" in card["body"]


def test_a_rolling_update_never_says_the_site_stopped():
    plan = {**PLAN, "rollout_mode": "rolling", "migrations": []}
    stages = ("approved", "cluster_preparing", "runtime_checked", "rolling_started")
    rolling = row(stages=stages, plan=plan)
    assert states(rolling) == {"nodes": "done", "rolling": "running", "traffic": "waiting"}
    assert "manutenção" not in progress.running_message(rolling)
    forced = row(stages=("approved", "cluster_preparing", "maintenance_entering"), plan=plan)
    assert states(forced)["maintenance"] == "running"  # Approved with the window (#682).


def test_malformed_stages_are_ignored():
    odd = row(stages=())
    odd.result = {"steps": [{"stage": 3}, "x", {"stage": "drained", "at": "yesterday"}, {"stage": "y" * 65}]}
    assert progress.reported_stages(odd) == [("drained", None)]
    odd.result = "broken"
    assert progress.reported_stages(odd) == []


def test_every_page_of_an_operation_has_its_own_title():
    names = {"org.example.notes": "Notas"}
    app = {"action": "update", "components": [], "requested": []}
    assert progress.plan_title(PLAN, "review") == "Conferir a atualização para 0.29.0"
    assert progress.plan_title(PLAN, "failed") == "A atualização para 0.29.0 falhou"
    assert progress.plan_title(app, "running", names) == "Atualização em andamento"  # Nothing to name.
    assert progress.plan_title(None, "log") == "Log da atualização"
    for kinds in (*progress._TITLES.values(), progress._UNNAMED):
        assert set(kinds) == set(progress._UNNAMED)
