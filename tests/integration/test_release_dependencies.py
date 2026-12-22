"""Platform updates: dependency problems, catalogue suggestions and the add-to-plan flow."""

from types import SimpleNamespace

import pytest
from django.test import Client

from skeleton.accounts.services import bootstrap_identity
from skeleton.system.deployment_client import AgentError, sanitize_details
from skeleton.system.models import DeploymentOperation

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Release-dependency-password!31"
BASE_DIGEST = "b" * 64
CONSUMER_DIGEST = "c" * 64
PLAN_ID = "4b0a3c5e-9d1f-4c2a-8e7b-1f2a3b4c5d6e"


def platform_client():
    user, _ = bootstrap_identity(
        email="release-dependencies@example.test", organization="release-deps", name="Deps", password=PASSWORD
    )
    client = Client()
    assert client.post("/accounts/login/", {"login": user.email, "password": PASSWORD}).status_code == 302
    return client


MISSING = {
    "code": "missing_dependency",
    "component": "org.test.consumer",
    "dependency": "org.test.base",
    "required": ">=1.0",
    "suggestions": [{"source_id": "main", "component_id": "org.test.base", "version": "1.2.0", "digest": BASE_DIGEST}],
}


def test_client_keeps_only_the_closed_problem_shape():
    details = sanitize_details(
        [
            {**MISSING, "secret": "never", "suggestions": [{**MISSING["suggestions"][0], "url": "https://x"}]},
            {"code": "dependency_cycle", "component": "a", "path": ["a", "b", "a"]},
            {"component": "missing-code"},
            "not-a-dict",
            {"code": "x" * 101, "component": "too-long-code"},
        ]
    )
    assert details == (
        {**MISSING},
        {"code": "dependency_cycle", "component": "a", "path": ["a", "b", "a"]},
    )
    assert sanitize_details({"code": "x"}) == ()


def test_preview_failure_explains_the_problem_and_offers_the_suggestion(monkeypatch):
    from skeleton.system import releases

    def preview(action, artifacts=None, app_ids=None):
        raise AgentError("dependency_unsatisfied", 409, sanitize_details([MISSING]))

    monkeypatch.setattr(releases, "agent_client", lambda: SimpleNamespace(preview=preview))
    response = platform_client().post("/platform/updates/plan/", {"action": "install", "artifacts": CONSUMER_DIGEST})
    assert response.status_code == 409
    page = response.content.decode()
    assert "org.test.consumer exige org.test.base &gt;=1.0" in page
    assert 'name="suggestion" value="org.test.base|1.2.0|main|0" checked' in page
    assert "Adicionar e conferir" in page
    assert f'name="artifacts" value="{CONSUMER_DIGEST}"' in page
    assert not DeploymentOperation.objects.exists()


@pytest.mark.parametrize("upgrade, expected", [("", "install"), ("1", "update")])
def test_add_dependency_fetches_and_previews_the_combined_plan(monkeypatch, upgrade, expected):
    from skeleton.system import releases
    from skeleton.web.platform import updates as release_admin

    calls = []

    def fetch_release(component_id, version, source_id):
        calls.append(("fetch", component_id, version, source_id))
        return {"digest": BASE_DIGEST, "manifest": {}}

    def preview(action, artifacts=None, app_ids=None):
        calls.append(("preview", action, artifacts))
        return {"id": PLAN_ID, "state": "preparing"}  # Prepared by the agent in a thread (#298).

    agent = SimpleNamespace(fetch_release=fetch_release, preview=preview)
    monkeypatch.setattr(release_admin, "agent_client", lambda: agent)
    monkeypatch.setattr(releases, "agent_client", lambda: agent)
    response = platform_client().post(
        "/platform/updates/plan/add-dependency/",
        {
            "component_id": "org.test.base",
            "version": "1.2.0",
            "source_id": "main",
            "action": "install",
            "artifacts": CONSUMER_DIGEST,
            "upgrade": upgrade,
        },
    )
    assert response.status_code == 302
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert calls == [
        ("fetch", "org.test.base", "1.2.0", "main"),
        ("preview", expected, [CONSUMER_DIGEST, BASE_DIGEST]),
    ]
    assert not DeploymentOperation.objects.exists()  # Created only by Continue, once the plan is ready.


def test_add_dependency_rejects_an_uninstall_plan(monkeypatch):
    from skeleton.web.platform import updates as release_admin

    monkeypatch.setattr(release_admin, "agent_client", lambda: pytest.fail("Invalid plan contacted the agent."))
    response = platform_client().post(
        "/platform/updates/plan/add-dependency/",
        {"component_id": "org.test.base", "version": "1.2.0", "source_id": "main", "action": "uninstall"},
    )
    assert response.status_code == 400


@pytest.mark.parametrize(
    "component, installed, expected",
    [
        ("org.test.new", [], "install"),
        ("org.test.old", ["org.test.old"], "update"),
        ("django-skeleton", [], "core_update"),
    ],
)
def test_fetched_release_asks_for_the_matching_action(monkeypatch, component, installed, expected):
    from skeleton.system import releases
    from skeleton.web.platform import updates as release_admin

    asked = []

    def preview(action, artifacts=None, app_ids=None):
        asked.append((action, artifacts))
        return {"id": PLAN_ID, "state": "preparing"}

    agent = SimpleNamespace(
        fetch_release=lambda **values: {"digest": BASE_DIGEST, "manifest": {"name": component, "version": "1.0.0"}},
        inventory=lambda: {"apps": [{"manifest": {"app_id": app_id}, "state": "installed"} for app_id in installed]},
        preview=preview,
    )
    monkeypatch.setattr(release_admin, "agent_client", lambda: agent)
    monkeypatch.setattr(releases, "agent_client", lambda: agent)
    response = platform_client().post(
        "/platform/updates/fetch/", {"component_id": component, "version": "1.0.0", "source_id": "main"}
    )
    # The agent checks the fetched release at once (#1492), with the operation that fits what is installed.
    assert response.status_code == 302
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert asked == [(expected, [BASE_DIGEST])]
    assert not DeploymentOperation.objects.exists()  # Checking is not approving.


OTHER_DIGEST = "d" * 64
SUITE_PROBLEMS = [
    {
        "code": "incompatible_platform",
        "component": "org.suite.one",
        "required": ">=0.21.0",
        "suggestions": [
            {"source_id": "main", "component_id": "org.suite.one", "version": "2.0.0", "digest": BASE_DIGEST}
        ],
    },
    {
        "code": "incompatible_platform",
        "component": "org.suite.two",
        "required": ">=0.21.0",
        "suggestions": [
            {"source_id": "main", "component_id": "org.suite.two", "version": "2.0.0", "digest": OTHER_DIGEST}
        ],
    },
]


def batch_agent(monkeypatch, calls, *, fail_on=None):
    from skeleton.system import releases
    from skeleton.web.platform import updates as release_admin

    digests = {"org.suite.one": BASE_DIGEST, "org.suite.two": OTHER_DIGEST, "org.test.base": BASE_DIGEST}

    def fetch_release(component_id, version, source_id):
        calls.append(("fetch", component_id, version, source_id))
        if component_id == fail_on:
            raise AgentError("catalogue_unavailable", 409)
        return {"digest": digests[component_id], "manifest": {}}

    def preview(action, artifacts=None, app_ids=None):
        calls.append(("preview", action, artifacts))
        return {"id": PLAN_ID, "state": "preparing"}

    agent = SimpleNamespace(fetch_release=fetch_release, preview=preview)
    monkeypatch.setattr(release_admin, "agent_client", lambda: agent)
    monkeypatch.setattr(releases, "agent_client", lambda: agent)


def test_plan_problems_offer_every_suggestion_as_a_checkbox_in_one_form(monkeypatch):
    from skeleton.system import releases

    def preview(action, artifacts=None, app_ids=None):
        raise AgentError("dependency_unsatisfied", 409, sanitize_details(SUITE_PROBLEMS))

    monkeypatch.setattr(releases, "agent_client", lambda: SimpleNamespace(preview=preview))
    response = platform_client().post(
        "/platform/updates/plan/", {"action": "core_update", "artifacts": CONSUMER_DIGEST}
    )
    assert response.status_code == 409
    page = response.content.decode()
    assert page.count('action="/platform/updates/plan/add-dependency/"') == 1
    assert 'name="suggestion" value="org.suite.one|2.0.0|main|1" checked' in page
    assert 'name="suggestion" value="org.suite.two|2.0.0|main|1" checked' in page
    assert "Adicionar e conferir" in page
    assert 'name="action" value="core_update"' in page


@pytest.mark.parametrize("action, expected", [("core_update", "core_update"), ("install", "update")])
def test_add_dependency_fetches_every_checked_suggestion_and_previews_once(monkeypatch, action, expected):
    calls = []
    batch_agent(monkeypatch, calls)
    response = platform_client().post(
        "/platform/updates/plan/add-dependency/",
        {
            "suggestion": ["org.suite.one|2.0.0|main|1", "org.suite.two|2.0.0|main|1", "org.suite.one|2.0.0|main|1"],
            "action": action,
            "artifacts": CONSUMER_DIGEST,
        },
    )
    assert response.status_code == 302
    assert response["Location"] == f"/platform/updates/plan/{PLAN_ID}/"
    assert calls == [
        ("fetch", "org.suite.one", "2.0.0", "main"),
        ("fetch", "org.suite.two", "2.0.0", "main"),
        ("preview", expected, [CONSUMER_DIGEST, BASE_DIGEST, OTHER_DIGEST]),
    ]
    assert not DeploymentOperation.objects.exists()


def test_add_dependency_without_upgrade_keeps_an_install_plan(monkeypatch):
    calls = []
    batch_agent(monkeypatch, calls)
    response = platform_client().post(
        "/platform/updates/plan/add-dependency/",
        {"suggestion": ["org.test.base|1.2.0|main|0"], "action": "install", "artifacts": CONSUMER_DIGEST},
    )
    assert response.status_code == 302
    assert calls[-1] == ("preview", "install", [CONSUMER_DIGEST, BASE_DIGEST])


def test_add_dependency_keeps_fetched_digests_when_one_fetch_fails(monkeypatch):
    calls = []
    batch_agent(monkeypatch, calls, fail_on="org.suite.two")
    response = platform_client().post(
        "/platform/updates/plan/add-dependency/",
        {
            "suggestion": ["org.suite.one|2.0.0|main|1", "org.suite.two|2.0.0|main|1"],
            "action": "core_update",
            "artifacts": CONSUMER_DIGEST,
        },
    )
    assert response.status_code == 400
    page = response.content.decode()
    assert "Não foi possível buscar org.suite.two 2.0.0" in page
    assert f'name="artifacts" value="{CONSUMER_DIGEST} {BASE_DIGEST}"' in page
    assert [call[0] for call in calls] == ["fetch", "fetch"]  # No preview, nothing applied.
    assert not DeploymentOperation.objects.exists()


@pytest.mark.parametrize(
    "data",
    [
        {"suggestion": [], "action": "core_update", "artifacts": CONSUMER_DIGEST},
        {"suggestion": ["org.suite.one|2.0.0|main|1", "org.suite.one|2.1.0|main|1"], "action": "core_update"},
        {"suggestion": ["org.suite.one|2.0.0|main"], "action": "core_update"},
        {"suggestion": ["x" * 129 + "|2.0.0|main|1"], "action": "core_update"},
        {"suggestion": ["org.suite.one|2.0.0|Main Source|1"], "action": "core_update"},
        {"suggestion": [f"org.suite.n{index}|1.0.0|main|0" for index in range(21)], "action": "install"},
        {"suggestion": ["org.suite.one|2.0.0|main|1"], "action": "uninstall", "app_ids": "org.suite.one"},
        {"suggestion": ["org.suite.one|2.0.0|main|1"], "action": "reinstall", "artifacts": CONSUMER_DIGEST},
    ],
    ids=["empty", "same-component", "malformed", "too-long", "bad-source", "too-many", "uninstall", "reinstall"],
)
def test_add_dependency_refuses_an_invalid_batch_without_contacting_the_agent(monkeypatch, data):
    from skeleton.web.platform import updates as release_admin

    monkeypatch.setattr(release_admin, "agent_client", lambda: pytest.fail("Invalid batch contacted the agent."))
    response = platform_client().post("/platform/updates/plan/add-dependency/", data)
    assert response.status_code == 400
    assert not DeploymentOperation.objects.exists()


def test_add_dependency_batch_requires_csrf(monkeypatch):
    from skeleton.web.platform import updates as release_admin

    monkeypatch.setattr(release_admin, "agent_client", lambda: pytest.fail("Request without CSRF contacted the agent."))
    client = platform_client()
    client.handler.enforce_csrf_checks = True
    response = client.post(
        "/platform/updates/plan/add-dependency/",
        {"suggestion": ["org.suite.one|2.0.0|main|1"], "action": "core_update", "artifacts": CONSUMER_DIGEST},
    )
    assert response.status_code == 403
