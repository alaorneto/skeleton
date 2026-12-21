"""Release packages in /platform/updates/ (#495): planned through the core package they carry."""

import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse

from skeleton.accounts.platform import grant_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.system.releases import plan_artifact
from skeleton.tenancy.context import request_context, system_context
from skeleton.web.platform import updates
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Release-package-Password!495"
RELEASE_DIGEST, CORE_DIGEST = "a" * 64, "b" * 64
PLAN_ID = "11111111-2222-4333-8444-555555555555"


def release_result(target="cp314-linux-x86_64"):
    return {
        "digest": RELEASE_DIGEST,
        "kind": "release",
        "manifest": {"kind": "release", "name": "Skeleton", "version": "0.6.0"},
        "core": {"digest": CORE_DIGEST, "manifest": {"kind": "core", "version": "0.6.0"}},
        "target": target,
        "agent": {"version": "0.6.0"},
    }


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="release-package@example.test", organization="release-package", name="Release", password=PASSWORD
    )
    return user


def post_upload(client, monkeypatch, result):
    calls = []

    def upload(path):
        calls.append(path)
        return result

    def preview(action, artifacts=None, app_ids=None):
        calls.append(("preview", action, artifacts))
        return {"id": PLAN_ID, "state": "preparing"}

    from skeleton.system import releases

    double = SimpleNamespace(upload=upload, preview=preview, inventory=lambda: {"apps": []})
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    package = SimpleUploadedFile("release.skapp", b"PK\x05\x06" + b"\0" * 18, content_type="application/octet-stream")
    return client.post(reverse("platform:updates-upload"), {"package": package}), calls


def test_plan_artifact_of_each_kind():
    assert plan_artifact(release_result()) == (CORE_DIGEST, "core_update")
    assert plan_artifact({"digest": RELEASE_DIGEST, "kind": "app", "manifest": {}}) == (RELEASE_DIGEST, None)
    assert plan_artifact({"digest": RELEASE_DIGEST, "manifest": {}}) == (RELEASE_DIGEST, None)


def test_release_upload_goes_straight_to_the_preview_of_the_core(admin, monkeypatch):
    client = support.login(admin, password=PASSWORD, csrf=False)
    response, calls = post_upload(client, monkeypatch, release_result())
    # Nothing is missing (#1492): straight to the preview, without a page that only asks to go on.
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert calls[1:] == [("preview", "core_update", [CORE_DIGEST])]


def test_release_without_this_target_warns_about_the_operator_lock(admin, monkeypatch):
    client = support.login(admin, password=PASSWORD, csrf=False)
    response, _ = post_upload(client, monkeypatch, release_result(target=None))
    assert response.status_code == 200
    assert "Valem o lock e o wheelhouse configurados no agente." in response.content.decode()


def test_app_upload_keeps_the_install_plan(admin, monkeypatch):
    client = support.login(admin, password=PASSWORD, csrf=False)
    app = {"digest": RELEASE_DIGEST, "kind": "app", "manifest": {"name": "Notes", "version": "1.0.0"}}
    response, calls = post_upload(client, monkeypatch, app)
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert calls[1:] == [("preview", "install", [RELEASE_DIGEST])]


def test_upload_still_requires_the_release_capability(admin, monkeypatch):
    with system_context(reason="test:release-package-auditor"):
        auditor = create_identity(email="release-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:release-package"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    client = support.login(auditor, password=PASSWORD, csrf=False)
    response, calls = post_upload(client, monkeypatch, release_result())
    assert response.status_code == 403 and calls == []


def test_plan_details_list_dropped_dependencies():
    plan = {"components": [], "files": [], "resources": [], "presentation_changes": [], "migrations": []}
    assert "deixam de ser instaladas" not in render_to_string(
        "skeleton/web/platform/updates/plan-details.html", {"plan": plan}
    )
    text = render_to_string(
        "skeleton/web/platform/updates/plan-details.html", {"plan": {**plan, "dropped_dependencies": ["redis"]}}
    )
    assert "Dependências que deixam de ser instaladas" in text and "<code>redis</code>" in text


def agent_double(monkeypatch, *, self_update=True, calls=None):
    calls = [] if calls is None else calls

    def update_agent(digest, *, actor_id):
        calls.append((digest, actor_id))
        return {"state": "restarting", "version": "0.7.0"}

    inventory = {
        "generation": 1,
        "apps": [],
        "core": {"version": "0.6.0"},
        "agent": {"version": "0.6.0", "self_update": self_update},
    }
    client = SimpleNamespace(
        update_agent=update_agent,
        inventory=lambda: inventory,
        upload=lambda path: offer(),
        cluster=lambda: {"mode": "single"},
        update_status=lambda: {},
    )
    from skeleton.system import releases

    monkeypatch.setattr(releases, "agent_client", lambda: client)
    monkeypatch.setattr(updates, "agent_client", lambda: client)
    return calls


def offer():
    return {**release_result(), "agent": {"version": "0.7.0", "update_required": True}}


def test_installed_versions_show_the_agent(admin, monkeypatch):
    agent_double(monkeypatch, self_update=False)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = support.with_regions(client, reverse("platform:updates"))
    assert "Agente de deployment" in body and "Atualização do agente" in body and "Manual" in body
    assert "docs/deployment.md#atualizar-o-agente" in body and "veja o guia" in body


def test_release_upload_offers_the_agent_update(admin, monkeypatch):
    agent_double(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    package = SimpleUploadedFile("release.skapp", b"PK\x05\x06" + b"\0" * 18)
    body = client.post(reverse("platform:updates-upload"), {"package": package}).content.decode()
    assert "Atualizar agente" in body and reverse("platform:updates-agent") in body
    agent_double(monkeypatch, self_update=False)
    package = SimpleUploadedFile("release.skapp", b"PK\x05\x06" + b"\0" * 18)
    body = client.post(reverse("platform:updates-upload"), {"package": package}).content.decode()
    assert "Atualizar agente" not in body and "docker compose pull agent" in body


def test_agent_update_posts_the_digest_and_redirects(admin, monkeypatch):
    calls = agent_double(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-agent"), {"release": RELEASE_DIGEST})
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
    assert calls == [(RELEASE_DIGEST, admin.pk)]
    assert client.post(reverse("platform:updates-agent"), {"release": "../x"}).status_code == 400
    assert client.get(reverse("platform:updates-agent")).status_code == 405
    assert len(calls) == 1


def test_agent_update_needs_csrf_recent_authentication_and_the_capability(admin, monkeypatch):
    calls = agent_double(monkeypatch)
    strict = support.login(admin, password=PASSWORD)
    assert strict.post(reverse("platform:updates-agent"), {"release": RELEASE_DIGEST}).status_code == 403
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(
        reverse("platform:updates-agent"),
        {"release": RELEASE_DIGEST, "csrfmiddlewaretoken": strict.cookies["csrftoken"].value},
    )
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    with system_context(reason="test:agent-update-auditor"):
        auditor = create_identity(email="agent-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:agent-update"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.post(reverse("platform:updates-agent"), {"release": RELEASE_DIGEST}).status_code == 403
    assert calls == []


class SourcesAgent:
    """The agent's sources API, recorded; ``refuse`` makes set_source fail with that code."""

    def __init__(self, *, publishers=("skeleton", "acme"), rows=(), refuse=None):
        self.calls, self.refuse = [], refuse
        self.listing = {"sources": list(rows), "publishers": list(publishers), "private_available": False, "limit": 16}

    def sources(self):
        return self.listing

    def set_source(self, **values):
        self.calls.append(("set", values))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return self.listing

    def remove_source(self, source_id, *, actor_id):
        self.calls.append(("remove", source_id, actor_id))
        return self.listing


def sources_agent(monkeypatch, **options):
    from skeleton.system import releases

    double = SourcesAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    return double


def test_sources_page_suggests_the_upstream_repository(admin, monkeypatch):
    sources_agent(monkeypatch, rows=[{"id": "local", "type": "path", "channels": ["stable"], "origin": "config"}])
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse("platform:updates-sources-panel"))
    assert response.status_code == 200
    form = response.context["source_form"]
    assert form.initial["repository"] == "alaorneto/skeleton" and form.initial["source_id"] == "skeleton"
    body = response.content.decode()
    assert "arquivo do agente" in body and "na aba Publicadores" in body
    assert [choice for choice, _ in form.fields["publisher"].choices] == ["skeleton", "acme"]
    assert "private" not in form.fields


def test_sources_page_without_publishers_explains_what_to_do(admin, monkeypatch):
    sources_agent(monkeypatch, publishers=())
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-sources-panel")).content.decode()
    assert "Nenhum publicador aprovado" in body and "aba Publicadores" in body


def test_save_and_remove_a_source(admin, monkeypatch):
    double = sources_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    data = {"source_id": "fork", "repository": "acme/skeleton", "publisher": "acme", "channel": "stable"}
    response = client.post(reverse("platform:updates-sources"), data)
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-sources")
    assert double.calls == [
        (
            "set",
            {
                "id": "fork",
                "github": "acme/skeleton",
                "publisher": "acme",
                "channels": ["stable"],
                "private": False,
                "actor_id": admin.pk,
                "token": None,
                "remove_token": False,
            },
        )
    ]
    response = client.post(reverse("platform:updates-sources-remove"), {"source_id": "fork"})
    assert response.status_code == 302 and double.calls[-1] == ("remove", "fork", admin.pk)


@pytest.mark.parametrize(
    "changes",
    [
        {"repository": "https://github.com/acme/skeleton"},
        {"repository": "acme/skeleton/extra"},
        {"repository": "acme/../x"},
        {"publisher": "evil"},
        {"source_id": "Fork"},
    ],
)
def test_invalid_forms_never_reach_the_agent(admin, monkeypatch, changes):
    double = sources_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    data = {"source_id": "fork", "repository": "acme/skeleton", "publisher": "acme", "channel": "stable", **changes}
    assert client.post(reverse("platform:updates-sources"), data).status_code == 400
    assert double.calls == []


def test_agent_refusal_is_translated(admin, monkeypatch):
    sources_agent(monkeypatch, refuse="publisher_not_approved")
    client = support.login(admin, password=PASSWORD, csrf=False)
    data = {"source_id": "fork", "repository": "acme/skeleton", "publisher": "acme", "channel": "stable"}
    response = client.post(reverse("platform:updates-sources"), data, follow=True)
    assert "não está aprovado" in response.content.decode()


def test_unavailable_agent_shows_the_standard_notice(admin, monkeypatch):
    from skeleton.system import releases

    def unavailable():
        raise releases.DeploymentUnavailable("not configured")

    monkeypatch.setattr(releases, "agent_client", unavailable)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse("platform:updates-sources-panel"))
    assert response.status_code == 200 and "não está disponível" in response.content.decode()


def test_source_changes_need_csrf_recent_authentication_and_the_capability(admin, monkeypatch):
    double = sources_agent(monkeypatch)
    data = {"source_id": "fork", "repository": "acme/skeleton", "publisher": "acme", "channel": "stable"}
    strict = support.login(admin, password=PASSWORD)
    for name in ("platform:updates-sources", "platform:updates-sources-remove"):
        assert strict.post(reverse(name), data).status_code == 403
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(
        reverse("platform:updates-sources"), {**data, "csrfmiddlewaretoken": strict.cookies["csrftoken"].value}
    )
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    with system_context(reason="test:sources-auditor"):
        auditor = create_identity(email="sources-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:sources"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.get(reverse("platform:updates-sources")).status_code == 403
    assert denied.post(reverse("platform:updates-sources"), data).status_code == 403
    assert double.calls == []


STATUS = {
    "checked_at": "2026-11-15T12:00:00+00:00",
    "sources": [
        {"id": "official", "state": "available", "error_code": None},
        {"id": "fork", "state": "unavailable", "error_code": "github_rate_limited"},
    ],
    "releases": [
        {
            "source_id": "official",
            "component_id": "django-skeleton",
            "version": "0.8.0",
            "state": "available",
            "notes": "",
        }
    ],
    "paths": [
        {
            "component_id": "django-skeleton",
            "kind": "core",
            "installed": "0.5.2",
            "latest": "0.7.1",
            "steps": [{"version": "0.6.4", "source_id": "official"}, {"version": "0.7.1", "source_id": "official"}],
            "blocked": None,
        },
        {
            "component_id": "org.example.notes",
            "kind": "app",
            "installed": "1.0.0",
            "latest": "1.4.0",
            "steps": [],
            "blocked": "missing_intermediate_release",
        },
        {
            "component_id": "org.example.calc",
            "kind": "app",
            "installed": "2.0.0",
            "latest": "3.0.0",
            "steps": [],
            "blocked": "incompatible_runtime",
        },
        {
            "component_id": "org.example.done",
            "kind": "app",
            "installed": "1.0.0",
            "latest": None,
            "steps": [],
            "blocked": None,
        },
    ],
}


class PathAgent:
    def __init__(self, status=STATUS, *, agent=None, fetched=None, cluster=None, refuse=None, old_agent=False):
        self.calls, self.status, self.fetched = [], status, fetched
        self.agent = agent or {"version": "0.7.0", "self_update": True}
        self.cluster_status, self.refuse, self.down = cluster or {"mode": "single"}, refuse, False
        self.old_agent, self.check = old_agent, None

    def update_agent(self, digest, *, actor_id):
        self.calls.append(("update_agent", digest))
        if self.refuse:
            from skeleton.system.deployment_client import AgentError

            raise AgentError(self.refuse, 409)
        return {"state": "restarting", "version": (self.fetched or {}).get("agent", {}).get("version", "0.7.1")}

    def update_status(self, **options):
        self.calls.append("update_status")
        if isinstance(self.status, Exception):
            raise self.status
        return {**self.status, "check": self.check} if self.check else self.status

    def check_updates(self):
        self.calls.append("check_updates")
        return {}

    def start_update_check(self):
        self.calls.append("start_update_check")
        if self.old_agent:
            from skeleton.system.deployment_client import AgentError

            raise AgentError("unknown_fields", 400)  # An agent from before #1163.
        self.check = {"state": "running", "started_at": "2026-12-06T12:00:00+00:00", "error_code": None}
        return {"check": self.check}

    def inventory(self):
        self.calls.append("inventory")
        if self.down:
            raise OSError("restarting")
        return {
            "generation": 1,
            "apps": [{"state": "installed", "manifest": {"app_id": "org.example.notes", "name": "Notas"}}],
            "agent": self.agent,
        }

    def fetch_release(self, **identifiers):
        self.calls.append(("fetch_release", identifiers))
        return self.fetched

    def cluster(self):
        from skeleton.system.deployment_client import sanitize_cluster

        # The real client sanitizes ``GET /cluster``: the page only ever sees the closed shape.
        return (
            sanitize_cluster(self.cluster_status)
            if self.cluster_status.get("mode") == "cluster"
            else self.cluster_status
        )

    def preview(self, action, artifacts=None, app_ids=None):
        self.calls.append(("preview", action, artifacts))
        return {"id": "11111111-2222-4333-8444-555555555555", "state": "preparing"}


def path_agent(monkeypatch, **options):
    from skeleton.system import releases

    double = PathAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def test_platform_overview_shows_the_last_check_and_one_step_at_a_time(admin, monkeypatch, subtests):
    double = path_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates")).content.decode()
    with subtests.test("the page itself never asks the agent (#1165)"):
        assert double.calls == [] and reverse("platform:updates-panel-platform") in page
    response = client.get(reverse("platform:updates-panel-platform"), headers={"X-Skeleton-Fragment": "1"})
    body = response.content.decode()
    with subtests.test("no new check"):
        assert "check_updates" not in double.calls and "update_status" in double.calls
    with subtests.test("core steps in order, only the first with a button"):
        card = response.context["core_card"]
        assert [step["version"] for step in card["steps"]] == ["0.6.4", "0.7.1"]
        assert "O núcleo 0.6.4 está disponível" in body and body.count("Conferir a atualização") == 1
        assert body.index("Conferir a atualização") < body.index("Depois: versão 0.7.1")
        assert 'name="version" value="0.6.4"' in body and 'name="source_id" value="official"' in body
    with subtests.test("only the core: apps are counted and linked"):
        assert "org.example.calc" not in body and "2 aplicativos têm atualização" in body
        assert reverse("platform:updates-apps") in body
    with subtests.test("source error text and the published versions"):
        assert "O GitHub limitou as consultas" in body and "Versões do núcleo publicadas nas fontes" in body
        assert "2026-11-15T12:00:00" in body
    with subtests.test("tabs without numbers"):
        assert "1. " not in page.split('class="link-tabs"')[1].split("</nav>")[0]


def test_apps_overview_lists_updates_installs_and_installed(admin, monkeypatch, subtests):
    status = {
        **STATUS,
        "releases": [
            *STATUS["releases"],
            {"source_id": "official", "component_id": "org.example.new", "version": "1.0.0", "state": "available"},
            {"source_id": "official", "component_id": "org.example.new", "version": "1.2.0", "state": "available"},
            {"source_id": "official", "component_id": "org.example.notes", "version": "1.4.0", "state": "available"},
        ],
    }
    double = path_agent(monkeypatch, status=status)
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert client.get(reverse("platform:updates-apps")).status_code == 200 and double.calls == []
    response = client.get(reverse("platform:updates-panel-apps"), headers={"X-Skeleton-Fragment": "1"})
    body = response.content.decode()
    with subtests.test("blocked texts of the installed apps"):
        assert response.status_code == 200 and "check_updates" not in double.calls
        assert "não pode pular direto para 1.4.0" in body
        assert "Notas" in body  # The installed manifest's name.
    with subtests.test("install candidates: the newest of apps not installed"):
        assert response.context["candidates"] == [
            {"component_id": "org.example.new", "version": "1.2.0", "source_id": "official", "notes": ""}
        ]
        assert "Preparar instalação" in body
    with subtests.test("installed apps take their code out without typing an id"):
        assert 'name="action" value="uninstall"' in body and 'name="app_ids" value="org.example.notes"' in body
    with subtests.test("the core is not here"):
        assert "Preparar atualização para 0.6.4" not in body


def test_check_now_starts_the_consultation_and_the_area_follows_it(admin, monkeypatch, subtests):
    """#1163: the POST only starts the consultation; the area page follows it through its status route."""
    double = path_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    overview, status_url = reverse("platform:updates"), reverse("platform:updates-check-status", args=["platform"])
    with subtests.test("the POST starts it and goes back to the area at once"):
        response = client.post(reverse("platform:updates-available"))
        assert response.status_code == 302 and response["Location"] == overview
        assert double.calls == ["start_update_check"]
    with subtests.test("the area shows the box that follows it"):
        body = support.with_regions(client, overview)
        assert f'data-operation-url="{status_url}"' in body and "Consultando as fontes de releases" in body
    with subtests.test("running"):
        response = client.get(status_url)
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert response.json() == {
            "state": "running",
            "message": "Consultando as fontes de releases…",
            "next_url": None,
        }
    with subtests.test("done: back to the area, which no longer follows anything"):
        double.check = {"state": "idle", "error_code": None}
        assert client.get(status_url).json()["state"] == "done"
        assert client.get(status_url).json()["next_url"] == overview
        assert "data-operation-url" not in support.with_regions(client, overview)
    with subtests.test("failed: a sentence for the person, never the bare code"):
        double.check = {"state": "idle", "error_code": "github_rate_limited"}
        answer = client.get(status_url).json()
        assert answer["state"] == "failed" and answer["next_url"] == overview
        assert answer["message"] and answer["message"] != "github_rate_limited"
    with subtests.test("the apps area goes back to itself"):
        response = client.post(reverse("platform:updates-available"), {"area": "apps"})
        assert response["Location"] == reverse("platform:updates-apps")
        double.check = {"state": "idle", "error_code": None}
        apps_status = reverse("platform:updates-check-status", args=["apps"])
        assert client.get(apps_status).json()["next_url"] == reverse("platform:updates-apps")
    with subtests.test("an unknown area is not a route"):
        assert client.get(reverse("platform:updates-check-status", args=["other"])).status_code == 404


def test_check_now_with_an_agent_before_1163_consults_while_waiting(admin, monkeypatch):
    double = path_agent(monkeypatch, old_agent=True)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-available"))
    assert response.status_code == 302 and double.calls == ["start_update_check", "check_updates"]


def test_status_routes_answer_only_who_may_operate_updates(admin, monkeypatch, subtests):
    """#1163: the status routes keep the guard of the operation they report."""
    from uuid import uuid4

    from django.test import Client

    from skeleton.accounts.platform import grant_platform_role
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.context import request_context, system_context

    double = path_agent(monkeypatch)
    with system_context(reason="test:status-routes-auditor"):
        auditor = create_identity(email="status-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:status-routes"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    routes = [
        reverse("platform:updates-check-status", args=["platform"]),
        reverse("platform:updates-preview-status", args=[uuid4()]),
        reverse("platform:updates-agent-wait-status"),
    ]
    for url in routes:
        with subtests.test(f"anonymous: {url}"):
            response = Client().get(url)
            assert response.status_code == 302 and response["Location"].startswith(reverse("account_login"))
        with subtests.test(f"auditor: {url}"):
            client = support.login(auditor, password=PASSWORD, csrf=False)
            assert client.get(url).status_code == 403
    assert not any(call in double.calls for call in ("update_status", "inventory"))
    with subtests.test("a malformed plan id is not a route"):
        client = support.login(admin, password=PASSWORD, csrf=False)
        assert client.get("/platform/updates/plan/not-a-uuid/status/").status_code == 404


def test_the_old_new_versions_page_goes_to_the_platform_overview(admin, monkeypatch):
    path_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.get(reverse("platform:updates-available"), {"target": "0.7.1"})
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates") + "?target=0.7.1"


@pytest.mark.parametrize(
    "status", [{"paths": [{"steps": "x"}, "nope", {"component_id": 3}], "sources": [None]}, {}, []]
)
def test_unexpected_status_shapes_never_break_the_page(admin, monkeypatch, status):
    path_agent(monkeypatch, status=status)
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert client.get(reverse("platform:updates")).status_code == 200
    assert client.get(reverse("platform:updates-apps")).status_code == 200


def test_unavailable_agent_on_available_shows_the_notice(admin, monkeypatch):
    from skeleton.system.releases import DeploymentUnavailable

    path_agent(monkeypatch, status=DeploymentUnavailable("x"))
    client = support.login(admin, password=PASSWORD, csrf=False)
    page = client.get(reverse("platform:updates"))
    assert page.status_code == 200 and "não está disponível" not in page.content.decode()
    response = client.get(reverse("platform:updates-panel-platform"), headers={"X-Skeleton-Fragment": "1"})
    body = response.content.decode()
    assert response.status_code == 200 and "não está disponível" in body
    assert "data-deferred-retry" in body  # The person can ask again without reloading (#1165).


def release_fetch(core_version="0.7.1"):
    return {
        **release_result(),
        "manifest": {"kind": "release", "name": "Skeleton", "version": core_version},
        "core": {"digest": CORE_DIGEST, "manifest": {"kind": "core", "version": core_version}},
        "agent": {"version": core_version, "update_required": True},
    }


def fetch(client, component="django-skeleton", version="0.7.1"):
    return client.post(
        reverse("platform:updates-fetch"), {"component_id": component, "version": version, "source_id": "official"}
    )


def test_step_needing_a_newer_agent_stops_before_the_preview(admin, monkeypatch):
    double = path_agent(monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = fetch(client)
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
    assert ("update_agent", RELEASE_DIGEST) in double.calls
    assert not any(call[0] == "preview" for call in double.calls if isinstance(call, tuple))
    double = path_agent(monkeypatch, agent={"version": "0.6.4", "self_update": False}, fetched=release_fetch())
    body = fetch(client).content.decode()
    assert "Atualize o agente primeiro" in body and ">0.6.4</dd>" in body
    assert "docker compose pull agent" in body and reverse("platform:updates-agent") not in body
    assert not any(call[0] == "update_agent" for call in double.calls if isinstance(call, tuple))


def continuation(client):
    return client.session.get(updates.AGENT_CONTINUATION_KEY)


def has_call(double, name):
    return any(isinstance(call, tuple) and call[0] == name for call in double.calls)


def test_preparing_the_step_updates_the_agent_and_the_wait_ends_in_the_plan(admin, monkeypatch, subtests):
    double = path_agent(monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    fetch(client)
    kept = continuation(client)
    with subtests.test("the continuation keeps only identifiers"):
        assert kept["digest"] == RELEASE_DIGEST and kept["required"] == "0.7.1" and kept["action"] == "core_update"
        assert kept["identifiers"] == {"component_id": "django-skeleton", "version": "0.7.1", "source_id": "official"}
    wait = reverse("platform:updates-agent-wait")
    state = reverse("platform:updates-agent-wait-status")
    with subtests.test("agent down: wait with the box, and the refresh only without JavaScript"):
        double.down = True
        response = client.get(wait)
        body = response.content.decode()
        assert response.status_code == 200 and '<noscript><meta http-equiv="refresh" content="5"></noscript>' in body
        assert f'data-operation-url="{state}"' in body
        assert "reiniciando" in body and continuation(client)
        answer = client.get(state).json()
        assert answer["state"] == "running" and "reiniciando" in answer["message"] and answer["next_url"] is None
    with subtests.test("old agent: still waiting"):
        double.down = False
        body = client.get(wait).content.decode()
        assert '<meta http-equiv="refresh" content="5">' in body and "0.6.4" in body and "0.7.1" in body
        answer = client.get(state).json()
        assert answer["state"] == "running" and "0.6.4" in answer["message"] and "0.7.1" in answer["message"]
    with subtests.test("new agent: the box opens the wait page, which takes the step"):
        double.agent["version"] = "0.7.1"
        double.calls.clear()
        assert client.get(state).json() == {"state": "done", "message": "Agente atualizado.", "next_url": wait}
        assert continuation(client) is not None and not has_call(double, "fetch_release")
        double.agent["version"] = "0.6.4"
    with subtests.test("new agent: the plan of the step, fetched again"):
        double.agent["version"] = "0.7.1"
        double.calls.clear()
        response = client.get(wait)
        body = response.content.decode()
        assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID]) and not body
        assert ("preview", "core_update", [CORE_DIGEST]) in double.calls
        assert ("fetch_release", kept["identifiers"]) in double.calls and not has_call(double, "update_agent")
        assert continuation(client) is None
    with subtests.test("without a continuation the wait goes back to the platform overview"):
        response = client.get(wait)
        assert response.status_code == 302 and response["Location"] == reverse("platform:updates")


def test_the_wait_ends_only_with_every_alive_node_on_the_new_agent(admin, monkeypatch):
    cluster = {
        "mode": "cluster",
        "nodes": [
            {"node_id": "node-a", "alive": True, "agent_version": "0.7.1"},
            {"node_id": "node-b", "alive": True, "agent_version": "0.6.4"},
            {"node_id": "node-c", "alive": False, "agent_version": "0.6.4"},
        ],
        "problem": "agent_update_manual",
    }
    double = path_agent(
        monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch(), cluster=cluster
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    fetch(client)
    double.agent["version"] = "0.7.1"
    body = client.get(reverse("platform:updates-agent-wait")).content.decode()
    assert 'http-equiv="refresh"' in body and "1 de 2 nós vivos na versão nova" in body
    assert "node-b" in body and "node-c" not in body and "atualize a imagem dele" in body
    cluster["nodes"][1]["agent_version"] = "0.7.1"
    response = client.get(reverse("platform:updates-agent-wait"))
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert continuation(client) is None


TARGET = "a" * 64


def test_a_node_that_will_not_reach_the_agent_ends_the_wait_with_its_reason(admin, monkeypatch, subtests):
    """#937: the problem a node reports for the current target ends the wait now, with its sentence."""
    cluster = {
        "mode": "cluster",
        "agent_target": {"version": "0.7.1", "release": TARGET},
        "nodes": [
            {"node_id": "node-a", "alive": True, "agent_version": "0.7.1"},
            {"node_id": "node-b", "alive": True, "agent_version": "0.6.4"},
            {
                "node_id": "node-c",
                "alive": True,
                "agent_version": "0.6.4",
                "problem": "artifact_source_unreachable",
                "problem_target": "b" * 64,  # An older target: says nothing about this one.
            },
        ],
    }
    double = path_agent(
        monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch(), cluster=cluster
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    fetch(client)
    double.agent["version"] = "0.7.1"
    with subtests.test("a late node and a stale problem: still waiting"):
        body = client.get(reverse("platform:updates-agent-wait")).content.decode()
        assert 'http-equiv="refresh"' in body and "node-b" in body and "node-c" in body
        assert "baixar o pacote da origem" not in body and continuation(client) is not None
    with subtests.test("a code outside the pattern never reaches the page"):
        cluster["nodes"][2].update(problem="<b>bad</b>", problem_target=TARGET)
        body = client.get(reverse("platform:updates-agent-wait")).content.decode()
        assert "&lt;b&gt;" not in body and "<b>bad" not in body and continuation(client) is not None
    with subtests.test("the problem of the current target ends the wait"):
        cluster["nodes"][2].update(problem="artifact_source_unreachable", problem_target=TARGET)
        response = client.get(reverse("platform:updates-agent-wait"))
        body = response.content.decode()
        assert "A atualização do agente não terminou" in body and 'http-equiv="refresh"' not in body
        assert "node-c" in body and "baixar o pacote da origem" in body and continuation(client) is None


def test_a_wait_past_thirty_minutes_says_what_to_do(admin, monkeypatch):
    path_agent(monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    fetch(client)
    session = client.session
    session[updates.AGENT_CONTINUATION_KEY] = {
        **session[updates.AGENT_CONTINUATION_KEY],
        "started_at": "2026-01-01T00:00:00+00:00",
    }
    session.save()
    answer = client.get(reverse("platform:updates-agent-wait-status")).json()
    assert answer["state"] == "failed" and answer["next_url"] == reverse("platform:updates-agent-wait")
    assert continuation(client) is not None  # Only the page ends the wait.
    response = client.get(reverse("platform:updates-agent-wait"))
    body = response.content.decode()
    assert response.status_code == 200 and "A atualização do agente não terminou" in body
    assert 'http-equiv="refresh"' not in body and "agent-rollback" in body and "3 partidas" in body
    assert reverse("platform:updates") in body and continuation(client) is None


def test_a_malformed_continuation_is_dropped(admin, monkeypatch):
    path_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    session = client.session
    session[updates.AGENT_CONTINUATION_KEY] = {"digest": "../x", "required": "0.7.1"}
    session.save()
    response = client.get(reverse("platform:updates-agent-wait"))
    assert response.status_code == 302 and continuation(client) is None


def test_the_upload_button_also_waits_and_ends_in_the_core_plan(admin, monkeypatch):
    double = path_agent(monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-agent"), {"release": RELEASE_DIGEST, "artifacts": CORE_DIGEST})
    assert response["Location"] == reverse("platform:updates-agent-wait")
    assert continuation(client)["identifiers"] is None
    double.agent["version"] = "0.7.1"
    response = client.get(reverse("platform:updates-agent-wait"))
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert ("preview", "core_update", [CORE_DIGEST]) in double.calls
    assert not has_call(double, "fetch_release")


def test_the_plan_page_says_it_goes_on_by_itself():
    html = render_to_string(
        "skeleton/web/platform/updates/plan.html",
        {"artifact": offer(), "agent_offer": {"self_update": True, "manual": None}, "plan_form": updates.PlanForm()},
    )
    assert "a página segue sozinha para o plano do núcleo" in html
    assert f'name="artifacts" value="{CORE_DIGEST}"' in html


def test_an_agent_refusal_is_translated_and_nothing_is_kept(admin, monkeypatch):
    double = path_agent(
        monkeypatch,
        agent={"version": "0.6.4", "self_update": True},
        fetched=release_fetch(),
        refuse="agent_build_failed",
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = fetch(client)
    body = response.content.decode()
    assert response.status_code == 200 and "Atualize o agente primeiro" in body
    assert "A montagem do agente novo falhou" in body and continuation(client) is None
    assert 'name="version" value="0.7.1"' in body  # The button keeps the step to come back to.
    assert ("update_agent", RELEASE_DIGEST) in double.calls


def test_the_wait_needs_the_capability(admin, monkeypatch):
    path_agent(monkeypatch)
    with system_context(reason="test:agent-wait-auditor"):
        auditor = create_identity(email="agent-wait-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:agent-wait"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.get(reverse("platform:updates-agent-wait")).status_code == 403


def test_the_chosen_target_survives_the_agent_update(admin, monkeypatch):
    steps = [{"version": "0.6.4", "source_id": "official"}, {"version": "0.7.1", "source_id": "official"}]
    status = {**STATUS, "paths": [{**STATUS["paths"][0], "targets": [{"version": "0.7.1", "steps": steps}]}]}
    double = path_agent(
        monkeypatch, status=status, agent={"version": "0.5.2", "self_update": True}, fetched=release_fetch("0.6.4")
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(
        reverse("platform:updates-fetch"),
        {"component_id": "django-skeleton", "version": "0.6.4", "source_id": "official", "target": "0.7.1"},
    )
    assert response["Location"] == reverse("platform:updates-agent-wait")
    double.agent["version"] = "0.6.4"
    response = client.get(reverse("platform:updates-agent-wait"))
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert client.session[updates.TARGET_SESSION_KEY] == "0.7.1"


def test_available_warns_when_the_step_starts_with_the_agent(admin, monkeypatch, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("self update"):
        path_agent(monkeypatch, agent={"version": "0.5.2", "self_update": True})
        body = support.with_regions(client, reverse("platform:updates"))
        assert "Este passo começa atualizando o agente de deployment (0.5.2 → 0.6.4)" in body
    with subtests.test("manual"):
        path_agent(monkeypatch, agent={"version": "0.5.2", "self_update": False})
        body = support.with_regions(client, reverse("platform:updates"))
        assert "que neste servidor é atualizado à mão" in body
    with subtests.test("agent on the line"):
        path_agent(monkeypatch, agent={"version": "0.6.0", "self_update": True})
        body = support.with_regions(client, reverse("platform:updates"))
        assert "começa atualizando o agente" not in body


@pytest.mark.parametrize(
    ("manual", "expected", "absent"),
    [
        ({"layout": "container"}, "docker compose pull agent", "agent-install"),
        (None, "docker compose pull agent", "agent-install"),
        # An older agent that still reports a host layout: only the container guidance (#932).
        ({"layout": "host", "executable": "/opt/x"}, "docker compose pull agent", "/opt/x"),
    ],
)
def test_agent_first_says_what_to_do_for_each_layout(admin, monkeypatch, manual, expected, absent):
    agent = {"version": "0.6.4", "self_update": False, **({"manual_update": manual} if manual else {})}
    path_agent(monkeypatch, agent=agent, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = fetch(client).content.decode()
    assert "Atualize o agente primeiro" in body and expected in body and absent not in body


def test_plan_page_shows_the_manual_layout(admin, monkeypatch):
    agent_double(monkeypatch, self_update=False)
    updates.agent_client().inventory()["agent"]["manual_update"] = {"layout": "container"}
    client = support.login(admin, password=PASSWORD, csrf=False)
    package = SimpleUploadedFile("release.skapp", b"PK\x05\x06" + b"\0" * 18)
    body = client.post(reverse("platform:updates-upload"), {"package": package}).content.decode()
    assert "docker compose pull agent" in body and "Atualizar agente" not in body


def test_installed_links_the_guide_of_the_layout(admin, monkeypatch):
    agent_double(monkeypatch, self_update=False)
    updates.agent_client().inventory()["agent"]["manual_update"] = {"layout": "container"}
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = support.with_regions(client, reverse("platform:updates"))
    assert "docs/deployment.md#atualizar-o-agente-nos-containers-772" in body


def test_step_with_a_current_agent_goes_to_the_plan(admin, monkeypatch):
    path_agent(monkeypatch, agent={"version": "0.7.0", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = fetch(client)
    assert response.context["plan_form"].initial == {"action": "core_update", "artifacts": CORE_DIGEST}


def test_app_step_goes_straight_to_the_plan(admin, monkeypatch):
    app = {"digest": RELEASE_DIGEST, "kind": "app", "manifest": {"name": "Notas", "version": "1.4.0"}}
    double = path_agent(monkeypatch, fetched=app)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = fetch(client, "org.example.notes", "1.4.0")
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert ("preview", "update", [RELEASE_DIGEST]) in double.calls


def test_jump_refusal_is_translated(admin, monkeypatch):
    from skeleton.system.deployment_client import AgentError

    class Refusing(PathAgent):
        def preview(self, action, artifacts=None, app_ids=None):
            raise AgentError("version_jump_forbidden", 409)

    from skeleton.system import releases

    double = Refusing()
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(reverse("platform:updates-plan"), {"action": "core_update", "artifacts": CORE_DIGEST})
    assert "mais de uma linha à frente da instalada" in response.content.decode()


def finished_operation(admin, state="succeeded"):
    from skeleton.system.models import DeploymentOperation

    with request_context(actor=admin, request_id=uuid4(), source="test:next-step"):
        return DeploymentOperation.objects.create(
            operation="core_update",
            state=state,
            stage="ready",
            expected_generation=1,
            plan={"id": str(uuid4()), "components": [], "files": [], "resources": [], "migrations": []},
            plan_digest="c" * 64,
        )


def test_finished_operation_offers_the_next_step(admin, monkeypatch, subtests):
    row = finished_operation(admin)
    double = path_agent(monkeypatch)
    double.operation = lambda operation_id: {
        "id": str(row.pk),
        "state": "succeeded",
        "stage": "ready",
        "generation": 2,
        "expected_generation": 1,
        "plan_digest": row.plan_digest,
        "operation": row.operation,
        "action": row.operation,
    }
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-operation", args=[row.pk])
    with subtests.test("next step"):
        body = client.get(url).content.decode()
        assert "Depois desta" in body and "Conferir a atualização para 0.6.4" in body
    with subtests.test("nothing left"):
        double.status = {
            "paths": [{"component_id": "django-skeleton", "installed": "0.7.1", "latest": None, "steps": []}]
        }
        assert "Não há mais atualizações pendentes" in client.get(url).content.decode()
    with subtests.test("status failure only hides the section"):
        from skeleton.system.releases import DeploymentUnavailable

        double.status = DeploymentUnavailable("x")
        response = client.get(url)
        assert response.status_code == 200 and "Depois desta" not in response.content.decode()


@pytest.fixture
def notice_cache(settings):
    from django.core.cache import cache

    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "banner"}}
    settings.SKELETON_AGENT_SOCKET = "/run/skeleton/agent.sock"
    cache.clear()
    yield cache
    cache.clear()


def notice_agent(monkeypatch, status=STATUS):
    from skeleton.system import releases

    double = PathAgent(status)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    # The agent evaluated what this process runs (#739): the core STATUS says is installed.
    monkeypatch.setattr(releases, "_running_versions", lambda: {"django-skeleton": "0.5.2"})
    return double


def test_platform_banner_for_release_operators(admin, monkeypatch, notice_cache, subtests):
    from skeleton.system.releases import refresh_update_notice

    double = notice_agent(monkeypatch)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("before the job, a page neither waits for the agent nor shows a notice (#1165)"):
        body = client.get(reverse("platform:overview")).content.decode()
        assert double.calls == [] and "Há uma versão nova do núcleo" not in body
    refresh_update_notice()  # What the system.update_notice job does.
    with subtests.test("banner on platform pages"):
        body = client.get(reverse("platform:overview")).content.decode()
        assert "Há uma versão nova do núcleo: 0.7.1." in body
        assert f'href="{reverse("platform:updates")}"' in body
    with subtests.test("the menu marks the area with the update with a point of attention (#815, #822, #1277)"):
        link = re.search(r'<a class="sidebar-link" href="/platform/instance/"[^>]*>(.*?)</a>', body, re.S)
        assert link and 'class="attention-dot' in link[1] and "há atualização disponível" in link[1]
        apps = re.search(r'<a class="sidebar-link" href="/platform/apps/"[^>]*>(.*?)</a>', body, re.S)
        assert apps and "attention-dot" not in apps[1]  # STATUS has no app with a step to take.
        tabs = client.get(reverse("platform:instance")).content.decode()
        tab = re.search(r'<a href="/platform/updates/"[^>]*>(.*?)</a>', tabs.split('class="link-tabs"', 1)[1], re.S)
        assert tab and 'class="attention-dot' in tab[1]
    with subtests.test("one agent call for many pages"):
        client.get(reverse("platform:users"))
        assert double.calls.count("update_status") == 1
    with subtests.test("not on the update pages"):
        body = client.get(reverse("platform:updates-operations")).content.decode()
        assert "Há atualizações disponíveis" not in body
    with subtests.test("check now renews the notice once the consultation ends (#1163, #1165)"):
        client.post(reverse("platform:updates-available"))
        client.get(reverse("platform:overview"))
        assert double.calls.count("update_status") == 1  # Still running: the notice stays.
        double.check = {"state": "idle", "error_code": None}
        client.get(reverse("platform:updates-check-status", args=["platform"]))
        assert double.calls.count("update_status") == 2  # The status route read it and kept it.
        body = client.get(reverse("platform:overview")).content.decode()
        assert double.calls.count("update_status") == 2 and "Há uma versão nova do núcleo: 0.7.1." in body
    with subtests.test("an update panel renews the notice it read anyway"):
        notice_cache.clear()
        client.get(reverse("platform:updates-panel-platform"), headers={"X-Skeleton-Fragment": "1"})
        assert "Há uma versão nova do núcleo" in client.get(reverse("platform:overview")).content.decode()


def test_banner_counts_apps_with_plural(admin, monkeypatch, notice_cache):
    from skeleton.system.releases import refresh_update_notice

    two = {
        "paths": [
            {
                "component_id": f"org.example.app{n}",
                "latest": "2.0.0",
                "steps": [{"version": "2.0.0", "source_id": "s"}],
            }
            for n in (1, 2)
        ]
    }
    notice_agent(monkeypatch, {**two, "paths": [*two["paths"], STATUS["paths"][0]]})
    refresh_update_notice()
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert (
        "Há atualizações disponíveis: núcleo 0.7.1 e 2 apps."
        in client.get(reverse("platform:overview")).content.decode()
    )
    notice_agent(monkeypatch, {"paths": two["paths"][:1]})
    refresh_update_notice()
    assert "Há atualizações para 1 app." in client.get(reverse("platform:overview")).content.decode()


def test_overview_says_up_to_date(admin, monkeypatch, notice_cache):
    notice_agent(monkeypatch, {"paths": []})
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:overview")).content.decode()
    assert 'badge-dot">Tudo atualizado</span>' in body and "Há atualizações" not in body  # Board S01 (#1305).
    assert "attention-dot" not in body  # No point of attention without an update (#815).


def test_banner_never_breaks_a_page_when_the_agent_is_down(admin, monkeypatch, notice_cache):
    from skeleton.system.releases import DeploymentUnavailable

    notice_agent(monkeypatch, DeploymentUnavailable("down"))
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert client.get(reverse("platform:overview")).status_code == 200
    assert client.get(reverse("platform:users")).status_code == 200


def test_no_banner_and_no_agent_call_without_the_capability(admin, monkeypatch, notice_cache):
    double = notice_agent(monkeypatch)
    with system_context(reason="test:banner-auditor"):
        auditor = create_identity(email="banner-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:banner"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    client = support.login(auditor, password=PASSWORD, csrf=False)
    assert "Há atualizações" not in client.get(reverse("platform:audit")).content.decode()
    anonymous = Client()
    anonymous.get(reverse("account_login"))
    admin_client = support.login(admin, password=PASSWORD, csrf=False)
    admin_client.get("/me/")  # Outside /platform/: never the agent.
    assert double.calls == []


def test_informative_banner_without_agent(admin, settings, notice_cache):
    from skeleton.system.jobs import GITHUB_NOTICE_KEY

    settings.SKELETON_AGENT_SOCKET = None
    notice_cache.set(
        GITHUB_NOTICE_KEY,
        {
            "latest": "0.7.1",
            "newer": True,
            "url": "https://github.com/acme/skeleton/releases/tag/v0.7.1",
            "checked_at": "x",
        },
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    for name in ("platform:overview", "platform:updates"):
        body = client.get(reverse(name)).content.decode()
        assert "Há uma versão nova do Skeleton (0.7.1)." in body, name
        assert 'href="https://github.com/acme/skeleton/releases/tag/v0.7.1" rel="noopener noreferrer"' in body
        assert "Ver o passo a passo" not in body
    with system_context(reason="test:informative-auditor"):
        auditor = create_identity(email="informative-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:informative"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    other = support.login(auditor, password=PASSWORD, csrf=False)
    assert "versão nova do Skeleton" not in other.get(reverse("platform:audit")).content.decode()


AGENT_DIGEST = "c" * 64


def agent_package_double(monkeypatch, *, calls, status=None, protocol="1.0"):
    """The agent of #1153: it reports its protocol, takes agent packages and lists the agent index."""

    def update_agent(digest, *, actor_id):
        calls.append(("update", digest, actor_id))
        return {"state": "restarting", "version": "1.0.1"}

    def fetch_release(**options):
        calls.append(("fetch", options))
        return {"digest": AGENT_DIGEST, "kind": "agent", "manifest": {"version": options["version"]}}

    inventory = {
        "generation": 1,
        "apps": [],
        "core": {"version": "0.21.0"},
        "agent": {"version": "1.0.0", "protocol": protocol, "self_update": True},
    }
    package = {
        "digest": AGENT_DIGEST,
        "kind": "agent",
        "manifest": {"kind": "agent", "version": "1.0.1", "protocol": "1.0", "security": True},
        "agent": {"version": "1.0.1", "update_required": True, "protocol": "1.0", "security": True},
    }
    client = SimpleNamespace(
        update_agent=update_agent,
        fetch_release=fetch_release,
        inventory=lambda: inventory,
        upload=lambda path: package,
        cluster=lambda: {"mode": "single"},
        update_status=lambda: status or {},
    )
    from skeleton.system import releases

    monkeypatch.setattr(releases, "agent_client", lambda: client)
    monkeypatch.setattr(updates, "agent_client", lambda: client)


def test_an_uploaded_agent_package_offers_only_the_agent_update(admin, monkeypatch):
    calls = []
    agent_package_double(monkeypatch, calls=calls)
    client = support.login(admin, password=PASSWORD, csrf=False)
    package = SimpleUploadedFile("agent.skapp", b"PK\x05\x06" + b"\0" * 18)
    body = client.post(reverse("platform:updates-upload"), {"package": package}).content.decode()
    assert "Pacote do agente" in body and "Atualizar agente para 1.0.1" in body and "Recomendada" in body
    assert 'name="only" value="agent"' in body and AGENT_DIGEST in body
    response = client.post(
        reverse("platform:updates-agent"), {"release": AGENT_DIGEST, "only": "agent", "version": "1.0.1"}
    )
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
    assert calls == [("update", AGENT_DIGEST, admin.pk)]


def test_the_catalogue_offers_an_agent_patch_and_installs_it_from_the_agent_index(admin, monkeypatch):
    calls = []
    row = {"version": "1.0.1", "protocol": "1.0", "patch": True, "security": False, "source_id": "official"}
    status = {"checked_at": None, "sources": [], "releases": [], "paths": [], "agents": [row]}
    agent_package_double(monkeypatch, calls=calls, status=status)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = support.with_regions(client, reverse("platform:updates"))
    assert "Atualizar agente para 1.0.1" in body and "É opcional" in body
    response = client.post(reverse("platform:updates-agent"), {"version": "1.0.1", "source_id": "official"})
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
    assert calls == [
        ("fetch", {"component_id": "skeleton-deployment-agent", "version": "1.0.1", "source_id": "official"}),
        ("update", AGENT_DIGEST, admin.pk),
    ]


def test_a_new_major_of_the_agent_is_not_offered_without_a_core_that_needs_it(admin, monkeypatch):
    calls = []
    row = {"version": "2.0.0", "protocol": "2.0", "patch": False, "security": False, "source_id": "official"}
    agent_package_double(monkeypatch, calls=calls, status={"releases": [], "paths": [], "agents": [row]})
    client = support.login(admin, password=PASSWORD, csrf=False)
    assert "Atualizar agente para 2.0.0" not in support.with_regions(client, reverse("platform:updates"))


def test_a_release_needing_another_protocol_starts_with_the_agent_package_that_runs_it(admin, monkeypatch, subtests):
    """One agent per major (#1153): the new major is fetched from the agent index only for this step."""
    release = {**release_fetch("1.0.0"), "agent": {"protocol": {"required": "2.0", "agent": "1.0", "supported": False}}}
    row = {"version": "2.0.1", "protocol": "2.0", "patch": False, "security": False, "source_id": "official"}
    status = {**STATUS, "agents": [row]}
    double = path_agent(monkeypatch, status=status, agent={"version": "1.0.3", "protocol": "1.0", "self_update": True})
    agent = {"digest": AGENT_DIGEST, "kind": "agent", "manifest": {"version": "2.0.1"}}
    double.fetch_release = lambda **identifiers: (
        double.calls.append(("fetch_release", identifiers))
        or (agent if identifiers["component_id"] == "skeleton-deployment-agent" else release)
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = fetch(client, version="1.0.0")
    with subtests.test("the agent package, then the wait"):
        assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
        agent_fetch = {"component_id": "skeleton-deployment-agent", "version": "2.0.1", "source_id": "official"}
        assert ("fetch_release", agent_fetch) in double.calls and ("update_agent", AGENT_DIGEST) in double.calls
    with subtests.test("the continuation goes back to the core step"):
        kept = continuation(client)
        assert kept["digest"] == AGENT_DIGEST and kept["action"] == "core_update"
        assert kept["identifiers"] == {"component_id": "django-skeleton", "version": "1.0.0", "source_id": "official"}
    with subtests.test("without an agent package for the protocol: say what to do"):
        double.status = STATUS
        double.calls.clear()
        body = fetch(client, version="1.0.0").content.decode()
        assert "2.0" in body and not has_call(double, "update_agent")
