"""A divergent catalogue digest accepted by the platform administrator (#1139)."""

from types import SimpleNamespace

import pytest
from django.test import Client

from skeleton.accounts.services import bootstrap_identity
from skeleton.system.deployment_client import AgentError, sanitize_details
from skeleton.system.models import DeploymentOperation

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Digest-override-password!31"
EXPECTED = "e" * 64
FOUND = "f0" * 32
PLAN_ID = "4b0a3c5e-9d1f-4c2a-8e7b-1f2a3b4c5d6e"
CONFLICT = {
    "code": "catalogue_artifact_hash_conflict",
    "component": "org.test.notes",
    "version": "1.2.0",
    "publisher": "org.test",
    "expected_digest": EXPECTED,
    "found_digest": FOUND,
    "size": 2048,
    "source_id": "main",
    "overridable": True,
}
ACCEPT = {
    "retry": "fetch",
    "component_id": "org.test.notes",
    "version": "1.2.0",
    "source_id": "main",
    "publisher": "org.test",
    "expected_digest": EXPECTED,
    "found_digest": FOUND,
    "confirm": FOUND[:12],
}


def platform_client():
    user, _ = bootstrap_identity(
        email="digest-override@example.test", organization="digest-override", name="Digest", password=PASSWORD
    )
    client = Client()
    assert client.post("/accounts/login/", {"login": user.email, "password": PASSWORD}).status_code == 302
    return client, user


def conflict_error():
    return AgentError("catalogue_artifact_hash_conflict", 409, sanitize_details([CONFLICT]))


def agent(monkeypatch, **methods):
    from skeleton.system import releases
    from skeleton.web.platform import updates as release_admin

    calls = []

    def recorded(name, answer):
        def method(*args, **kwargs):
            calls.append((name, args, kwargs))
            return answer(*args, **kwargs) if callable(answer) else answer

        return method

    methods.setdefault("preview", {"id": PLAN_ID, "state": "preparing"})
    fake = SimpleNamespace(
        inventory=lambda: {"apps": [], "core": {"version": "0.20.0"}},
        **{name: recorded(name, answer) for name, answer in methods.items()},
    )
    monkeypatch.setattr(release_admin, "agent_client", lambda: fake)
    monkeypatch.setattr(releases, "agent_client", lambda: fake)
    return calls


def test_client_keeps_the_divergent_digest_shape():
    details = sanitize_details([{**CONFLICT, "secret": "x"}, {**CONFLICT, "found_digest": "not-hex", "size": "big"}])
    assert details[0] == CONFLICT
    assert "found_digest" not in details[1] and "size" not in details[1]


def test_fetch_with_a_divergent_digest_shows_both_digests_and_the_confirmation(monkeypatch):
    def fetch_release(**identifiers):
        raise conflict_error()

    agent(monkeypatch, fetch_release=fetch_release)
    client, _ = platform_client()
    response = client.post(
        "/platform/updates/fetch/", {"component_id": "org.test.notes", "version": "1.2.0", "source_id": "main"}
    )
    assert response.status_code == 409
    page = response.content.decode()
    assert EXPECTED in page and FOUND in page
    assert 'action="/platform/updates/accept-digest/"' in page
    assert f'name="found_digest" value="{FOUND}"' in page
    assert 'name="confirm"' in page


@pytest.mark.parametrize("confirm", ["", FOUND[:11], "0" * 12, EXPECTED[:12]])
def test_a_wrong_confirmation_sends_nothing_to_the_agent(monkeypatch, confirm):
    calls = agent(monkeypatch, fetch_release=lambda *a, **k: pytest.fail("Sent without confirmation."))
    client, _ = platform_client()
    response = client.post("/platform/updates/accept-digest/", {**ACCEPT, "confirm": confirm})
    assert response.status_code == 400
    assert "12 primeiros caracteres" in response.content.decode() or confirm == ""
    assert calls == []


@pytest.mark.parametrize(
    "change",
    [{"found_digest": "x" * 64}, {"expected_digest": FOUND}, {"retry": "other"}, {"source_id": "Main Source"}],
    ids=["found", "same-digests", "retry", "source"],
)
def test_a_tampered_confirmation_is_refused(monkeypatch, change):
    calls = agent(monkeypatch, fetch_release=lambda *a, **k: pytest.fail("Tampered form reached the agent."))
    client, _ = platform_client()
    response = client.post(
        "/platform/updates/accept-digest/", {**ACCEPT, **change, "confirm": (change.get("found_digest") or FOUND)[:12]}
    )
    assert response.status_code == 400
    assert calls == []


def test_accepting_fetches_again_with_the_digest_and_alerts_the_platform(monkeypatch):
    from skeleton.notifications.models import PlatformNotification
    from skeleton.notifications.platform_alerts import UPDATE_DIGEST_ACCEPTED
    from skeleton.tenancy.context import system_context

    artifact = {"digest": FOUND, "kind": "app", "manifest": {"app_id": "org.test.notes", "version": "1.2.0"}}
    calls = agent(monkeypatch, fetch_release=artifact)
    client, user = platform_client()
    response = client.post("/platform/updates/accept-digest/", ACCEPT)
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert calls == [
        ("fetch_release", ("org.test.notes", "1.2.0", "main"), {"accept_digest": FOUND, "actor_id": user.pk}),
        ("preview", ("install",), {"artifacts": [FOUND], "app_ids": []}),
    ]
    with system_context(reason="test:digest-alert"):
        assert PlatformNotification.objects.filter(type_code=UPDATE_DIGEST_ACCEPTED).count() == 1
    assert not DeploymentOperation.objects.exists()


def test_accepting_inside_a_plan_keeps_the_digests_so_far(monkeypatch):
    calls = agent(monkeypatch, fetch_release={"digest": FOUND, "kind": "app", "manifest": {}})
    client, _ = platform_client()
    response = client.post(
        "/platform/updates/accept-digest/", {**ACCEPT, "action": "core_update", "artifacts": "c" * 64}
    )
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert calls[-1] == ("preview", ("core_update",), {"artifacts": ["c" * 64, FOUND], "app_ids": []})


def test_the_agent_finding_another_digest_shows_it_again_and_installs_nothing(monkeypatch):
    newer = {**CONFLICT, "found_digest": "a" * 64}

    def fetch_release(*args, **kwargs):
        raise AgentError("catalogue_artifact_hash_conflict", 409, sanitize_details([newer]))

    agent(monkeypatch, fetch_release=fetch_release)
    client, _ = platform_client()
    response = client.post("/platform/updates/accept-digest/", ACCEPT)
    assert response.status_code == 409
    page = response.content.decode()
    assert "a" * 64 in page and "outro digest" in page


def test_accepting_for_a_catalogue_set_asks_the_set_again(monkeypatch):
    calls = agent(monkeypatch, preview_set={"id": PLAN_ID, "state": "preparing"})
    client, user = platform_client()
    response = client.post(
        "/platform/updates/accept-digest/",
        {
            **ACCEPT,
            "retry": "set",
            "set_kind": "app_install",
            "set_component_id": "org.test.notes",
            "set_version": "1.2.0",
            "set_source_id": "main",
            "accepted": f"org.test.base|2.0.0|{'b' * 64}",
        },
    )
    assert response.status_code == 302
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert calls == [
        (
            "preview_set",
            (),
            {
                "kind": "app_install",
                "component_id": "org.test.notes",
                "version": "1.2.0",
                "source_id": "main",
                "accept_digests": [
                    {"component_id": "org.test.base", "version": "2.0.0", "digest": "b" * 64},
                    {"component_id": "org.test.notes", "version": "1.2.0", "digest": FOUND},
                ],
                "actor_id": str(user.pk),
            },
        )
    ]


def test_a_set_preparation_failed_on_a_divergent_digest_offers_the_confirmation(monkeypatch):
    status = {
        "id": PLAN_ID,
        "state": "failed",
        "error": "catalogue_artifact_hash_conflict",
        "details": [CONFLICT],
        "request": {
            "action": "install",
            "artifacts": [],
            "set": {"kind": "app_install", "component_id": "org.test.notes", "version": "1.2.0", "source_id": "main"},
        },
    }
    agent(monkeypatch, plan=status)
    client, _ = platform_client()
    response = client.get(f"/platform/updates/plan/{PLAN_ID}/")
    assert response.status_code == 409
    page = response.content.decode()
    assert 'name="retry" value="set"' in page and 'name="set_kind" value="app_install"' in page


def test_accept_digest_requires_csrf(monkeypatch):
    agent(monkeypatch, fetch_release=lambda *a, **k: pytest.fail("Request without CSRF reached the agent."))
    client, _ = platform_client()
    client.handler.enforce_csrf_checks = True
    assert client.post("/platform/updates/accept-digest/", ACCEPT).status_code == 403


def test_installed_app_shows_the_accepted_digest_marker():
    from skeleton.web.platform.updates import app_rows

    rows = app_rows(
        {
            "apps": [
                {
                    "manifest": {"app_id": "org.test.notes", "name": "Notes", "version": "1.2.0"},
                    "state": "installed",
                    "digest": FOUND,
                    "digest_override": {"expected": EXPECTED, "accepted": FOUND, "actor_sysid": None, "at": "now"},
                },
                {
                    "manifest": {"app_id": "org.test.other", "name": "Other", "version": "1.0.0"},
                    "state": "installed",
                    "digest": EXPECTED,
                    "digest_override": {"expected": "bad", "accepted": FOUND},
                },
            ]
        },
        {},
    )
    assert rows[0]["digest_override"] == {"expected": EXPECTED, "accepted": FOUND, "at": "now"}
    assert rows[1]["digest_override"] is None
