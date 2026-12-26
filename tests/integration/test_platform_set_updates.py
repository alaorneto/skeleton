"""Updates with one command (#1092) and suites (#1093): the page sends a choice, the agent the set.

The agent is a double: the page never sends a set or a digest, only a kind and identifiers.
"""

from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from skeleton.accounts.platform import grant_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.system.deployment_client import AgentError
from skeleton.system.releases import request_set_preview
from skeleton.tenancy.context import request_context, system_context
from tests import support
from tests.integration.test_platform_updates_release import (
    PASSWORD,
    PathAgent,
    continuation,
    release_fetch,
)

pytestmark = pytest.mark.usefixtures("skeleton_db")
PLAN_ID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def admin():
    user, _ = bootstrap_identity(
        email="set-updates@example.test", organization="set-updates", name="Sets", password=PASSWORD
    )
    return user


def change(component_id, version, action, installed=None):
    return {
        "component_id": component_id,
        "version": version,
        "action": action,
        "installed": installed,
        "source_id": "acme",
        "digest": "d" * 64,
    }


def step(version, apps=(), apps_all=()):
    return {"version": version, "source_id": "official", "apps": list(apps), "apps_all": apps_all}


def status(core_steps, *, update_all=None, suites=None):
    return {
        "checked_at": "2026-12-02T12:00:00+00:00",
        "sources": [],
        "releases": [],
        "paths": [
            {
                "component_id": "django-skeleton",
                "kind": "core",
                "installed": "0.6.4",
                "latest": core_steps[-1]["version"] if core_steps else None,
                "steps": core_steps,
                "blocked": None,
                "targets": [],
            }
        ],
        "apps_update_all": update_all or {"apps": [], "problems": []},
        "suites": suites or [],
    }


class SetAgent(PathAgent):
    def __init__(self, *args, refuse_set=None, plan=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.refuse_set, self.plan_status = refuse_set, plan

    def preview_set(self, **body):
        self.calls.append(("preview_set", body))
        if self.refuse_set:
            raise self.refuse_set
        return {"id": PLAN_ID, "state": "preparing"}

    def plan(self, plan_id):
        self.calls.append(("plan", plan_id))
        return self.plan_status or {"id": plan_id, "state": "preparing", "request": {"action": "core_update"}}


def set_agent(monkeypatch, **options):
    from skeleton.system import releases
    from skeleton.web.platform import updates

    double = SetAgent(**options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def sets(double):
    return [call[1] for call in double.calls if isinstance(call, tuple) and call[0] == "preview_set"]


APPS = [change("acme_c", "1.1.0", "update", "1.0.0")]
ALL = [*APPS, change("acme_e", "1.5.0", "update", "1.0.0")]


def test_the_core_card_offers_everything_or_only_the_required_apps(admin, monkeypatch, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates")
    with subtests.test("optional updates: both buttons"):
        set_agent(monkeypatch, status=status([step("0.7.0", APPS, ALL)]))
        body = support.with_regions(client, url)
        assert "Conferir a atualização" in body and "Conferir só o necessário" in body
        assert 'name="kind" value="core_step"' in body and 'name="scope" value="all"' in body
        assert body.count("Conferir a atualização") == 1 and 'name="digest"' not in body
    with subtests.test("nothing optional: one button"):
        set_agent(monkeypatch, status=status([step("0.7.0", APPS, APPS)]))
        body = support.with_regions(client, url)
        assert 'name="scope" value="all"' in body and "Conferir só o necessário" not in body
    with subtests.test("no newest set: only the required apps"):
        set_agent(monkeypatch, status=status([step("0.7.0", APPS, None)]))
        body = support.with_regions(client, url)
        assert 'name="scope" value="all"' not in body and 'name="scope" value="required"' in body
    with subtests.test("no app involved: the step as before"):
        set_agent(monkeypatch, status=status([step("0.7.0")]))
        body = support.with_regions(client, url)
        assert "Conferir a atualização" in body and 'name="scope"' not in body


def test_one_click_prepares_the_core_with_its_apps(admin, monkeypatch):
    double = set_agent(monkeypatch, status=status([step("0.7.0", APPS, ALL)]), fetched=release_fetch("0.7.0"))
    double.agent = {"version": "0.7.0", "self_update": True}
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(
        reverse("platform:updates-set"),
        {"kind": "core_step", "version": "0.7.0", "source_id": "official", "scope": "all"},
    )
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert sets(double) == [{"kind": "core_step", "version": "0.7.0", "source_id": "official", "scope": "all"}]
    # The core is fetched first, alone, to know whether the agent must be updated before.
    assert ("fetch_release", {"component_id": "django-skeleton", "version": "0.7.0", "source_id": "official"}) in (
        double.calls
    )


def test_a_step_that_needs_a_newer_agent_comes_back_to_the_same_set(admin, monkeypatch):
    double = set_agent(monkeypatch, agent={"version": "0.6.4", "self_update": True}, fetched=release_fetch())
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(
        reverse("platform:updates-set"),
        {"kind": "core_step", "version": "0.7.1", "source_id": "official", "scope": "required"},
    )
    assert response["Location"] == reverse("platform:updates-agent-wait") and sets(double) == []
    assert continuation(client)["scope"] == "required"
    double.agent["version"] = "0.7.1"
    response = client.get(reverse("platform:updates-agent-wait"))
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert sets(double) == [{"kind": "core_step", "version": "0.7.1", "source_id": "official", "scope": "required"}]
    assert continuation(client) is None


def test_a_newer_transition_agent_comes_first_even_when_the_protocol_is_run(admin, monkeypatch, subtests):
    """#1209: the release package of 0.22 brings the agent that accepts its wheels; the step updates it first."""
    protocol = {"required": "1.0", "agent": "1.0", "supported": True}
    for scope in ("all", "required"):
        with subtests.test(scope=scope):
            fetched = {
                **release_fetch("0.22.0"),
                "agent": {"version": "0.22.0", "update_required": True, "protocol": protocol},
            }
            double = set_agent(
                monkeypatch, agent={"version": "0.21.0", "protocol": "1.0", "self_update": True}, fetched=fetched
            )
            client = support.login(admin, password=PASSWORD, csrf=False)
            response = client.post(
                reverse("platform:updates-set"),
                {"kind": "core_step", "version": "0.22.0", "source_id": "official", "scope": scope},
            )
            assert response["Location"] == reverse("platform:updates-agent-wait") and sets(double) == []
            assert ("update_agent", fetched["digest"]) in double.calls
    with subtests.test("not newer: straight to the set"):
        fetched = {
            **release_fetch("0.22.0"),
            "agent": {"version": "0.22.0", "update_required": False, "protocol": protocol},
        }
        double = set_agent(
            monkeypatch, agent={"version": "0.22.0", "protocol": "1.0", "self_update": True}, fetched=fetched
        )
        client = support.login(admin, password=PASSWORD, csrf=False)
        response = client.post(
            reverse("platform:updates-set"),
            {"kind": "core_step", "version": "0.22.0", "source_id": "official", "scope": "all"},
        )
        assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])


def test_the_apps_area_updates_everything_and_installs_with_dependencies(admin, monkeypatch, subtests):
    update_all = {"apps": [change("acme_a", "1.0.5", "update", "1.0.0"), change("acme_e", "1.5.0", "update", "1.0.0")]}
    double = set_agent(monkeypatch, status=status([], update_all={**update_all, "problems": []}))
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("update all button with its apps"):
        body = support.with_regions(client, reverse("platform:updates-apps"))
        assert "Preparar os 2 num plano só" in body and "1.0.0 → 1.0.5" in body
        assert 'name="kind" value="apps_update_all"' in body
    with subtests.test("update all posts only the kind"):
        response = client.post(reverse("platform:updates-set"), {"kind": "apps_update_all"})
        assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
        assert sets(double)[-1] == {"kind": "apps_update_all"}
    with subtests.test("install brings the dependencies through the agent"):
        client.post(
            reverse("platform:updates-set"),
            {"kind": "app_install", "component_id": "acme_b", "version": "1.0.0", "source_id": "acme"},
        )
        assert sets(double)[-1] == {
            "kind": "app_install",
            "component_id": "acme_b",
            "version": "1.0.0",
            "source_id": "acme",
        }
        assert not any(isinstance(call, tuple) and call[0] == "fetch_release" for call in double.calls)
    with subtests.test("no set: the problems instead of the button"):
        problems = [
            {"code": "no_compatible_release", "component": "acme_c", "dependency": "skeleton", "required": "0.6.4"}
        ]
        set_agent(monkeypatch, status=status([], update_all={"apps": [], "problems": problems}))
        body = support.with_regions(client, reverse("platform:updates-apps"))
        assert "Atualizar todas as apps" not in body and "Nenhuma versão publicada de acme_c" in body


def test_a_refused_set_shows_why(admin, monkeypatch):
    details = ({"code": "no_compatible_release", "component": "acme_x", "dependency": "skeleton", "required": "0.6.4"},)
    set_agent(monkeypatch, status=status([]), refuse_set=AgentError("set_unsatisfiable", 409, details))
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(
        reverse("platform:updates-set"),
        {"kind": "app_install", "component_id": "acme_x", "version": "1.0.0", "source_id": "acme"},
        follow=True,
    )
    body = response.content.decode()
    assert response.redirect_chain[-1][0] == reverse("platform:updates-apps")
    assert "Nenhuma versão publicada de acme_x funciona com o núcleo 0.6.4" in body


def test_invalid_choices_never_reach_the_agent(admin, monkeypatch, subtests):
    double = set_agent(monkeypatch, status=status([]))
    client = support.login(admin, password=PASSWORD, csrf=False)
    for name, data in {
        "unknown kind": {"kind": "everything"},
        "missing identifiers": {"kind": "core_step", "version": "0.7.0"},
        "bad scope": {"kind": "core_step", "version": "0.7.0", "source_id": "official", "scope": "some"},
        "long text": {"kind": "suite_install", "suite_id": "s" * 129, "version": "1.0.0", "source_id": "acme"},
    }.items():
        with subtests.test(name):
            assert client.post(reverse("platform:updates-set"), data).status_code == 400
    assert sets(double) == []
    with request_context(actor=admin, request_id=uuid4(), source="test:set"), pytest.raises(ValidationError):
        request_set_preview(user=admin, kind="apps_update_all", artifacts="x")


def test_the_set_needs_csrf_recent_authentication_and_the_capability(admin, monkeypatch):
    double = set_agent(monkeypatch, status=status([]))
    strict = support.login(admin, password=PASSWORD)
    assert strict.post(reverse("platform:updates-set"), {"kind": "apps_update_all"}).status_code == 403
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(
        reverse("platform:updates-set"),
        {"kind": "apps_update_all", "csrfmiddlewaretoken": strict.cookies["csrftoken"].value},
    )
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    with system_context(reason="test:set-auditor"):
        auditor = create_identity(email="set-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:set-auditor"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.post(reverse("platform:updates-set"), {"kind": "apps_update_all"}).status_code == 403
    with request_context(actor=auditor, request_id=uuid4(), source="test:set"), pytest.raises(PermissionDenied):
        request_set_preview(user=auditor, kind="apps_update_all")
    assert sets(double) == []


def test_the_preview_shows_the_download_progress(admin, monkeypatch):
    plan = {
        "id": PLAN_ID,
        "state": "preparing",
        "request": {"action": "core_update"},
        "progress": {"fetched": 1, "total": 3},
    }
    set_agent(monkeypatch, status=status([]), plan=plan)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()
    assert "Baixando os pacotes (1 de 3)" in body
    plan["progress"] = {"fetched": 3, "total": 3}
    body = client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()
    assert "Baixando" not in body and "Preparando a prévia" in body
    plan["progress"] = {"fetched": "x", "total": True}
    assert "Preparando a prévia" in client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()


def suite(state, members=(), *, extra=(), problems=(), suite_id="acme-core"):
    return {
        "suite_id": suite_id,
        "version": "1.4.0",
        "source_id": "acme",
        "name": "Acme Core",
        "description": "Apps base da Acme.",
        "notes": "",
        "state": state,
        "members": list(members),
        "extra": list(extra),
        "problems": list(problems),
    }


def member(component_id, action, installed=None):
    return {"component_id": component_id, "version": "1.4.0", "installed": installed, "action": action}


def test_the_suites_section_installs_or_completes_a_suite(admin, monkeypatch, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-apps")
    with subtests.test("available: every member, the dependencies and one button"):
        available = suite(
            "available",
            [member("acme_a", "install"), member("acme_b", "install")],
            extra=[change("acme_lib", "2.0.0", "install")],
        )
        set_agent(monkeypatch, status=status([], suites=[available]))
        body = support.with_regions(client, url)
        assert "Suítes" in body and "Acme Core 1.4.0" in body and "Apps base da Acme." in body
        assert "Instalar a suíte completa" in body and 'name="kind" value="suite_install"' in body
        assert 'name="suite_id" value="acme-core"' in body and "1.4.0 (instalar)" in body
        assert "Vão junto, como dependências:" in body and "acme_lib" in body
    with subtests.test("partial: complete it"):
        partial = suite("partial", [member("acme_a", "keep", "1.4.0"), member("acme_b", "install")])
        set_agent(monkeypatch, status=status([], suites=[partial]))
        body = support.with_regions(client, url)
        assert "Completar a suíte" in body and "1.4.0 (já instalada)" in body
    with subtests.test("installed: no button"):
        set_agent(monkeypatch, status=status([], suites=[suite("installed", [member("acme_a", "keep", "1.4.0")])]))
        body = support.with_regions(client, url)
        assert "Acme Core 1.4.0" in body and "Instalar a suíte completa" not in body and "Completar a suíte" not in body
    with subtests.test("incompatible: the problems, no button"):
        problems = [
            {"code": "no_compatible_release", "component": "acme_a", "dependency": "skeleton", "required": "0.6.4"}
        ]
        set_agent(monkeypatch, status=status([], suites=[suite("incompatible", problems=problems)]))
        body = support.with_regions(client, url)
        assert "não pode ser instalada nesta versão do núcleo" in body and "Instalar a suíte completa" not in body
    with subtests.test("malformed suites and v2 sources show no section"):
        bad = [{"state": "available"}, {**suite("available", [member("acme_a", "install")]), "state": "weird"}, "x"]
        set_agent(monkeypatch, status=status([], suites=bad))
        assert 'id="apps-suites"' not in support.with_regions(client, url)
        set_agent(monkeypatch, status={**status([]), "suites": "not a list"})
        assert client.get(url).status_code == 200


def test_installing_a_suite_posts_only_its_identity(admin, monkeypatch):
    double = set_agent(monkeypatch, status=status([]))
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(
        reverse("platform:updates-set"),
        {"kind": "suite_install", "suite_id": "acme-core", "version": "1.4.0", "source_id": "acme", "members": "x"},
    )
    assert response["Location"] == reverse("platform:updates-preview", args=[PLAN_ID])
    assert sets(double) == [{"kind": "suite_install", "suite_id": "acme-core", "version": "1.4.0", "source_id": "acme"}]
    double.refuse_set = AgentError("invalid_catalogue_selection", 400)
    response = client.post(
        reverse("platform:updates-set"),
        {"kind": "suite_install", "suite_id": "forged", "version": "1.4.0", "source_id": "acme"},
    )
    assert response.status_code == 302 and response["Location"] == reverse("platform:updates-apps")


def test_direct_jump_and_skipped_versions_shown_on_card_and_preview(admin, monkeypatch):
    """#1127: core 0.16 + agent 0.17 jumping directly to 0.19 shows skipped versions and agent update."""
    jumped = {
        **step("0.19.0", APPS, APPS),
        "skipped_versions": ["0.17.0", "0.18.0", "not-a-version", 123],
    }
    state = status([jumped])
    state["paths"][0].update(
        installed="0.16.0",
        latest="0.19.0",
        targets=[{"version": "0.19.0", "steps": [jumped]}],
    )
    ready_plan = {
        "id": PLAN_ID,
        "state": "ready",
        "request": {"action": "core_update"},
        "plan": {
            "id": PLAN_ID,
            "generation": 1,
            "action": "core_update",
            "digest": "e" * 64,
            "components": [{"component_id": "django-skeleton", "version": "0.19.0"}],
            "migrations": [],
            "files": [],
            "resources": [],
            "presentation_changes": [],
            "rollout_mode": "window",
            "rollout_reason": "minor_change",
            "backup_required": True,
            "skipped_versions": ["0.17.0", "0.18.0", "bad!"],
        },
    }
    set_agent(
        monkeypatch,
        status=state,
        agent={"version": "0.17.0", "self_update": True},
        plan=ready_plan,
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    card_body = support.with_regions(client, reverse("platform:updates"))
    assert "Pula as versões intermediárias 0.17.0, 0.18.0" in card_body
    assert "not-a-version" not in card_body
    assert "0.17.0 → 0.19.0" in card_body
    preview_body = client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()
    assert "Este plano pula as versões intermediárias 0.17.0, 0.18.0" in preview_body
    assert "bad!" not in preview_body


def test_agent_can_be_updated_directly_from_catalogue_even_when_core_is_blocked(admin, monkeypatch, subtests):
    """#1127: agent 0.17 on core 0.16 blocked by apps can still upgrade to 0.19 from the catalogue."""
    blocked_status = {
        **status([]),
        "releases": [
            {"component_id": "django-skeleton", "version": "0.17.0", "source_id": "official", "state": "available"},
            {"component_id": "django-skeleton", "version": "0.19.0", "source_id": "official", "state": "available"},
            {"component_id": "django-skeleton", "version": "0.20.0", "source_id": "official", "state": "incompatible"},
        ],
    }
    blocked_status["paths"][0].update(
        installed="0.16.0",
        latest="0.19.0",
        blocked="apps_incompatible",
        blocking={"version": "0.19.0", "problems": []},
    )
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("card offers button when self_update is active"):
        double = set_agent(
            monkeypatch,
            status=blocked_status,
            agent={"version": "0.17.0", "self_update": True},
            fetched=release_fetch("0.19.0"),
        )
        body = support.with_regions(client, reverse("platform:updates"))
        assert "Atualizar agente para 0.19.0" in body
        assert "Atualizar agente para 0.20.0" not in body
        response = client.post(
            reverse("platform:updates-agent"),
            {"version": "0.19.0", "source_id": "official"},
        )
        assert response.status_code == 302 and response["Location"] == reverse("platform:updates-agent-wait")
        assert continuation(client)["action"] == "agent_only"
        double.agent["version"] = "0.19.0"
        done = client.get(reverse("platform:updates-agent-wait"))
        assert done.status_code == 302 and done["Location"] == reverse("platform:updates")
        assert continuation(client) is None
    with subtests.test("manual instruction without self_update and POST refused"):
        double = set_agent(
            monkeypatch,
            status=blocked_status,
            agent={"version": "0.17.0", "self_update": False},
            fetched=release_fetch("0.19.0"),
        )
        body = support.with_regions(client, reverse("platform:updates"))
        assert "Há uma versão mais nova do agente publicada (0.19.0)" in body
        assert "Atualizar agente para 0.19.0" not in body
        response = client.post(
            reverse("platform:updates-agent"),
            {"version": "0.19.0", "source_id": "official"},
            follow=True,
        )
        assert "não se atualiza sozinho" in response.content.decode()
        assert not any(isinstance(call, tuple) and call[0] == "fetch_release" for call in double.calls)
    with subtests.test("unlisted or malformed version is refused"):
        double = set_agent(
            monkeypatch,
            status=blocked_status,
            agent={"version": "0.17.0", "self_update": True},
            fetched=release_fetch("0.19.0"),
        )
        assert (
            client.post(reverse("platform:updates-agent"), {"version": "bad!", "source_id": "official"}).status_code
            == 400
        )
        response = client.post(
            reverse("platform:updates-agent"),
            {"version": "0.20.0", "source_id": "official"},
            follow=True,
        )
        assert "não está disponível nas fontes verificadas" in response.content.decode()
        assert not any(isinstance(call, tuple) and call[0] == "fetch_release" for call in double.calls)


def test_catalog_agent_upgrade_needs_csrf_recent_auth_and_capability(admin, monkeypatch):
    set_agent(monkeypatch, status=status([]), agent={"version": "0.17.0", "self_update": True})
    data = {"version": "0.19.0", "source_id": "official"}
    strict = support.login(admin, password=PASSWORD)
    assert strict.post(reverse("platform:updates-agent"), data).status_code == 403
    session = strict.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = strict.post(
        reverse("platform:updates-agent"),
        {**data, "csrfmiddlewaretoken": strict.cookies["csrftoken"].value},
    )
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    with system_context(reason="test:agent-upgrade-auditor"):
        auditor = create_identity(email="agent-auditor@example.test", password=PASSWORD)
        from allauth.account.models import EmailAddress

        EmailAddress.objects.create(user=auditor, email=auditor.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:agent-upgrade-auditor"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    denied = support.login(auditor, password=PASSWORD, csrf=False)
    assert denied.post(reverse("platform:updates-agent"), data).status_code == 403


# The suite installed as one unit (#1140).


def installed_suite(state="installed", **fields):
    card = suite(state, [member("acme_a", "keep" if state == "installed" else "update", "1.3.0")])
    return {
        **card,
        "signed": True,
        "installed": "1.3.0" if state == "update" else "1.4.0",
        "optional": [{"component_id": "acme_c", "version": "1.4.0", "installed": True}],
        "dropped": [],
        **fields,
    }


def test_an_installed_suite_is_updated_or_removed_as_a_unit(admin, monkeypatch, subtests):
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-apps")
    with subtests.test("update: the versions, the optional members and the members it drops"):
        card = installed_suite("update", dropped=["acme_b"])
        set_agent(monkeypatch, status=status([], suites=[card]))
        body = support.with_regions(client, url)
        assert "Acme Core 1.3.0 → 1.4.0" in body and "Atualizar a suíte" in body
        assert 'name="kind" value="suite_update"' in body and 'name="optional_sent" value="1"' in body
        assert 'name="optional" value="acme_c" checked' in body and 'name="keep" value="acme_b"' in body
        assert "Remover a suíte" in body and 'name="kind" value="suite_uninstall"' in body
    with subtests.test("installed: only removal"):
        set_agent(monkeypatch, status=status([], suites=[installed_suite()]))
        body = support.with_regions(client, url)
        assert "Remover a suíte" in body and "Atualizar a suíte" not in body
    with subtests.test("installed with a newer version that does not resolve"):
        problems = [{"code": "no_compatible_release", "component": "acme_a", "dependency": "skeleton", "required": "x"}]
        set_agent(monkeypatch, status=status([], suites=[installed_suite(blocked_version="1.5.0", problems=problems)]))
        body = support.with_regions(client, url)
        assert "A versão 1.5.0 da suíte não pode ser instalada" in body and "Remover a suíte" in body


def test_suite_choices_reach_the_agent_and_nothing_else(admin, monkeypatch, subtests):
    double = set_agent(monkeypatch, status=status([]))
    client = support.login(admin, password=PASSWORD, csrf=False)
    identity = {"suite_id": "acme-core", "version": "1.4.0", "source_id": "acme"}
    with subtests.test("update with optional and kept members"):
        client.post(
            reverse("platform:updates-set"),
            {"kind": "suite_update", **identity, "optional": ["acme_c"], "keep": ["acme_b"], "optional_sent": "1"},
        )
        assert sets(double)[-1] == {"kind": "suite_update", **identity, "optional": ["acme_c"], "keep": ["acme_b"]}
    with subtests.test("no optional box ticked means none"):
        client.post(reverse("platform:updates-set"), {"kind": "suite_install", **identity, "optional_sent": "1"})
        assert sets(double)[-1] == {"kind": "suite_install", **identity, "optional": []}
    with subtests.test("uninstall sends only the suite"):
        client.post(
            reverse("platform:updates-set"), {"kind": "suite_uninstall", "suite_id": "acme-core", "version": "x"}
        )
        assert sets(double)[-1] == {"kind": "suite_uninstall", "suite_id": "acme-core"}
    with subtests.test("the service refuses lists on other kinds"), pytest.raises(ValidationError):
        with request_context(actor=admin, request_id=uuid4(), source="test:set"):
            request_set_preview(user=admin, kind="apps_update_all", optional=["acme_c"])


def test_members_have_no_actions_of_their_own(admin, monkeypatch):
    double = set_agent(monkeypatch, status=status([], suites=[installed_suite()]))
    suites = {
        "acme-core": {"version": "1.4.0", "name": "Acme Core", "members": {"required": ["acme_a"], "optional": []}}
    }

    def inventory():
        return {
            "generation": 1,
            "apps": [
                {"state": "installed", "suite_id": "acme-core", "manifest": {"app_id": "acme_a", "name": "Acme A"}},
                {"state": "installed", "manifest": {"app_id": "org.example.notes", "name": "Notas"}},
            ],
            "suites": suites,
            "agent": double.agent,
        }

    double.inventory = inventory
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = support.with_regions(client, reverse("platform:updates-apps"))
    assert "Parte da suíte Acme Core: atualizada e retirada com ela" in body
    assert body.count('name="app_ids" value="acme_a"') == 0 and 'name="app_ids" value="org.example.notes"' in body


def test_the_plan_summary_says_what_happens_to_each_suite(admin, monkeypatch):
    plan = {
        "id": PLAN_ID,
        "state": "ready",
        "request": {"action": "update"},
        "plan": {
            "action": "update",
            "components": [],
            "suites": [
                {
                    "suite_id": "acme-core",
                    "operation": "update",
                    "installed": "1.3.0",
                    "version": "1.4.0",
                    "name": "Acme Core",
                    "members": {"required": ["acme_a"], "optional": ["acme_c"]},
                    "keep": ["acme_b"],
                },
                {"suite_id": "other", "operation": "uninstall", "name": "Outra", "members": {}},
                {"suite_id": "bad", "operation": "explode"},
            ],
        },
    }
    set_agent(monkeypatch, status=status([]), plan=plan)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()
    assert "Suíte Acme Core" in body and "todos os membros passam de 1.3.0 para 1.4.0" in body
    assert "opcionais: acme_c" in body and "Continuam instalados fora da suíte: acme_b" in body
    assert "Suíte Outra" in body and "retirada com todos os membros" in body and "explode" not in body


KEYRING_DETAIL = {
    "code": "requirement_setting_missing",
    "component": "Mensagens, Teleconsulta",
    "kind": "setting",
    "setting": "APP_SECRET_ENCRYPTION_KEYS",
    "level": "required",
    "state": "missing",
    "reason": "Cifra o token de cada conta.",
}
CHECK_DETAIL = {
    "code": "configuration_error",
    "component": "skeleton.E066",
    "message": "Sem chave {para} cifrar.",
    "hint": "Use Gerar chave.",
}


def refused_plan(error, *details, **request):
    return {"id": PLAN_ID, "state": "failed", "error": error, "details": list(details), "request": request}


def test_what_the_instance_lacks_is_told_before_the_approval(admin, monkeypatch, subtests):
    """#1545, #1546: the reason on the screen, the page that solves it and the same set asked again."""
    client = support.login(admin, password=PASSWORD, csrf=False)
    url = reverse("platform:updates-preview", args=[PLAN_ID])
    suite = {"kind": "suite_install", "suite_id": "io.acme.suite", "version": "1.0.0", "source_id": "acme"}
    with subtests.test("a requirement of the apps"):
        set_agent(
            monkeypatch,
            plan=refused_plan(
                "instance_requirements_unmet",
                KEYRING_DETAIL,
                action="install",
                artifacts=["a" * 64],
                set={**suite, "optional": ["acme_b", "acme_c"]},
            ),
        )
        response = client.get(url)
        body = response.content.decode()
        assert response.status_code == 409 and "Falta preparar a instância" in body
        assert "Falta APP_SECRET_ENCRYPTION_KEYS, exigida por Mensagens, Teleconsulta." in body
        assert "Cifra o token de cada conta." in body
        assert f"{reverse('platform:instance')}?q=APP_SECRET_ENCRYPTION_KEYS" in body
        assert "Nenhuma fonte verificada" not in body
        # A suite only exists as its set: its packages alone would be refused.
        assert f'action="{reverse("platform:updates-set")}"' in body
        for name, value in [*suite.items(), ("optional", "acme_b"), ("optional", "acme_c"), ("optional_sent", "1")]:
            assert f'name="{name}" value="{value}"' in body
    with subtests.test("asking again sends the same set"):
        double = set_agent(monkeypatch)
        client.post(reverse("platform:updates-set"), {**suite, "optional": ["acme_b", "acme_c"], "optional_sent": "1"})
        (sent,) = sets(double)
        assert sent["kind"] == "suite_install" and sent["optional"] == ["acme_b", "acme_c"]
    with subtests.test("an error of the checks of the new version"):
        set_agent(
            monkeypatch,
            plan=refused_plan("configuration_checks_failed", CHECK_DETAIL, action="install", artifacts=["a" * 64]),
        )
        body = client.get(url).content.decode()
        assert "Sem chave {para} cifrar. · Use Gerar chave. · skeleton.E066" in body
        assert "Falta preparar a instância" in body and f'action="{reverse("platform:updates-plan")}"' in body


def test_who_only_operates_updates_is_told_who_changes_the_configuration(admin, monkeypatch):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:only-updates"):
        operator = create_identity(email="only-updates@example.test", password=PASSWORD)
        EmailAddress.objects.create(user=operator, email=operator.email, verified=True, primary=True)
    with request_context(actor=admin, request_id=uuid4(), source="test:only-updates"):
        grant_platform_role(actor=admin, user=operator, role="operator")
    client = support.login(operator, password=PASSWORD, csrf=False)
    set_agent(
        monkeypatch,
        plan=refused_plan("instance_requirements_unmet", KEYRING_DETAIL, action="install", artifacts=["a" * 64]),
    )
    body = client.get(reverse("platform:updates-preview", args=[PLAN_ID])).content.decode()
    assert "Quem administra a plataforma muda essa configuração." in body
    assert reverse("platform:instance") not in body and "Abrir Configuração da instância" not in body


def test_the_plan_lists_what_the_apps_ask_and_nothing_else():
    from django.template.loader import render_to_string

    from skeleton.web.platform.updates import plan_requirements

    apps = [{"app_id": "acme_a", "name": "Mensagens"}]
    plan = {
        "requirements": [
            {"kind": "setting", "setting": "APP_SECRET_ENCRYPTION_KEYS", "state": "met", "apps": apps, "reason": "x"},
            {"kind": "setting", "setting": "EMAIL_URL", "state": "missing", "apps": apps, "reason": "Lembretes."},
            {"kind": "secret", "setting": "client_id", "state": "pending", "apps": apps, "reason": "<b>Provedor</b>"},
            {"kind": "setting", "setting": "OTHER", "state": "anything", "apps": apps, "value": "private"},
            "not-a-row",
        ]
    }
    rows = plan_requirements(plan)
    assert [row["setting"] for row in rows["met"]] == ["APP_SECRET_ENCRYPTION_KEYS"]
    assert [row["setting"] for row in rows["open"]] == ["EMAIL_URL", "client_id"] and "private" not in str(rows)
    body = render_to_string(
        "skeleton/web/platform/updates/plan-summary.html", {"summary": {"requirements": rows}, "announce": False}
    )
    assert "É recomendada" in body and "informe na página do aplicativo depois de instalar" in body
    assert "&lt;b&gt;Provedor" in body
    assert plan_requirements({}) == plan_requirements(None) == {"open": [], "met": []}
