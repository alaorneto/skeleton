"""Trusted app publishers in /platform/updates/publishers/ (#1042): two steps, write-only key."""

import hashlib
import logging
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.urls import reverse

from skeleton.accounts.platform import grant_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.system.releases import public_key_fingerprint
from skeleton.tenancy.context import request_context, system_context
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Trusted-publishers-Password!1042"
CONFIG_FINGERPRINT = "c" * 64


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="publishers@example.test", organization="publishers", name="Publishers", password=PASSWORD
    )
    return user


@pytest.fixture
def key():
    private = Ed25519PrivateKey.generate()
    public = private.public_key()
    der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return {
        "private_pem": private.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
        "public_pem": public.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode(),
        "fingerprint": hashlib.sha256(der).hexdigest(),
    }


class PublishersAgent:
    """The agent's publishers API, recorded; ``refuse`` makes add_publisher fail with that code."""

    def __init__(self, *, enabled=True, managed=(), history=(), refuse=None, error=None):
        self.calls, self.refuse = [], refuse
        self.listing = {
            "publishers": [
                {
                    "id": "skeleton",
                    "origin": "config",
                    "fingerprint": CONFIG_FINGERPRINT,
                    "added_by": None,
                    "added_at": None,
                    "sources": ["official"],
                },
                *managed,
            ],
            "history": list(history),
            "enabled": enabled,
            "limit": 16,
            "error": error,
        }

    def publishers(self):
        return self.listing

    def add_publisher(self, **values):
        self.calls.append(("add", values))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return self.listing

    def remove_publisher(self, publisher_id, *, actor_id):
        self.calls.append(("remove", publisher_id, actor_id))
        return self.listing


def publishers_agent(monkeypatch, **options):
    from skeleton.system import releases

    double = PublishersAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


URL = "platform:updates-publishers"


def review(client, key, publisher_id="acme"):
    return client.post(reverse(URL), {"step": "review", "publisher_id": publisher_id, "public_key": key["public_pem"]})


def confirm(client, key, publisher_id="acme", **changes):
    data = {
        "step": "confirm",
        "publisher_id": publisher_id,
        "public_key": key["public_pem"],
        "fingerprint": key["fingerprint"],
        "checked": "on",
        **changes,
    }
    return client.post(reverse(URL), {name: value for name, value in data.items() if value is not None})


def test_the_web_computes_the_agent_fingerprint(key):
    assert public_key_fingerprint(key["public_pem"]) == (key["public_pem"], key["fingerprint"])


def test_page_lists_origins_fingerprints_sources_and_history(admin, monkeypatch, key):
    managed = {
        "id": "acme",
        "origin": "managed",
        "fingerprint": key["fingerprint"],
        "added_by": str(admin.pk),
        "added_at": "2026-11-30T10:00:00+00:00",
        "sources": ["acme-apps"],
    }
    history = [{"at": "2026-11-30T10:00:00+00:00", "actor_id": str(admin.pk), "action": "add", "id": "acme"}]
    publishers_agent(monkeypatch, managed=[managed], history=[{**history[0], "fingerprint": key["fingerprint"]}])
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(URL + "-panel"))
    assert response.status_code == 200
    body = response.content.decode()
    assert "arquivo do agente" in body and "cadastrado aqui (só aplicativos)" in body
    assert CONFIG_FINGERPRINT in body and key["fingerprint"] in body and "acme-apps" in body
    assert admin.email in body and "-----BEGIN" not in body
    assert reverse("platform:updates-publishers-remove") + "?publisher_id=acme" in body
    assert "?publisher_id=skeleton" not in body  # The agent file's publisher is never withdrawn here.
    assert response.context["publisher_form"] is not None
    assert 'autocomplete="off"' in body


def test_register_shows_the_fingerprint_then_needs_the_explicit_check(admin, monkeypatch, key, caplog):
    double = publishers_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = review(client, key)
    assert response.status_code == 200 and double.calls == []
    assert key["fingerprint"] in response.content.decode()
    assert response.context["review"]["fingerprint"] == key["fingerprint"]
    assert confirm(client, key, checked=None).status_code == 400
    assert double.calls == []
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = confirm(client, key)
    assert response.status_code == 302 and response["Location"] == reverse(URL)
    assert double.calls == [
        (
            "add",
            {"id": "acme", "public_key": key["public_pem"], "fingerprint": key["fingerprint"], "actor_id": admin.pk},
        )
    ]
    events = [record for record in caplog.records if getattr(record, "event", "") == "deployment.publisher_added"]
    assert len(events) == 1 and events[0].reason_code == "acme" and events[0].outcome == key["fingerprint"]
    assert all("BEGIN" not in record.getMessage() for record in caplog.records)


def test_confirmation_rechecks_whether_the_id_became_reserved(admin, monkeypatch, key):
    agent = publishers_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert review(client, key).status_code == 200
    agent.listing["publishers"].append({"id": "acme", "origin": "config"})
    assert confirm(client, key).status_code == 400
    assert not agent.calls


def test_a_fingerprint_that_is_not_the_key_never_reaches_the_agent(admin, monkeypatch, key):
    double = publishers_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = confirm(client, key, fingerprint="0" * 64)
    assert response.status_code == 400 and "impressão digital confirmada" in response.content.decode()
    assert double.calls == []


def test_private_rsa_and_malformed_keys_and_bad_ids_are_refused(admin, monkeypatch, key):
    double = publishers_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    rsa_public = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    cases = [
        ({"public_key": key["private_pem"]}, "Esta é uma chave privada"),
        ({"public_key": rsa_public}, "não é Ed25519"),
        ({"public_key": "not a key"}, "Chave pública inválida"),
        ({"publisher_id": "Acme Corp"}, "Identificador inválido"),
        ({"publisher_id": "skeleton"}, "já está aprovado no arquivo do agente"),
    ]
    for changes, message in cases:
        data = {"step": "review", "publisher_id": "acme", "public_key": key["public_pem"], **changes}
        response = client.post(reverse(URL), data)
        body = response.content.decode()
        assert response.status_code == 400 and message in body, changes
        assert "PRIVATE KEY" not in body and "MC4CAQAw" not in body  # Never echoed back.
    assert double.calls == []


def test_agent_refusal_is_translated(admin, monkeypatch, key):
    publishers_agent(monkeypatch, refuse="publisher_exists")
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = confirm(client, key)
    assert response.status_code == 400 and "já está cadastrado" in response.content.decode()


def test_disabled_by_the_operator_shows_the_list_read_only(admin, monkeypatch, key):
    managed = {"id": "acme", "origin": "managed", "fingerprint": key["fingerprint"], "sources": []}
    double = publishers_agent(monkeypatch, enabled=False, managed=[managed])
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(URL + "-panel"))
    body = response.content.decode()
    assert response.context["publisher_form"] is None and "platform_publishers: false" in body
    assert "?publisher_id=acme" not in body
    assert review(client, key).status_code == 400 and confirm(client, key).status_code == 400
    assert double.calls == []


def test_an_invalid_file_on_the_agent_is_said(admin, monkeypatch):
    publishers_agent(monkeypatch, error="invalid_managed_publishers")
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse(URL + "-panel")).content.decode()
    assert "Restaurar a última versão válida" in body  # #1235: the page offers it, never the server.
    assert reverse("platform:updates-publishers-restore") in body and "publishers.json" not in body


def test_withdraw_is_confirmed_and_warns_about_installed_apps(admin, monkeypatch):
    double = publishers_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates-publishers-remove") + "?publisher_id=acme")
    assert page.status_code == 200 and "continuam rodando" in page.content.decode()
    assert client.get(reverse("platform:updates-publishers-remove") + "?publisher_id=../x").status_code == 404
    response = client.post(reverse("platform:updates-publishers-remove"), {"publisher_id": "acme"})
    assert response.status_code == 302 and double.calls == [("remove", "acme", admin.pk)]


def test_unavailable_agent_shows_the_standard_notice(admin, monkeypatch):
    from skeleton.system import releases

    def unavailable():
        raise releases.DeploymentUnavailable("not configured")

    monkeypatch.setattr(releases, "agent_client", unavailable)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse(URL + "-panel"))
    assert response.status_code == 200 and "não está disponível" in response.content.decode()


def test_changes_need_csrf_recent_authentication_and_the_capability(admin, monkeypatch, key):
    double = publishers_agent(monkeypatch)
    strict = support.login(admin, password=PASSWORD)
    data = {
        "step": "confirm",
        "publisher_id": "acme",
        "public_key": key["public_pem"],
        "fingerprint": key["fingerprint"],
        "checked": "on",
    }
    assert strict.post(reverse(URL), data).status_code == 403
    assert strict.post(reverse("platform:updates-publishers-remove"), {"publisher_id": "acme"}).status_code == 403
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(reverse(URL), {**data, "csrfmiddlewaretoken": strict.cookies["csrftoken"].value})
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    with system_context(reason="test:publishers-auditor"):
        auditor = create_identity(email="publishers-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:publishers"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.get(reverse(URL)).status_code == 403
    assert denied.post(reverse(URL), data).status_code == 403
    assert double.calls == []
