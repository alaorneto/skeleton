"""An update in three steps (#1492): review and approve on one page, follow it, read the result."""

from uuid import uuid4

import pytest
from django.urls import reverse

from skeleton.system import releases
from skeleton.system.models import DeploymentOperation
from skeleton.tenancy.context import system_context
from skeleton.web.platform import updates
from tests import support
from tests.integration.test_platform_update_plans import PASSWORD, admin, auditor_of, plan, record, state  # noqa: F401

pytestmark = pytest.mark.usefixtures("skeleton_db")


class FlowAgent:
    """The agent of one plan: its preview, its approval and what it tells of the operation."""

    def __init__(self, value, *, generation=3):
        self.value, self.generation, self.sent, self.answer = value, generation, [], None

    def inventory(self):
        return {"generation": self.generation, "core": {"version": "0.8.0"}, "apps": []}

    def plan(self, plan_id):
        return {"id": self.value["id"], "state": "ready", "plan": self.value, "request": {"action": "core_update"}}

    def submit(self, **values):
        self.sent.append(values)
        return self.status(values["operation_id"], "queued", "approved")

    def status(self, operation_id, state, stage, **extra):
        return {
            "id": str(operation_id),
            "state": state,
            "stage": stage,
            "generation": self.generation,
            "expected_generation": self.value["generation"],
            "plan_digest": self.value["digest"],
            "operation": self.value["action"],
            "action": self.value["action"],
            **extra,
        }

    def operation(self, operation_id):
        if self.answer is None:
            raise OSError("down")
        state, stage, extra = self.answer
        return self.status(operation_id, state, stage, **extra)

    def rescue_ticket(self, *args, **kwargs):
        raise OSError("no console")

    def update_status(self):
        return {}

    def cluster(self):
        return {"mode": "single"}


def flow_agent(monkeypatch, value, **options):
    double = FlowAgent(value, **options)
    monkeypatch.setattr(releases, "agent_client", lambda: double)
    monkeypatch.setattr(updates, "agent_client", lambda: double)
    return double


def page_of(value):
    return reverse("platform:updates-preview", args=[value["id"]])


def stages(*names):
    return [{"stage": name, "at": f"2026-12-21T12:{30 + index}:00+00:00"} for index, name in enumerate(names)]


def rows():
    with system_context(reason="test:update-flow"):
        return list(DeploymentOperation.objects.all())


def test_review_and_approval_are_one_page_and_one_click(admin, monkeypatch, subtests):  # noqa: F811
    value = plan(str(uuid4()), rollout_mode="rolling")
    double = flow_agent(monkeypatch, value)
    client = support.login(admin, password=PASSWORD, csrf=False)
    body = client.get(page_of(value)).content.decode()
    with subtests.test("everything needed to decide is there, and reading writes nothing"):
        assert "<h1>Conferir a atualização para 0.9.0</h1>" in body and "Tudo pronto. Nada foi aplicado ainda." in body
        assert f'name="plan_digest" value="{value["digest"]}"' in body and 'name="force_window"' in body
        assert reverse("platform:announcement-create") in body and reverse("platform:updates-rescue") in body
        assert "data-follow-up=" in body and rows() == []
    with subtests.test("approved at once, with what the person chose"):
        response = client.post(
            page_of(value), {"intent": "approve", "plan_digest": value["digest"], "force_window": "on"}
        )
        (row,) = rows()
        assert response["Location"] == reverse("platform:updates-operation", args=[row.pk])
        assert row.state != "preview" and len(double.sent) == 1 and double.sent[0]["mode"] == "window"
    with subtests.test("the page of the plan now leads to its operation, and a second click starts nothing"):
        assert client.get(page_of(value))["Location"] == reverse("platform:updates-operation", args=[row.pk])
        client.post(page_of(value), {"intent": "approve", "plan_digest": value["digest"]})
        assert len(double.sent) == 1 and len(rows()) == 1


@pytest.mark.parametrize("digest", ["", "f" * 64, "not-a-digest"], ids=["missing", "another plan", "malformed"])
def test_a_plan_that_is_not_the_one_shown_is_never_approved(admin, monkeypatch, digest):  # noqa: F811
    value = plan(str(uuid4()))
    double = flow_agent(monkeypatch, value)
    client = support.login(admin, password=PASSWORD, csrf=False)
    response = client.post(page_of(value), {"intent": "approve", "plan_digest": digest}, follow=True)
    assert response.redirect_chain[0][0] == page_of(value) and "Confira o plano de novo" in response.content.decode()
    assert double.sent == [] and rows() == []


def test_an_installation_that_changed_meanwhile_approves_nothing(admin, monkeypatch, subtests):  # noqa: F811
    value = plan(str(uuid4()))
    double = flow_agent(monkeypatch, value, generation=4)
    client = support.login(admin, password=PASSWORD, csrf=False)
    with subtests.test("the page already says so and offers no approval"):
        body = client.get(page_of(value)).content.decode()
        assert "Este plano venceu" in body and "Aprovar e iniciar" not in body and "Preparar de novo" in body
    with subtests.test("a click on a page opened before is refused by the agent's generation"):
        client.post(page_of(value), {"intent": "approve", "plan_digest": value["digest"]})
        assert double.sent == [] and [row.state for row in rows()] == ["preview"]


def test_keeping_for_later_does_not_approve(admin, monkeypatch):  # noqa: F811
    value = plan(str(uuid4()))
    double = flow_agent(monkeypatch, value)
    client = support.login(admin, password=PASSWORD, csrf=False)
    client.post(page_of(value), {"intent": "keep", "plan_digest": value["digest"]})
    assert [row.state for row in rows()] == ["preview"] and double.sent == []
    body = client.get(reverse("platform:updates")).content.decode()
    assert "Plano pronto" in body and "Revisar e aprovar" in body and "Atualizar o núcleo" in body


def test_approving_needs_the_capability_csrf_and_a_recent_authentication(admin, monkeypatch):  # noqa: F811
    value = plan(str(uuid4()))
    double = flow_agent(monkeypatch, value)
    data = {"intent": "approve", "plan_digest": value["digest"]}
    denied = support.login(auditor_of(admin, "flow-auditor@example.test"), password=PASSWORD, csrf=False)
    assert denied.post(page_of(value), data).status_code == 403
    assert support.login(admin, password=PASSWORD).post(page_of(value), data).status_code == 403
    client = support.login(admin, password=PASSWORD, csrf=False)
    session = client.session
    session["account_authentication_methods"] = [{"method": "password", "at": 1}]
    session.save()
    assert client.post(page_of(value), data)["Location"].startswith(reverse("account_reauthenticate"))
    assert double.sent == [] and rows() == []


def approved(admin, monkeypatch, client):  # noqa: F811
    value = plan(str(uuid4()))
    double = flow_agent(monkeypatch, value)
    client.post(page_of(value), {"intent": "approve", "plan_digest": value["digest"]})
    (row,) = rows()
    return double, row


def test_the_operation_page_follows_and_ends_with_the_site(admin, monkeypatch, subtests):  # noqa: F811
    client = support.login(admin, password=PASSWORD, csrf=False)
    double, row = approved(admin, monkeypatch, client)
    url = reverse("platform:updates-operation", args=[row.pk])
    double.answer = ("running", "drained", {"steps": stages("approved", "maintenance_entering", "drained")})
    body = client.get(url).content.decode()
    follow = reverse("platform:updates-operation-state", args=[row.pk, "backup"])
    with subtests.test("where it is and what remains"):
        assert "<h1>Atualizando para 0.9.0</h1>" in body and "Fazendo o backup do banco" in body
        assert f'data-operation-url="{follow}"' in body and "data-operation-maintenance=" in body
        assert "Site no ar de novo" in body and "Falta" in body
    with subtests.test("the box: the same step keeps asking, a new one opens the page again"):
        assert client.get(follow).json()["state"] == "running"
        double.answer = ("running", "migrated", {"steps": stages("approved", "maintenance_entering", "migrated")})
        assert client.get(follow).json() == {"state": "done", "message": "", "next_url": url}
    with subtests.test("the agent out of reach is not the end"):
        kept, double.answer = double.answer, None
        current = reverse("platform:updates-operation-state", args=[row.pk, "checks"])
        assert client.get(current).json()["state"] == "running"
        double.answer = kept
    with subtests.test("only who operates updates reads it"):
        denied = support.login(auditor_of(admin, "state-auditor@example.test"), password=PASSWORD, csrf=False)
        assert denied.get(follow).status_code == 403
    with subtests.test("after the rollback: the site first, then why, then the next step"):
        trail = stages("approved", "maintenance_entering", "drained", "backup_ready", "failed", "aborted")
        double.answer = ("cancelled", "aborted", {"steps": trail, "error": "migration_failed", "rollback": "abort"})
        body = client.get(url).content.decode()
        assert "<h1>A atualização para 0.9.0 falhou</h1>" in body
        assert body.index("O site está no ar") < body.index("Por que falhou") < body.index("O que aconteceu")
        assert reverse("platform:updates-logs", args=[row.pk]) in body and "Preparar de novo" in body
        assert "migration_failed" in body and "data-operation-url" not in body


def test_the_result_says_the_site_is_back(admin, monkeypatch):  # noqa: F811
    client = support.login(admin, password=PASSWORD, csrf=False)
    double, row = approved(admin, monkeypatch, client)
    trail = stages("approved", "maintenance_entering", "backup_ready", "traffic_release_started", "ready")
    extra = {"steps": trail, "traffic_released": True, "backup": "b" * 12}
    extra["out_of_pool"] = [{"node": "node-3", "problem": "x"}]
    double.answer = ("succeeded", "ready", extra)
    body = client.get(reverse("platform:updates-operation", args=[row.pk])).content.decode()
    assert "<h1>Núcleo atualizado para 0.9.0</h1>" in body and "O site está no ar" in body
    assert "2 minutos em manutenção" in body and "Um nó ficou fora" in body and reverse("platform:nodes") in body
    assert f"por {admin.email}." in body and f"por {row.created_by}" not in body  # A person, never an identifier.
    assert state(row) == "succeeded"


def test_every_page_of_the_area_has_its_own_title_and_says_what_it_is(admin, monkeypatch, subtests):  # noqa: F811
    flow_agent(monkeypatch, plan(str(uuid4())))
    client = support.login(admin, password=PASSWORD, csrf=False)
    titles = {
        "operations": "Histórico de atualizações",
        "sources": "Fontes",
        "publishers": "Publicadores",
        "rescue": "Resgate",
        "diagnostics": "Diagnóstico",
        "agent-settings": "Ajustes do agente",
        "upload": "Enviar pacote",
        "prune": "Liberar espaço",
    }
    for page, title in titles.items():
        with subtests.test(page):
            body = client.get(reverse(f"platform:updates-{page}")).content.decode()
            assert f"<h1>{title}</h1>" in body and f"<title>{title}" in body
            assert reverse("platform:updates") in body


def test_the_history_names_who_prepared_each_operation(admin, monkeypatch, django_assert_max_num_queries):  # noqa: F811
    for _ in range(3):
        record(admin, monkeypatch, plan(str(uuid4()), action="update", artifacts=[uuid4().hex * 2]))
    record(admin, monkeypatch, plan(str(uuid4())))
    client = support.login(admin, password=PASSWORD, csrf=False)
    client.get(reverse("platform:updates-operations"))
    with django_assert_max_num_queries(40):
        response = client.get(reverse("platform:updates-operations"), {"area": "apps"})
    assert [row.prepared_by for row in response.context["operations"]] == [admin.email] * 3
    assert "Encerradas sem rodar" in response.content.decode()


def test_a_log_says_which_update_it_belongs_to(admin, monkeypatch, subtests):  # noqa: F811
    client = support.login(admin, password=PASSWORD, csrf=False)
    _double, row = approved(admin, monkeypatch, client)
    for run_id in (row.pk, row.plan["id"]):
        with subtests.test(run_id=str(run_id)):
            body = client.get(reverse("platform:updates-logs", args=[run_id])).content.decode()
            assert "<h1>Log da atualização para 0.9.0</h1>" in body
            assert reverse("platform:updates-operation", args=[row.pk]) in body
    with subtests.test("a run that is no operation, such as an agent build"):
        assert (
            "<h1>Log dos comandos</h1>" in client.get(reverse("platform:updates-logs", args=[uuid4()])).content.decode()
        )
