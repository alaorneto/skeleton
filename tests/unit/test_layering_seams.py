"""The seams that replaced the last layering exceptions (#976) fail closed without a registration."""

import uuid
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured

from skeleton.common import locale, membership
from skeleton.system.checks import service_api as service_api_checks


def test_tenancy_registers_the_owner_membership_check():
    from skeleton.tenancy.seams import owner_has_active_membership

    assert membership._check is owner_has_active_membership


def test_owner_check_without_registration_refuses_instead_of_accepting(monkeypatch):
    monkeypatch.setattr(membership, "_check", None)
    with pytest.raises(ImproperlyConfigured):
        membership.owner_has_active_membership(using="default", organization_id=uuid.uuid4(), user_id=uuid.uuid4())


def test_secured_record_clean_without_registration_never_accepts_the_owner(monkeypatch):
    from django.test.utils import isolate_apps

    from skeleton.common.models import OrganizationRecord, SecuredRecord

    with isolate_apps():

        class Example(SecuredRecord):
            class Meta:
                app_label = "example"

    monkeypatch.setattr(membership, "_check", None)
    monkeypatch.setattr(OrganizationRecord, "clean", lambda self: None)
    record = Example(organization_id=uuid.uuid4(), owner_id=uuid.uuid4(), owning_group_id=None)
    with pytest.raises(ImproperlyConfigured):
        record.clean()


def test_a_second_owner_check_is_refused():
    with pytest.raises(ValueError, match="already registered"):
        membership.register_owner_membership_check(lambda using, organization, user: True)


def test_tenancy_registers_the_organization_defaults():
    from skeleton.tenancy.seams import organization_defaults

    assert locale._organization_defaults is organization_defaults


def test_locale_without_registration_uses_the_instance_defaults(monkeypatch, settings):
    from skeleton.common import context

    settings.SKELETON_DEFAULT_TIMEZONE = "Europe/Lisbon"
    monkeypatch.setattr(locale, "_organization_defaults", None)
    monkeypatch.setattr(context, "current_context", lambda: SimpleNamespace(organization_id=uuid.uuid4()))
    assert locale.organization_preferences() == (None, None)
    person = SimpleNamespace(is_anonymous=False, profile=SimpleNamespace(language="", timezone=""))
    assert locale.preferences_for(person) == locale.Preferences(locale.instance_preferences().language, "Europe/Lisbon")


def test_locale_validates_what_the_provider_returns(monkeypatch):
    from skeleton.common import context

    monkeypatch.setattr(context, "current_context", lambda: SimpleNamespace(organization_id=uuid.uuid4()))
    monkeypatch.setattr(locale, "_organization_defaults", lambda: ("xx-unknown", "America/Sao_Paulo"))
    assert locale.organization_preferences() == (None, "America/Sao_Paulo")
    monkeypatch.setattr(locale, "_organization_defaults", lambda: None)
    assert locale.organization_preferences() == (None, None)


def test_a_second_organization_defaults_provider_is_refused():
    with pytest.raises(ValueError, match="already registered"):
        locale.register_organization_defaults(lambda: None)


def test_the_service_api_registers_the_e018_inspector():
    from skeleton.service_api.inspection import INSPECTOR

    assert service_api_checks._inspector == INSPECTOR


def test_e018_without_inspector_reports_every_declared_api(monkeypatch):
    declared = SimpleNamespace(
        app_label="svc_seam",
        app_id="svc_seam",
        service_api=SimpleNamespace(module="svc_seam.service_api", classes=("ProviderService",)),
    )
    historical = SimpleNamespace(app_label="svc_old", app_id="svc_old", service_api=None)
    monkeypatch.setattr(service_api_checks, "_inspector", None)
    monkeypatch.setattr(service_api_checks, "all_apps", lambda: (declared, historical))
    errors = service_api_checks.service_api_checks()
    assert [(error.id, error.msg.split(":")[0]) for error in errors] == [
        ("skeleton.E018", "svc_seam"),
        ("skeleton.W018", "svc_old"),
    ]
    assert "cannot be verified" in errors[0].msg


def test_a_second_e018_inspector_is_refused():
    other = service_api_checks.ServiceAPIInspector(
        resolve=lambda *args: {}, problems=lambda service_class: [], declaration_error=LookupError
    )
    with pytest.raises(ValueError, match="already registered"):
        service_api_checks.register_service_api_inspector(other)
