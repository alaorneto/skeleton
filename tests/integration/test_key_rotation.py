"""Generic re-encryption of the Fernet keyrings (#904), PostgreSQL with the runtime role.

Tenant tables rotate organization by organization (A and B), global tables in one pass; after
the rotation the old key can go and every secret still reads. ``--dry-run`` writes nothing, an
unknown or empty keyring fails closed, and the empty text needs no keyring at all.
"""

import io
import socket
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.core.management import CommandError, call_command
from django.test import override_settings

from skeleton.events.registry import EventType, register_event_type
from skeleton.testing.registries import isolated_event_types
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()


def fake_getaddrinfo(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))]


@pytest.fixture
def world(monkeypatch, settings, tmp_path):
    from skeleton.accounts.services import create_service_account
    from skeleton.common import outbound_http
    from skeleton.integrations.webhooks.services import create_endpoint

    monkeypatch.setattr(outbound_http.socket, "getaddrinfo", fake_getaddrinfo)
    settings.SKELETON_FILES_LOCATIONS_ROOT = str(tmp_path)
    with isolated_event_types(keep_consumers=True), override_settings(INTEGRATION_ENCRYPTION_KEYS=[OLD]):
        register_event_type(EventType("notes.rotation_ready", "example_notes.note", ("code",), webhook=True))
        fixture = build_security_fixture()
        secrets = {}
        for user, organization in ((fixture.admin, fixture.a), (fixture.bob, fixture.b)):
            with actor_tenant(user, organization):
                principal = create_service_account(actor=user, name=f"Receiver {organization.slug}")
                issued = create_endpoint(
                    actor=user,
                    data={
                        "name": "ERP",
                        "url": "https://hooks.example/skeleton",
                        "principal": str(principal.pk),
                        "event_types": ["notes.rotation_ready"],
                    },
                )
                secrets[organization.pk] = (issued.endpoint.pk, issued.secret)
        yield fixture, secrets


def raw_tokens():
    """The stored ciphertext of every endpoint, read organization by organization."""
    from skeleton.integrations.webhooks.models import WebhookEndpoint
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    tokens = {}
    with system_context(reason="test:rotation-orgs"):
        organizations = list(Organization.all_objects.values_list("pk", flat=True))
    for organization_id in organizations:
        with system_context(reason="test:rotation-read", organization_id=organization_id):
            for pk, value in WebhookEndpoint.all_objects.values_list("pk", "secret_ciphertext"):
                tokens[pk] = value.token
    return tokens


def reveal_all(secrets):
    from skeleton.integrations.webhooks.models import WebhookEndpoint
    from skeleton.tenancy.context import system_context

    found = {}
    for organization_id, (endpoint_id, _) in secrets.items():
        with system_context(reason="test:rotation-reveal", organization_id=organization_id):
            found[organization_id] = WebhookEndpoint.all_objects.get(pk=endpoint_id).secret_ciphertext.reveal()
    return found


def test_a_tenant_keyring_rotates_in_every_organization_and_the_old_key_can_go(world):
    fixture, secrets = world
    before = raw_tokens()
    output = io.StringIO()
    with override_settings(INTEGRATION_ENCRYPTION_KEYS=[NEW, OLD]):
        call_command("rotate_encryption_keys", keyring="INTEGRATION_ENCRYPTION_KEYS", stdout=output)
    text = output.getvalue()
    assert "sk_integrations.WebhookEndpoint.secret_ciphertext: rotated 2" in text
    assert all(secret not in text for _, secret in secrets.values())
    assert raw_tokens() != before
    with override_settings(INTEGRATION_ENCRYPTION_KEYS=[NEW]):  # The old key is gone.
        assert reveal_all(secrets) == {organization: secret for organization, (_, secret) in secrets.items()}


def test_dry_run_writes_nothing_and_a_missing_old_key_changes_nothing(world):
    _, secrets = world
    before = raw_tokens()
    with override_settings(INTEGRATION_ENCRYPTION_KEYS=[NEW, OLD]):
        output = io.StringIO()
        call_command("rotate_encryption_keys", keyring="INTEGRATION_ENCRYPTION_KEYS", dry_run=True, stdout=output)
        assert "would rotate 2" in output.getvalue()
    assert raw_tokens() == before
    with override_settings(INTEGRATION_ENCRYPTION_KEYS=[NEW]), pytest.raises(CommandError, match="retain all old"):
        call_command("rotate_encryption_keys", keyring="INTEGRATION_ENCRYPTION_KEYS", stdout=io.StringIO())
    assert raw_tokens() == before


def test_unknown_or_empty_keyrings_fail_closed(world):
    with pytest.raises(CommandError, match="Unknown keyring"):
        call_command("rotate_encryption_keys", keyring="NOT_A_KEYRING", stdout=io.StringIO())
    with override_settings(BILLING_ENCRYPTION_KEYS=[]), pytest.raises(CommandError, match="BILLING"):
        call_command("rotate_encryption_keys", keyring="BILLING_ENCRYPTION_KEYS", stdout=io.StringIO())


def test_a_global_keyring_rotates_and_empty_text_needs_no_keyring(world, settings):
    from skeleton.files import locations
    from skeleton.files.models import StorageLocation
    from skeleton.tenancy.context import request_context, system_context

    fixture, _ = world
    platform = fixture.admin
    with system_context(reason="test:rotation-platform"):
        platform.is_staff = platform.is_superuser = True
        platform.save(update_fields=["is_staff", "is_superuser"])

    def save(data):
        with request_context(actor=platform, request_id=uuid4(), source="test:rotation"):
            return locations.save_location(actor=platform, data=data)

    # The empty secret of a directory location is not encrypted: no keyring needed (#904).
    settings.FILES_STORAGE_ENCRYPTION_KEYS = []
    settings.SKELETON_FILES_DIRECTORY_LOCATIONS = True
    directory = StorageLocation(code="rot-dir", label="Dir", backend="filesystem", directory="rot-dir")
    with system_context(reason="test:rotation-empty"):
        directory.save()
        assert StorageLocation.objects.get(pk=directory.pk).secret_access_key == ""
    settings.FILES_STORAGE_ENCRYPTION_KEYS = [OLD]
    s3 = save(
        {
            "code": "rot-s3",
            "label": "S3",
            "backend": "s3",
            "bucket_name": "rotation-files",
            "endpoint_url": "https://s3.example.test",
            "access_key_id": "AKIAEXAMPLE",
            "secret_access_key": "storage-secret",
        }
    )
    settings.FILES_STORAGE_ENCRYPTION_KEYS = [NEW, OLD]
    output = io.StringIO()
    call_command("rotate_encryption_keys", keyring="FILES_STORAGE_ENCRYPTION_KEYS", stdout=output)
    assert "sk_files.StorageLocation.secret_access_key: rotated 1" in output.getvalue()
    settings.FILES_STORAGE_ENCRYPTION_KEYS = [NEW]
    with system_context(reason="test:rotation-check"):
        assert StorageLocation.objects.get(pk=s3.pk).secret_access_key.reveal() == "storage-secret"
        assert StorageLocation.objects.get(pk=directory.pk).secret_access_key == ""


def test_every_keyring_with_data_is_known():
    from skeleton.system.key_rotation import known_keyrings

    assert set(known_keyrings()) >= {
        "MFA_ENCRYPTION_KEYS",
        "IDENTITY_PROVIDER_ENCRYPTION_KEYS",
        "INTEGRATION_ENCRYPTION_KEYS",
        "BILLING_ENCRYPTION_KEYS",
        "REMOTE_INSTANCE_ENCRYPTION_KEYS",
        "FILES_STORAGE_ENCRYPTION_KEYS",
        "APP_SECRET_ENCRYPTION_KEYS",
    }
