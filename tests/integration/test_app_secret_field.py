"""AppSecretField (#1341): a credential in a column of an app's own model, PostgreSQL with the runtime role.

``example_notes.Note.provider_token`` is the column: assigned in the app's code, stored encrypted
with ``APP_SECRET_ENCRYPTION_KEYS``, read as the public ``SealedSecret``, redacted in the audit,
re-encrypted by ``rotate_encryption_keys`` organization by organization and seen by E026/E027.
"""

import io
import logging

import pytest
from cryptography.fernet import Fernet
from django.core.management import CommandError, call_command
from django.test import override_settings

from skeleton.service_api.app_secrets import AppSecretField, SealedSecret
from skeleton.tenancy.context import system_context
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()
TOKENS = {"a": "tok-a-very-secret-1341", "b": "tok-b-very-secret-1341"}


@pytest.fixture
def world():
    from examples.notes.models import Note

    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]):
        fixture = build_security_fixture()
        notes = {}
        for key, user, organization in (("a", fixture.admin, fixture.a), ("b", fixture.bob, fixture.b)):
            with actor_tenant(user, organization):
                note = Note(
                    organization=organization, owner=user, visibility="organization", code=f"N-{key}", title="T"
                )
                note.provider_token = TOKENS[key]
                note.save()
                notes[organization.pk] = note.pk
        yield fixture, notes


def stored(notes):
    """The value read back from each organization's note, through the model as an app reads it."""
    from examples.notes.models import Note

    found = {}
    for organization_id, note_id in notes.items():
        with system_context(reason="test:app-secret-field", organization_id=organization_id):
            found[organization_id] = Note.all_objects.get(pk=note_id).provider_token
    return found


def raw_tokens(notes):
    """The stored ciphertext of each note, read straight from the column."""
    from examples.notes.models import Note

    found = {}
    for organization_id, note_id in notes.items():
        with system_context(reason="test:app-secret-field", organization_id=organization_id):
            found[organization_id] = Note.all_objects.filter(pk=note_id).values_list("provider_token", flat=True).get()
    return {organization_id: value.token for organization_id, value in found.items()}


def test_the_column_stores_ciphertext_and_reads_a_public_sealed_secret(world):
    _, notes = world
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]):
        values = stored(notes)
        assert all(type(value) is SealedSecret for value in values.values())
        assert sorted(value.reveal() for value in values.values()) == sorted(TOKENS.values())
        assert all(repr(value) == str(value) == "SealedSecret(****)" for value in values.values())
        tokens = raw_tokens(notes)
    assert all(token not in TOKENS.values() and token.startswith("gAAAA") for token in tokens.values())


def test_the_empty_text_needs_no_keyring_and_a_sealed_value_saves_back_unchanged(world):
    from examples.notes.models import Note

    fixture, notes = world
    before = raw_tokens(notes)
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[]), actor_tenant(fixture.admin, fixture.a):
        empty = Note(organization=fixture.a, owner=fixture.admin, visibility="organization", code="N-empty", title="E")
        empty.save()  # No keyring is needed for a note without a token.
        assert Note.objects.get(pk=empty.pk).provider_token == ""
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]), actor_tenant(fixture.admin, fixture.a):
        note = Note.objects.get(pk=notes[fixture.a.pk])
        note.title = "Renamed"
        note.save()  # The sealed value goes back as the same ciphertext, never decrypted.
    assert raw_tokens(notes) == before


def test_the_audit_redacts_the_column_and_nothing_reaches_the_log(world, caplog, capfd):
    from examples.notes.models import Note
    from skeleton.audit.models import AuditEvent

    fixture, notes = world
    caplog.set_level(logging.DEBUG)
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]), actor_tenant(fixture.admin, fixture.a):
        note = Note.objects.get(pk=notes[fixture.a.pk])
        note.provider_token = "tok-replaced-1341"
        note.save()
    with system_context(reason="test:audit", organization_id=fixture.a.pk):
        events = list(AuditEvent.objects.filter(record_sysid=notes[fixture.a.pk]).order_by("created_at"))
    assert [event.operation for event in events] == ["create", "update"]
    assert all(event.changes["provider_token"]["redacted"] for event in events)
    dumped = repr([event.changes for event in events])
    assert TOKENS["a"] not in dumped and "tok-replaced-1341" not in dumped
    printed = caplog.text + "".join(capfd.readouterr())
    assert TOKENS["a"] not in printed and "tok-replaced-1341" not in printed


def test_rotation_re_encrypts_the_column_in_every_organization_and_the_old_key_can_go(world):
    _, notes = world
    before = raw_tokens(notes)
    output = io.StringIO()
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[NEW, OLD]):
        call_command("rotate_encryption_keys", keyring="APP_SECRET_ENCRYPTION_KEYS", stdout=output)
    text = output.getvalue()
    assert "example_notes.Note.provider_token: rotated 2" in text
    assert all(token not in text for token in TOKENS.values())
    assert raw_tokens(notes) != before
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[NEW]):  # The old key is gone.
        assert sorted(value.reveal() for value in stored(notes).values()) == sorted(TOKENS.values())


def test_without_the_old_key_the_rotation_fails_and_changes_nothing(world):
    _, notes = world
    before = raw_tokens(notes)
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[NEW]), pytest.raises(CommandError, match="retain all old"):
        call_command("rotate_encryption_keys", keyring="APP_SECRET_ENCRYPTION_KEYS", stdout=io.StringIO())
    assert raw_tokens(notes) == before


def test_e027_sees_a_stored_app_column_when_the_keyring_is_empty(world):
    from skeleton.system.checks import stored_secrets_without_keys

    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]):
        assert not any("provider_token" in message for message in stored_secrets_without_keys())
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[]):
        problems = stored_secrets_without_keys()
    assert "example_notes.Note.provider_token stores secrets but APP_SECRET_ENCRYPTION_KEYS is empty." in problems


def test_the_field_is_found_by_the_keyring_of_the_apps():
    from examples.notes.models import Note
    from skeleton.common.crypto import encrypted_fields

    assert (Note, Note._meta.get_field("provider_token")) in encrypted_fields("APP_SECRET_ENCRYPTION_KEYS")
    assert isinstance(Note._meta.get_field("provider_token"), AppSecretField)
