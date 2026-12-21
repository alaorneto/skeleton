"""Self signup to the portal (#1423): the declaration, the default policy and the limits."""

import uuid
from types import SimpleNamespace

import pytest
from django import forms
from django.core.exceptions import ValidationError

from skeleton.tenancy import external_signup


class PatientForm(forms.Form):
    birth_date = forms.DateField()


def recognize(*, user_id, email, data):
    return None


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(external_signup, "_signups", {})
    return external_signup._signups


def test_an_app_declares_a_form_class_and_a_recognizer(registry):
    for label, form, recognizer in (
        ("", PatientForm, recognize),
        ("x_app", object, recognize),
        ("x_app", PatientForm(), recognize),
        ("x_app", PatientForm, "nope"),
    ):
        with pytest.raises(ValueError):
            external_signup.register_external_signup(label, form=form, recognizer=recognizer)
    external_signup.register_external_signup("x_app", form=PatientForm, recognizer=recognize)
    external_signup.register_external_signup("x_app", form=PatientForm, recognizer=recognize)  # Idempotent.
    with pytest.raises(ValueError):
        external_signup.register_external_signup("x_app", form=PatientForm, recognizer=lambda **kwargs: None)
    assert external_signup.registered_apps() == ("x_app",)


def test_the_policy_starts_off():
    from skeleton.tenancy.models import ExternalSignupPolicy

    assert ExternalSignupPolicy(app_label="x_app").enabled is False


def test_the_refusal_is_one_and_says_nothing():
    refusal = external_signup.NotRecognized()
    assert isinstance(refusal, ValidationError) and refusal.code == "signup_refused"
    assert refusal.messages == ["Não foi possível concluir a inscrição."]


def test_the_limits_count_per_person_ip_and_organization(monkeypatch):
    seen = []

    def hit(key, *, limit, window_s):
        seen.append((key, limit, window_s))
        return SimpleNamespace(allowed=True)

    monkeypatch.setattr("skeleton.common.ratelimit.hit", hit)
    user, organization = SimpleNamespace(pk=uuid.uuid4()), uuid.uuid4()
    external_signup._throttle(user, organization, "198.51.100.9")
    assert seen == [
        (f"external:signup:user:{user.pk}", external_signup.SIGNUP_ATTEMPTS_PER_PERSON, 3600),
        (f"external:signup:org:{organization}", external_signup.SIGNUP_ATTEMPTS_PER_ORGANIZATION, 3600),
        ("external:signup:ip:198.51.100.9", external_signup.SIGNUP_ATTEMPTS_PER_IP, 3600),
    ]
    seen.clear()
    external_signup._throttle(user, organization, None)  # Without an IP, the other two still count.
    assert [key for key, *_ in seen] == [f"external:signup:user:{user.pk}", f"external:signup:org:{organization}"]


@pytest.mark.parametrize("refused_at", [0, 1, 2])
def test_any_limit_refuses(monkeypatch, refused_at):
    calls = []

    def hit(key, *, limit, window_s):
        calls.append(key)
        return SimpleNamespace(allowed=len(calls) - 1 != refused_at)

    monkeypatch.setattr("skeleton.common.ratelimit.hit", hit)
    with pytest.raises(external_signup.TooManyAttempts):
        external_signup._throttle(SimpleNamespace(pk=uuid.uuid4()), uuid.uuid4(), "198.51.100.9")
    assert len(calls) == refused_at + 1


def test_the_person_limit_is_tighter_than_the_ip_and_the_organization():
    assert (
        external_signup.SIGNUP_ATTEMPTS_PER_PERSON
        < external_signup.SIGNUP_ATTEMPTS_PER_IP
        < external_signup.SIGNUP_ATTEMPTS_PER_ORGANIZATION
    )
