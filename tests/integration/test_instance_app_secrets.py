"""Secrets of the instance (#1208): written by the platform, read only by the owning app, in any organization.

PostgreSQL with the runtime role. ``example_notes`` declares ``provider_token``; these tests switch
it to ``"scope": "instance"`` (one signing secret of the provider for every organization) and
check the platform page, the reading in the verifier of an inbound webhook and in a job, the
refusals and the audit.
"""

import hashlib
import hmac
import io
import json
import logging
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.service_api.app_secrets import AppSecretService, SealedSecret
from skeleton.service_api.errors import ContextRequired, Forbidden, Unavailable
from skeleton.system.app_secrets import write_instance_secrets, write_secrets
from skeleton.system.models import AppSecret, InstanceAppSecret
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.service_api import acting_as, build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "examples.notes.integrations"
SECRET = "instance-secret-1208"
PASSWORD = "Instance-secrets-Password!1208"


@pytest.fixture(autouse=True)
def instance_scope(settings, monkeypatch):
    """``provider_token`` of the example becomes a secret of the instance for these tests."""
    from skeleton.system import app_registry

    settings.APP_SECRET_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    manifest = app_registry.get_app("example_notes")
    fields = tuple(replace(field, scope="instance") for field in manifest.secret_fields)
    monkeypatch.setitem(app_registry._manifests, "example_notes", replace(manifest, secret_fields=fields))


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="instance-secrets")


@pytest.fixture
def operator():
    user, _ = bootstrap_identity(
        email="instance-secrets-platform@example.test", organization="instance-secrets-p", name="P", password=PASSWORD
    )
    return user


def as_platform(user, fn):
    from uuid import uuid4

    with request_context(actor=user, request_id=uuid4(), source="test:instance-secrets"):
        return fn()


def write(operator, value=SECRET):
    return as_platform(
        operator, lambda: write_instance_secrets("example_notes", user=operator, values={"provider_token": value})
    )


def read(organization, module=APP):
    with system_context(reason="job:example_notes.process_provider", organization_id=organization.pk):
        return as_module(module, AppSecretService().get)(actor=None, name="provider_token")


def login(user, password=PASSWORD):
    client = Client(enforce_csrf_checks=True)
    assert client.get(reverse("account_login")).status_code == 200
    response = client.post(
        reverse("account_login"),
        {"login": user.email, "password": password, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    assert response.status_code == 302
    return client


def secrets_url():
    return reverse("platform:app-secrets", kwargs={"app_label": "example_notes"})


def post(client, **values):
    return client.post(secrets_url(), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, **values})


def test_the_operator_writes_and_replaces_a_secret_that_never_comes_back(scenario, operator, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    client = login(operator)
    detail = client.get(reverse("platform:app", kwargs={"app_label": "example_notes"})).content.decode()
    assert "Segredos da instância" in detail and secrets_url() in detail and "Não definido" in detail
    page = client.get(secrets_url())
    assert page.status_code == 200
    html = page.content.decode()
    assert 'name="provider_token"' in html and 'type="password"' in html and "Não definido." in html
    assert post(client, provider_token=SECRET).status_code == 302
    again = client.get(secrets_url()).content.decode()
    assert SECRET not in again and "Definido." in again
    # Every organization reads the same value; an empty field keeps it, a new one replaces it.
    assert read(scenario.a).reveal() == SECRET and read(scenario.b).reveal() == SECRET
    assert post(client, provider_token="").status_code == 302
    assert read(scenario.a).reveal() == SECRET
    assert post(client, provider_token="instance-replaced").status_code == 302
    assert read(scenario.b).reveal() == "instance-replaced"
    # Stored encrypted, one row, audited without the value, never in a log.
    [record] = InstanceAppSecret.objects.filter(app_label="example_notes")
    with connection.cursor() as cursor:
        cursor.execute("SELECT value FROM sk_system_instanceappsecret WHERE sysid = %s", [record.pk])
        [stored] = cursor.fetchone()
    assert SECRET not in stored and "instance-replaced" not in stored
    from skeleton.audit.models import AuditEvent

    events = as_platform(
        operator, lambda: list(AuditEvent.objects.filter(record_sysid=record.pk).values_list("changes", flat=True))
    )
    assert len(events) == 2 and all(SECRET not in str(e) and "instance-replaced" not in str(e) for e in events)
    output = capfd.readouterr()
    for text in (caplog.text, output.out, output.err):
        assert SECRET not in text and "instance-replaced" not in text


def test_bad_values_and_undeclared_fields_are_refused(operator):
    client = login(operator)
    assert post(client, provider_token="a\nb").status_code == 400
    assert post(client, provider_token="x", other="y").status_code == 400
    with pytest.raises(ValidationError):
        as_platform(operator, lambda: write_instance_secrets("example_notes", user=operator, values={"other": "x"}))
    assert not InstanceAppSecret.objects.filter(app_label="example_notes").exists()


def test_an_app_without_secrets_of_the_instance_has_no_page(operator, monkeypatch):
    from skeleton.system import app_registry

    manifest = app_registry.get_app("example_notes")
    fields = tuple(replace(field, scope="organization") for field in manifest.secret_fields)
    monkeypatch.setitem(app_registry._manifests, "example_notes", replace(manifest, secret_fields=fields))
    client = login(operator)
    assert client.get(secrets_url()).status_code == 404
    assert (
        "Segredos da instância"
        not in client.get(reverse("platform:app", kwargs={"app_label": "example_notes"})).content.decode()
    )


def test_an_organization_administrator_never_writes_a_secret_of_the_instance(scenario):
    # Neither on the platform service nor on the organization's configuration screen.
    with acting_as(scenario.admin_a, scenario.a), pytest.raises(PermissionDenied):
        write_instance_secrets("example_notes", user=scenario.admin_a, values={"provider_token": SECRET})
    with acting_as(scenario.admin_a, scenario.a), pytest.raises(ValidationError):
        write_secrets("example_notes", user=scenario.admin_a, values={"provider_token": SECRET})
    from tests.support import login as tenant_login

    client = tenant_login(scenario.admin_a, password=scenario.password)
    url = f"/o/{scenario.a.pk}/apps/example_notes/configuration/"
    page = client.get(url)
    assert page.status_code == 200 and "secret_provider_token" not in page.content.decode()
    form = page.context["form"]
    data = {
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        "revision": form.initial["revision"],
        "heading": "Anotações",
        "secret_provider_token": SECRET,
    }
    if form.initial["enabled"]:
        data["enabled"] = "on"
    assert client.post(url, data).status_code == 400
    # The platform page answers only to the platform.
    assert client.get(secrets_url()).status_code in (302, 403, 404)
    assert not InstanceAppSecret.objects.exists()
    with system_context(reason="test:instance-secrets", organization_id=scenario.a.pk):
        assert not AppSecret.objects.exists()


def test_only_the_owning_app_reads_and_only_in_a_system_context_of_an_organization(scenario, operator, monkeypatch):
    write(operator)
    value = read(scenario.a)
    assert isinstance(value, SealedSecret) and value.reveal() == SECRET and SECRET not in repr(value)
    with system_context(reason="test:no-organization"), pytest.raises(ContextRequired):
        as_module(APP, AppSecretService().get)(actor=None, name="provider_token")
    with pytest.raises(Forbidden) as not_app:
        read(scenario.a, module="tests.integration.test_instance_app_secrets")
    assert not_app.value.code == "caller_not_app"
    # A request never reads it; in an organization the app must be enabled.
    with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ContextRequired):
        as_module(APP, AppSecretService().get)(actor=actor, name="provider_token")
    with scenario.application_disabled(), pytest.raises(Unavailable):
        read(scenario.a)
    # Another app declaring a secret of the same name reads its own, never the example's.
    from skeleton.service_api import outbound
    from skeleton.system import app_registry

    other = replace(app_registry.get_app("example_notes"), app_label="other_notes")
    monkeypatch.setitem(app_registry._manifests, "other_notes", other)
    monkeypatch.setattr(app_registry, "registered_app_of_module", lambda module: "other_notes")
    monkeypatch.setattr(outbound, "_require_enabled", lambda label: None)
    assert read(scenario.a) is None


def test_the_verifier_of_an_inbound_webhook_reads_the_secret_of_the_instance(scenario, operator):
    write(operator)
    data = json.dumps({"id": "evt-1208", "type": "read.requested"}).encode()

    def call(organization, secret):
        signature = hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
        return Client(enforce_csrf_checks=True).post(
            f"/hooks/{organization.pk}/example_notes/provider/",
            data,
            content_type="application/json",
            HTTP_X_NOTES_SIGNATURE=signature,
        )

    # The same secret of the provider verifies the calls to every organization.
    assert call(scenario.a, SECRET).status_code == 200
    assert call(scenario.b, SECRET).status_code == 200
    assert call(scenario.a, "wrong-secret").status_code == 401


def test_the_keyring_rotates_the_secrets_of_the_instance(scenario, operator, settings):
    old = settings.APP_SECRET_ENCRYPTION_KEYS[0]
    write(operator)
    new = Fernet.generate_key().decode()
    settings.APP_SECRET_ENCRYPTION_KEYS = [new, old]
    output = io.StringIO()
    call_command("rotate_encryption_keys", keyring="APP_SECRET_ENCRYPTION_KEYS", stdout=output)
    assert "sk_system.InstanceAppSecret.value: rotated 1" in output.getvalue()
    settings.APP_SECRET_ENCRYPTION_KEYS = [new]
    assert read(scenario.a).reveal() == SECRET
    from skeleton.system.checks.encryption import stored_secrets_without_keys

    settings.APP_SECRET_ENCRYPTION_KEYS = []
    assert any("InstanceAppSecret" in message for message in stored_secrets_without_keys())
