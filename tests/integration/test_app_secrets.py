"""App secrets (#1202): written on the app's screen, read only by the app, encrypted and redacted.

PostgreSQL with the runtime role. ``example_notes`` declares the secret ``provider_token``.
"""

import io
import logging
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied
from django.core.management import call_command

from skeleton.service_api.app_secrets import AppSecretService, SealedSecret
from skeleton.service_api.errors import ContextRequired, Forbidden, InvalidInput, Unavailable
from skeleton.system.models import AppSecret
from skeleton.tenancy.context import system_context
from skeleton.testing.applications import activation_revision
from skeleton.testing.service_api import acting_as, assert_service_contract, build_service_scenario
from tests.integration.test_core_application_service import as_module
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "examples.notes.integrations"
SECRET = "tok-very-secret-1202"


@pytest.fixture(autouse=True)
def keyring(settings):
    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    return settings


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="app-secrets")


def read(organization, name="provider_token", module=APP):
    with system_context(reason="job:example_notes.process_provider", organization_id=organization.pk):
        return as_module(module, AppSecretService().get)(actor=None, name=name)


def configuration_url(organization):
    return f"/o/{organization.pk}/apps/example_notes/configuration/"


def post_configuration(client, organization, **values):
    page = client.get(configuration_url(organization))
    form = page.context["form"]
    data = {
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        "revision": form.initial["revision"],
        "heading": "Anotações",
        "secret_provider_token": "",
        **values,
    }
    if form.initial["enabled"]:
        data["enabled"] = "on"
    return client.post(configuration_url(organization), data)


def test_contract():
    assert_service_contract(AppSecretService)


def test_the_administrator_writes_and_replaces_a_secret_that_never_comes_back(scenario, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    client = login(scenario.admin_a, password=scenario.password)
    page = client.get(configuration_url(scenario.a))
    assert page.status_code == 200
    html = page.content.decode()
    assert 'name="secret_provider_token"' in html and 'type="password"' in html and "Não definido." in html
    assert post_configuration(client, scenario.a, secret_provider_token=SECRET).status_code == 302
    again = client.get(configuration_url(scenario.a)).content.decode()
    assert SECRET not in again and "Definido." in again
    assert read(scenario.a).reveal() == SECRET
    # An empty field keeps the stored value; a new one replaces it.
    assert post_configuration(client, scenario.a).status_code == 302
    assert read(scenario.a).reveal() == SECRET
    assert post_configuration(client, scenario.a, secret_provider_token="tok-replaced").status_code == 302
    assert read(scenario.a).reveal() == "tok-replaced"
    # The audit records that the row changed, with the value redacted; nothing reaches the log.
    from skeleton.audit.models import AuditEvent

    with system_context(reason="test:audit", organization_id=scenario.a.pk):
        row = AppSecret.objects.get(app_label="example_notes", name="provider_token")
        events = list(AuditEvent.objects.filter(record_sysid=row.pk).order_by("created_at"))
    assert [event.operation for event in events] == ["create", "update"]
    assert all(event.changes["value"]["redacted"] for event in events)
    assert all(event.actor_sysid == scenario.admin_a.pk for event in events)
    dumped = repr([event.changes for event in events])
    assert SECRET not in dumped and "tok-replaced" not in dumped
    assert SECRET not in caplog.text and "tok-replaced" not in caplog.text
    printed = "".join(capfd.readouterr())
    assert SECRET not in printed and "tok-replaced" not in printed
    # The application state of the API never carries a secret.
    from skeleton.service_api.applications import ApplicationAdministrationService

    with acting_as(scenario.admin_a, scenario.a) as actor:
        state = ApplicationAdministrationService().application(actor=actor, app_label="example_notes")
    assert "tok-replaced" not in repr(state) and "provider_token" not in repr(state)


def test_a_control_character_or_an_undeclared_secret_is_refused(scenario):
    client = login(scenario.admin_a, password=scenario.password)
    assert post_configuration(client, scenario.a, secret_provider_token="a\nb").status_code == 400
    assert post_configuration(client, scenario.a, secret_other="x").status_code == 400
    assert read(scenario.a) is None


def test_a_member_without_apps_manage_cannot_write(scenario):
    client = login(scenario.member, password=scenario.password)
    assert client.get(configuration_url(scenario.a)).status_code == 404
    from skeleton.system.app_secrets import write_secrets

    with acting_as(scenario.member, scenario.a), pytest.raises(PermissionDenied):
        write_secrets("example_notes", user=scenario.member, values={"provider_token": SECRET})
    assert read(scenario.a) is None


def write(organization, admin, value=SECRET):
    from skeleton.system.app_secrets import write_secrets

    with acting_as(admin, organization):
        write_secrets("example_notes", user=admin, values={"provider_token": value})


def test_only_the_owning_app_reads_and_only_in_its_organization(scenario, monkeypatch):
    write(scenario.a, scenario.admin_a)
    value = read(scenario.a)
    assert isinstance(value, SealedSecret) and value.reveal() == SECRET
    assert SECRET not in repr(value) and SECRET not in str(value)
    assert read(scenario.b) is None  # Another organization: its own (absent) secret.
    with pytest.raises(Forbidden) as not_app:
        read(scenario.a, module="tests.integration.test_app_secrets")
    assert not_app.value.code == "caller_not_app"
    with pytest.raises(InvalidInput):
        read(scenario.a, name="undeclared")
    # Another app that declares a secret of the same name reads its own, never the example's.
    from skeleton.service_api import outbound
    from skeleton.system import app_registry

    other = replace(app_registry.get_app("example_notes"), app_label="other_notes")
    monkeypatch.setitem(app_registry._manifests, "other_notes", other)
    monkeypatch.setattr(app_registry, "registered_app_of_module", lambda module: "other_notes")
    monkeypatch.setattr(outbound, "_require_enabled", lambda label: None)
    assert read(scenario.a) is None


def test_reading_needs_a_system_context_and_the_app_enabled(scenario):
    write(scenario.a, scenario.admin_a)
    with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ContextRequired):
        as_module(APP, AppSecretService().get)(actor=actor, name="provider_token")
    with system_context(reason="test:no-organization"), pytest.raises(ContextRequired):
        as_module(APP, AppSecretService().get)(actor=None, name="provider_token")
    with scenario.application_disabled(), pytest.raises(Unavailable):
        read(scenario.a)


def test_the_keyring_rotates_and_is_checked(scenario, settings):
    old = settings.APP_SECRET_ENCRYPTION_KEYS[0]
    write(scenario.a, scenario.admin_a)
    new = Fernet.generate_key().decode()
    settings.APP_SECRET_ENCRYPTION_KEYS = [new, old]
    output = io.StringIO()
    call_command("rotate_encryption_keys", keyring="APP_SECRET_ENCRYPTION_KEYS", stdout=output)
    assert "sk_system.AppSecret.value: rotated 1" in output.getvalue()
    settings.APP_SECRET_ENCRYPTION_KEYS = [new]
    assert read(scenario.a).reveal() == SECRET
    from skeleton.system.checks.app_integrations import app_secret_keyring_checks
    from skeleton.system.checks.encryption import KEYRINGS, encrypted_secret_checks

    assert "APP_SECRET_ENCRYPTION_KEYS" in dict(KEYRINGS)
    assert [error for error in encrypted_secret_checks() if "AppSecret" in str(error.obj)] == []
    settings.APP_SECRET_ENCRYPTION_KEYS = ["not-a-key"]
    assert any(error.id == "skeleton.E026" for error in encrypted_secret_checks())
    settings.APP_SECRET_ENCRYPTION_KEYS = []
    assert [error.id for error in app_secret_keyring_checks()] == ["skeleton.E066"]


def test_activation_keeps_working_with_secrets_declared(scenario):
    with acting_as(scenario.admin_a, scenario.a):
        assert activation_revision("example_notes") >= 1
