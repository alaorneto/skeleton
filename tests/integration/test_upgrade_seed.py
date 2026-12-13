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


def test_the_seed_creates_people_and_organizations_and_the_fingerprint_sees_them(capsys, monkeypatch, settings):
    from cryptography.fernet import Fernet

    # The job gives the operator's password and TOTP secret (#1244).
    monkeypatch.setenv("REHEARSAL_PASSWORD", "Operator-only-2026!")
    monkeypatch.setenv("REHEARSAL_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
    settings.MFA_ENCRYPTION_KEYS = [Fernet.generate_key()]
    before = fingerprint()
    exec(rehearsal.SEED, {})  # noqa: S102 - the very text manage.py shell runs in the job
    assert "seeded 3 people and 2 organizations" in capsys.readouterr().out
    after = fingerprint()
    assert after != before and fingerprint() == after  # The seeded rows count; reading changes nothing.
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM skeleton.sk_tenancy_organization WHERE slug LIKE 'rehearsal-%'")
        assert cursor.fetchone() == (2,)
    from allauth.mfa.models import Authenticator

    from skeleton.accounts.mfa import has_totp
    from skeleton.accounts.models import User
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:rehearsal-seed"):
        operator = User.objects.get(email=rehearsal.OPERATOR_EMAIL)
        assert is_platform_admin(operator) and has_totp(operator)
        assert Authenticator.objects.filter(user=operator).count() == 1
    # Each login of the operator through the screens moves its last_login: not the seeded data.
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            "UPDATE skeleton.sk_accounts_user SET last_login = now(), revision = revision + 1 WHERE email = %s",
            [rehearsal.OPERATOR_EMAIL],
        )
    assert fingerprint() == after
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            "UPDATE skeleton.sk_accounts_user SET last_login = now(), revision = revision + 1 WHERE email LIKE 'ana@%%'"
        )
    assert fingerprint() != after
    connections["default"].close()
