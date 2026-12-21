"""The one-time code of a portal invitation by phone (#1422): format, digest and what never shows."""

import uuid

import pytest

from skeleton.tenancy import external

PHONE = "+5511912345678"


@pytest.mark.parametrize("value", ["+5511912345678", "+14155550100", "+447911123456"])
def test_numbers_in_e164_are_accepted(value):
    assert external.valid_phone(value)


@pytest.mark.parametrize(
    "value", ["5511912345678", "+05511912345678", "+55 11 91234-5678", "+551", "+5511912345678901", "", None, 55]
)
def test_anything_else_is_refused(value):
    assert not external.valid_phone(value)


def test_only_the_last_digits_are_shown():
    assert external.masked_phone(PHONE) == "•••• 5678"
    assert PHONE[:-4] not in external.masked_phone(PHONE)


def test_the_digest_is_bound_to_the_invitation_and_hides_the_code():
    first, second = uuid.uuid4(), uuid.uuid4()
    digest = external._code_digest(first, "123456")
    assert len(digest) == 64 and "123456" not in digest
    assert digest == external._code_digest(first, "123456")  # Deterministic, to compare.
    assert digest != external._code_digest(second, "123456")  # Another invitation: another digest.
    assert digest != external._code_digest(first, "123457")


def test_the_digest_depends_on_the_instance_secret(settings):
    invitation = uuid.uuid4()
    digest = external._code_digest(invitation, "123456")
    settings.SECRET_KEY = "another-secret-of-a-local-test-only-0123456789"
    assert external._code_digest(invitation, "123456") != digest  # Not a bare SHA-256 of six digits.


def test_the_rate_limit_key_never_holds_the_number():
    key = external._phone_key(uuid.uuid4(), PHONE)
    assert PHONE not in key and PHONE[1:] not in key and PHONE[-8:] not in key


def test_a_message_never_shows_its_number_code_or_link():
    message = external.ExternalPhoneMessage(
        organization_id=uuid.uuid4(),
        app_label="acme",
        invitation_id=uuid.uuid4(),
        kind="code",
        expires_at=None,
        phone=PHONE,
        text="Seu código é 654321.",
        url="https://portal.example.test/portal/invite/x/secret-token/",
        code="654321",
    )
    shown = repr(message) + str(message)
    assert PHONE not in shown and "654321" not in shown and "secret-token" not in shown


def test_a_channel_is_declared_once_per_app():
    def sender(message):
        return None

    try:
        external.register_external_phone_channel("acme_phone_unit", sender)
        external.register_external_phone_channel("acme_phone_unit", sender)  # The same: idempotent.
        with pytest.raises(ValueError):
            external.register_external_phone_channel("acme_phone_unit", lambda message: None)
        with pytest.raises(ValueError):
            external.register_external_phone_channel("", sender)
    finally:
        external._phone_channels.pop("acme_phone_unit", None)
