"""How the plan applies its migrations (#1000): one transaction when it can, one by one otherwise."""

import pytest
from django.template.loader import render_to_string

from deployment_agent.planning import LOCKS_PER_OPERATION, migration_mode
from skeleton.web.platform.updates import plan_summary


def migration(name, *, atomic=True, operations=1):
    return {
        "app_label": "sk_flows",
        "name": name,
        "backwards": False,
        "atomic": atomic,
        "operations": [{"type": "RunSQL", "reversible": True}] * operations,
    }


def graph(*migrations, capacity=6400, relations=300):
    return {"migrations": list(migrations), "locks": {"capacity": capacity, "relations": relations}}


CORE = {"core": {"version": "0.13.0"}}


@pytest.mark.parametrize(
    ("probed", "target", "expected"),
    [
        (graph(), CORE, ("none", None)),
        (graph(migration("0009"), migration("0010")), CORE, ("atomic", None)),
        (graph(migration("0009")), {"core": {"version": "0.12.0"}}, ("one_by_one", "core_without_atomic_migrate")),
        (graph(migration("0009")), {}, ("one_by_one", "core_without_atomic_migrate")),
        (graph(migration("0009"), migration("0010", atomic=False)), CORE, ("one_by_one", "non_atomic_migration")),
        (graph(migration("0009"), capacity=640, relations=320), CORE, ("one_by_one", "lock_capacity")),
        ({"migrations": [migration("0009")]}, CORE, ("one_by_one", "lock_capacity")),  # A probe without locks.
    ],
)
def test_the_plan_chooses_one_transaction_only_when_every_migration_allows_it(probed, target, expected):
    assert migration_mode(probed, target) == expected


def test_the_lock_estimate_counts_the_schema_and_every_operation():
    fits = 2 * (300 + LOCKS_PER_OPERATION * 10)
    assert migration_mode(graph(migration("0009", operations=10), capacity=fits), CORE) == ("atomic", None)
    assert migration_mode(graph(migration("0009", operations=10), capacity=fits - 2), CORE)[1] == "lock_capacity"


@pytest.mark.parametrize(
    ("mode", "reason", "expected", "absent"),
    [
        ("atomic", None, "de uma vez só", "uma a uma"),
        ("one_by_one", "non_atomic_migration", "não pode rodar junto com as outras", "de uma vez só"),
        (
            "one_by_one",
            "core_without_atomic_migrate",
            "não aplica todas as mudanças de uma vez",
            "Aplicadas de uma vez",
        ),
        ("one_by_one", "lock_capacity", "max_locks_per_transaction", "Aplicadas de uma vez"),
    ],
)
def test_the_summary_says_how_the_migrations_run_and_why(mode, reason, expected, absent):
    plan = {"migrations": [migration("0009")], "migration_mode": mode, "migration_mode_reason": reason}
    summary = plan_summary(plan, None)
    assert (summary["migration_mode"], summary["migration_mode_reason"]) == (mode, reason)
    html = render_to_string("skeleton/web/platform/updates/plan-summary.html", {"summary": summary})
    assert expected in html and absent not in html


def test_the_agent_and_the_command_share_the_migration_lock_key():
    """A new primary (#1001) checks the very lock migrate_atomic holds."""
    from deployment_agent.coordination import MIGRATION_LOCK_KEY
    from skeleton.system.management.commands import migrate_atomic

    assert migrate_atomic.MIGRATION_LOCK_KEY == MIGRATION_LOCK_KEY < 2**63
