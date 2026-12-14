"""AppSecretField (#1341): the apps' keyring only, the public SealedSecret and a public import."""

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from skeleton.common.crypto import SealedSecret as StoredSecret
from skeleton.service_api.app_secrets import APP_SECRET_KEYS, AppSecretField, SealedSecret

OLD, NEW = Fernet.generate_key().decode(), Fernet.generate_key().decode()
FIELD = AppSecretField(blank=True, default="")


def test_the_keyring_is_always_the_apps_one():
    assert FIELD.keyring == APP_SECRET_KEYS == "APP_SECRET_ENCRYPTION_KEYS"
    assert AppSecretField(keyring=APP_SECRET_KEYS).keyring == APP_SECRET_KEYS
    for keyring in ("IDENTITY_PROVIDER_ENCRYPTION_KEYS", "BILLING_ENCRYPTION_KEYS", "MFA_ENCRYPTION_KEYS"):
        with pytest.raises(TypeError, match="never chooses a keyring"):
            AppSecretField(keyring=keyring)


def test_a_migration_names_the_public_field_without_a_keyring():
    name, path, args, kwargs = FIELD.deconstruct()
    assert path == "skeleton.service_api.app_secrets.AppSecretField"
    assert "keyring" not in kwargs and kwargs == {"blank": True, "default": ""}


def test_round_trip_gives_the_public_sealed_secret_and_never_the_plaintext():
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]):
        token = FIELD.get_prep_value("tok-1341")
        assert "tok-1341" not in token
        sealed = FIELD.from_db_value(token, None, None)
        assert type(sealed) is SealedSecret and sealed.reveal() == "tok-1341"
        assert repr(sealed) == str(sealed) == f"{[sealed]}"[1:-1] == "SealedSecret(****)"
        # A sealed value, public or the core's, goes back as the same ciphertext.
        assert FIELD.get_prep_value(sealed) == token
        assert FIELD.get_prep_value(StoredSecret(token, keyring=APP_SECRET_KEYS)) == token
        assert FIELD.to_python(StoredSecret(token, keyring=APP_SECRET_KEYS)) == sealed
    assert FIELD.get_prep_value("") == "" and FIELD.from_db_value("", None, None) == ""  # No keyring needed.
    assert FIELD.from_db_value(None, None, None) is None


def test_a_secret_of_another_keyring_is_refused():
    with override_settings(IDENTITY_PROVIDER_ENCRYPTION_KEYS=[OLD]):
        foreign = SealedSecret(token="gAAAA-foreign", keyring="IDENTITY_PROVIDER_ENCRYPTION_KEYS")
        with pytest.raises(ImproperlyConfigured, match="between keyrings"):
            FIELD.get_prep_value(foreign)
    with pytest.raises(TypeError):
        FIELD.get_prep_value(b"bytes are not text")


def test_rotation_keeps_the_public_type_and_the_empty_text_stays_empty():
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[OLD]):
        sealed = FIELD.from_db_value(FIELD.get_prep_value("tok-1341"), None, None)
        empty = FIELD.from_db_value(Fernet(OLD.encode()).encrypt(b"").decode(), None, None)
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[NEW, OLD]):
        rotated = FIELD.rotate(sealed)
        assert type(rotated) is SealedSecret and rotated.token != sealed.token
        assert FIELD.rotate(empty) == ""
    with override_settings(APP_SECRET_ENCRYPTION_KEYS=[NEW]):
        assert rotated.reveal() == "tok-1341"


def test_the_field_is_a_public_name_of_the_app_secrets_surface():
    from skeleton.system.import_boundary import classify_import

    def classify(name):
        found = classify_import(
            "skeleton.service_api.app_secrets",
            f"skeleton.service_api.app_secrets.{name}",
            own_packages=("applications.notes",),
            providers=[],
            dependencies=[],
        )
        return found[0] if found else None

    assert classify("AppSecretField") is None and classify("SealedSecret") is None
    assert classify("_StoredSecret") == "core_import"  # The core's own form stays internal.
