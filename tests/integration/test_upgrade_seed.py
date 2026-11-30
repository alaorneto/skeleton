"""The seed of the CI update rehearsal (#1004) against PostgreSQL: public services, a stable fingerprint."""

import pytest
from django.db import connections

from tests.integration.test_migrate_atomic import owner_connection
from tools import upgrade_rehearsal as rehearsal

pytestmark = pytest.mark.usefixtures("skeleton_db")


def fingerprint():
    with owner_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(rehearsal.fingerprint_sql())
            return cursor.fetchone()[0]


def test_the_seed_creates_people_and_organizations_and_the_fingerprint_sees_them(capsys):
    before = fingerprint()
    exec(rehearsal.SEED, {})  # noqa: S102 - the very text manage.py shell runs in the job
    assert "seeded 3 people and 2 organizations" in capsys.readouterr().out
    after = fingerprint()
    assert after != before and fingerprint() == after  # The seeded rows count; reading changes nothing.
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM skeleton.sk_tenancy_organization WHERE slug LIKE 'rehearsal-%'")
        assert cursor.fetchone() == (2,)
    connections["default"].close()
