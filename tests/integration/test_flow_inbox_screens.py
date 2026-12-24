"""What waits for the person, in order and in words, and her own absences (#1484)."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from skeleton.flows.models import FlowAbsence, FlowTask
from skeleton.tenancy.context import tenant_context
from skeleton.testing.service_api import FIXTURE_PASSWORD
from tests import support
from tests.integration.test_flow_service_api import SECRET, call, fill, my_task, scenario, service, start

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def due(scenario, task_id, moment):
    with tenant_context(organization_id=scenario.a.pk, actor=scenario.admin_a, source="test:due"):
        task = FlowTask.objects.get(pk=task_id)
        task.due_at = moment
        task.save(update_fields={"due_at"})


def stored(scenario, task_id):
    with tenant_context(organization_id=scenario.a.pk, actor=scenario.admin_a, source="test:stored"):
        return FlowTask.objects.get(pk=task_id)


def test_own_tasks_come_late_first_with_who_asked_and_the_count_of_each_scope(scenario):
    start(scenario)
    first = my_task(scenario)
    start(scenario, note=scenario.other)
    second = my_task(scenario)
    due(scenario, second.sysid, timezone.now() - timedelta(days=2))
    page = login(scenario.member).get(reverse("flows:tasks", args=[scenario.a.pk])).content.decode()
    rows = page.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    assert rows.index(str(second.sysid)) < rows.index(str(first.sysid))
    assert "Atrasada" in rows and "Com você" in rows and "Sem prazo" in rows and "pedido por" in rows
    assert 'Minhas tarefas <span class="counter">2</span>' in page
    assert 'Disponíveis para mim <span class="counter">0</span>' in page
    # A task to fill in has no decision on the row: the name opens it.
    assert "Aprovar" not in rows and "Assumir" not in rows


def test_the_api_keeps_its_order_and_refuses_an_unknown_one(scenario):
    from skeleton.service_api.errors import InvalidInput

    start(scenario)
    first = my_task(scenario)
    start(scenario, note=scenario.other)
    second = my_task(scenario)
    due(scenario, first.sysid, timezone.now() - timedelta(days=1))

    def listed(**kwargs):
        page = call(scenario, lambda actor: service.tasks(actor=actor, **kwargs))
        return [item.sysid for item in page.items]

    assert listed() == [second.sysid, first.sysid]
    assert listed(order="due") == [first.sysid, second.sysid]
    with pytest.raises(InvalidInput):
        listed(order="title")


def test_a_decision_is_taken_from_the_row_and_never_shows_what_is_sensitive(scenario):
    start(scenario)
    fill(scenario, summary="Material de escritório", remark=SECRET)
    task = my_task(scenario, user=scenario.admin_a, scope="available")
    admin = login(scenario.admin_a)
    listed = reverse("flows:tasks", args=[scenario.a.pk])
    page = admin.get(listed + "?scope=available").content.decode()
    assert "Material de escritório" in page and SECRET not in page
    address = reverse("flows:task", args=[scenario.a.pk, task.sysid])
    # An approval taken from the list stays on it, now with both decisions on the row.
    claimed = admin.post(address, {"operation": "claim", "revision": task.revision, "inbox": "local"})
    assert claimed.status_code == 302 and claimed.url == listed
    page = admin.get(listed).content.decode()
    assert "Aprovar" in page and "Rejeitar" in page and "data-confirm-title" in page
    stale = admin.post(address, {"operation": "approved", "revision": task.revision, "inbox": "home"})
    assert stale.status_code == 409 and "Esta tarefa mudou" in stale.content.decode()
    # Someone else's task answers as one that does not exist.
    values = {"operation": "approved", "revision": task.revision + 1, "inbox": "home"}
    assert login(scenario.denied).post(address, values).status_code == 404
    assert login(scenario.admin_b).post(address, values).status_code in (403, 404)
    assert stored(scenario, task.sysid).status == "open"
    done = admin.post(address, values)
    assert done.status_code == 302 and done.url == reverse("web:dashboard", args=[scenario.a.pk])
    assert stored(scenario, task.sysid).decision == "approved"


def test_the_queue_task_says_what_it_is_and_has_one_button(scenario):
    start(scenario)
    fill(scenario, summary="Material de escritório", remark=SECRET)
    task = my_task(scenario, user=scenario.admin_a, scope="available")
    admin = login(scenario.admin_a)
    address = reverse("flows:task", args=[scenario.a.pk, task.sysid])
    page = admin.get(address).content.decode()
    assert "Na fila de " in page and "O que esta tarefa pede" in page and "Material de escritório" in page
    main = page.split("<main", 1)[1]
    assert re.findall(r'value="(claim|approved|rejected|release)"', main) == ["claim"]
    page = admin.post(address, {"operation": "claim", "revision": task.revision}, follow=True).content.decode()
    assert "Ela saiu da fila e agora está com você" in page and "Sua decisão" in page
    # Giving it back and handing it over are in the menu, away from the decision.
    menu = page.split('class="more-menu"', 1)[1].split("</details>", 1)[0]
    assert "Devolver à fila" in menu and "Reatribuir" in menu


def test_the_process_says_its_step_who_has_it_and_since_when(scenario):
    receipt = start(scenario)
    address = reverse("flows:instance", args=[scenario.a.pk, receipt.sysid])
    page = login(scenario.member).get(address).content.decode()
    head = page.split('class="page-header"', 1)[1].split('class="home-grid"', 1)[0]
    assert "Etapa atual:" in head and "Preencher" in head and ", com " in head and "desde" in head
    assert "Suspender processo" not in page  # Only who administers the flows.
    assert "Processo iniciado" in page and "<code>" not in page.split("<main", 1)[1]
    assert login(scenario.denied).get(address).status_code == 404
    fill(scenario, remark=SECRET)
    admin = login(scenario.admin_a).get(address).content.decode()
    assert "a fila de " in admin and "Suspender processo" in admin and "Cancelar processo" in admin


def test_the_list_of_processes_costs_the_same_with_more_rows(scenario, django_assert_max_num_queries):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    member = login(scenario.member)
    address = reverse("flows:instances", args=[scenario.a.pk])
    start(scenario)
    member.get(address)
    with CaptureQueriesContext(connection) as one:
        member.get(address)
    start(scenario, note=scenario.other)
    with CaptureQueriesContext(connection) as two:
        page = member.get(address).content.decode()
    assert page.count("Aprovação de nota</a>") == 2 and len(two) == len(one)


def absence(scenario, **changes):
    now = timezone.localtime()
    return {
        "starts_at": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
        "ends_at": (now + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M"),
        "substitute": str(scenario.admin_a.pk),
        **changes,
    }


def absences(scenario):
    with tenant_context(organization_id=scenario.a.pk, actor=scenario.admin_a, source="test:absences"):
        return list(FlowAbsence.objects.all())


def test_a_member_registers_and_removes_only_her_own_absence(scenario, subtests):
    member, admin = login(scenario.member), login(scenario.admin_a)
    page = reverse("flows:my-absences", args=[scenario.a.pk])
    assert page in member.get(reverse("flows:tasks", args=[scenario.a.pk])).content.decode()
    with subtests.test("the person is always the one signed in"):
        sent = member.post(page, absence(scenario, user=str(scenario.admin_a.pk), user_id=str(scenario.admin_a.pk)))
        assert sent.status_code == 302 and [row.user_id for row in absences(scenario)] == [scenario.member.pk]
    with subtests.test("refused periods and substitutes show on the field"):
        for changes in (
            {"substitute": str(scenario.member.pk)},
            {"substitute": str(scenario.outsider.pk)},
            {"ends_at": "2020-01-01T08:00"},
            {"starts_at": ""},
        ):
            refused = member.post(page, absence(scenario, **changes))
            assert refused.status_code == 400 and refused.context["form"].errors
        assert len(absences(scenario)) == 1
    [row] = absences(scenario)
    remove = reverse("flows:my-absence-remove", args=[scenario.a.pk, row.pk])
    with subtests.test("this page shows and removes only one's own, even to who administers"):
        assert remove not in admin.get(page).content.decode()
        assert admin.post(remove, {"revision": row.revision}).status_code == 404
    with subtests.test("another organization has no way to it"):
        assert login(scenario.admin_b).post(remove, {"revision": row.revision}).status_code in (403, 404)
        assert login(scenario.outsider).get(page).status_code in (403, 404)
    with subtests.test("a stale revision changes nothing"):
        stale = member.post(remove, {"revision": row.revision + 1}, follow=True)
        assert "mudaram desde" in stale.content.decode() and len(absences(scenario)) == 1
    with subtests.test("the person removes it"):
        assert member.get(remove).status_code == 405
        assert member.post(remove, {"revision": row.revision}).status_code == 302
        assert absences(scenario) == []
