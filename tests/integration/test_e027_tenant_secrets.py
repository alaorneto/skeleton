"""G4 (#894): E027 inspects tenant tables (under FORCE ROW LEVEL SECURITY) when a keyring is empty."""

import pytest
from cryptography.fernet import Fernet

from skeleton.accounts.models import User
from skeleton.integrations.models import WebhookEndpoint
from skeleton.system.checks import stored_secrets_without_keys
from skeleton.tenancy.context import system_context
from skeleton.tenancy.services import create_organization

pytestmark = pytest.mark.usefixtures("skeleton_db")


def test_e027_detects_encrypted_secret_in_tenant_table_with_empty_keyring(settings):
    settings.INTEGRATION_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    with system_context(reason="test:e027-owner"):
        owner = User.objects.create_user(email="e027-owner@example.com", password="StrongPassword123!")
    org = create_organization(name="E027 Org", slug="e027-org", owner=owner)
    with system_context(reason="test:e027-webhook", organization_id=org.pk):
        WebhookEndpoint.objects.create(
            organization=org,
            name="Hook",
            url="https://hooks.example.com/e027",
            principal=owner,
            secret_ciphertext="whsec_secret_value_123456",
            event_types=["sk_tenancy.organization.updated"],
        )

    assert stored_secrets_without_keys() == []

    settings.INTEGRATION_ENCRYPTION_KEYS = []
    problems = stored_secrets_without_keys()
    assert any("WebhookEndpoint" in message and "INTEGRATION_ENCRYPTION_KEYS" in message for message in problems)
