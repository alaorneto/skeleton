"""PostgreSQL integration check for deploy/postgres/bootstrap.sql hardening (#923)."""

from __future__ import annotations

import os

import psycopg
import pytest

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
RUNTIME = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    not (OWNER and RUNTIME), reason="TEST_MIGRATION_DATABASE_URL and TEST_DATABASE_URL are required."
)


def test_bootstrap_revokes_public_connect_temp_sets_pg_temp_last_and_bounds_agent():
    with psycopg.connect(OWNER, autocommit=True) as conn:
        pub_connect, pub_temp = conn.execute(
            "SELECT has_database_privilege('public', current_database(), 'CONNECT'),"
            " has_database_privilege('public', current_database(), 'TEMP')"
        ).fetchone()
        assert pub_connect is False
        assert pub_temp is False

        for role in ("skeleton_owner", "skeleton_runtime", "skeleton_agent"):
            can_connect = conn.execute(
                "SELECT has_database_privilege(%s, current_database(), 'CONNECT')", (role,)
            ).fetchone()[0]
            assert can_connect is True, role

        rows = dict(
            conn.execute(
                "SELECT rolname, rolconfig FROM pg_roles"
                " WHERE rolname IN ('skeleton_owner', 'skeleton_runtime', 'skeleton_agent')"
            ).fetchall()
        )
        for role, expected_prefix in (
            ("skeleton_owner", "search_path=skeleton, public, pg_temp"),
            ("skeleton_runtime", "search_path=skeleton, public, pg_temp"),
            ("skeleton_agent", "search_path=skeleton_deploy, pg_temp"),
        ):
            cfg = set(rows[role] or ())
            assert any(item == expected_prefix for item in cfg), (role, cfg)

        agent_cfg = set(rows["skeleton_agent"] or ())
        assert "lock_timeout=10s" in agent_cfg
        assert "idle_in_transaction_session_timeout=60s" in agent_cfg
        owner_cfg = set(rows["skeleton_owner"] or ())
        assert not any(item.startswith(("lock_timeout=", "idle_in_transaction_session_timeout=")) for item in owner_cfg)

    with psycopg.connect(RUNTIME, autocommit=True) as conn:
        path = conn.execute("SHOW search_path").fetchone()[0]
        assert path.split(",")[-1].strip() == "pg_temp"
