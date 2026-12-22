"""Open tasks of a person passed to someone else (#1485), alone or when the person leaves."""

import re

import pytest
from django.urls import reverse

from skeleton.flows.handover import hand_over, open_tasks_of
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import FIXTURE_PASSWORD
from tests import support
from tests.integration.test_flow_service_api import my_task, scenario, start

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]


def membership(scenario, user):
    from skeleton.tenancy.models import Membership

    with system_context(reason="test:handover", organization_id=scenario.a.pk):
        return Membership.all_objects.get(user=user, organization=scenario.a)


def assignee(scenario, task):
    from skeleton.flows.models import FlowTask

    with system_context(reason="test:handover", organization_id=scenario.a.pk):
        return FlowTask.objects.get(pk=task.sysid).assignee_id


def hidden(text, name):
    return re.search(r'value="([^"]*)"', re.search(rf'<input[^>]* name="{name}"[^>]*>', text).group(0)).group(1)


def test_only_who_administers_flows_sees_and_passes_them(scenario, subtests):
    start(scenario)
    task = my_task(scenario)
    with subtests.test("another member sees none"):
        with scenario.acting(scenario.denied) as actor:
            assert open_tasks_of(scenario.member.pk, actor=actor) == ()
            result = hand_over([(task.sysid, task.revision)], actor=actor, to_user_id=scenario.denied.pk)
            assert result.refused == [task.sysid] and not result.done
    with subtests.test("another organization sees none"):
        with scenario.acting(scenario.admin_b, scenario.b) as actor:
            assert open_tasks_of(scenario.member.pk, actor=actor) == ()
    with subtests.test("one that changed stays and is reported; the others go"):
        with scenario.acting(scenario.admin_a) as actor:
            stale = hand_over([(task.sysid, task.revision + 5)], actor=actor, to_user_id=scenario.admin_a.pk)
            assert stale.refused == [task.sysid]
        assert assignee(scenario, task) == scenario.member.pk
        with scenario.acting(scenario.admin_a) as actor:
            [row] = open_tasks_of(scenario.member.pk, actor=actor)
            assert hand_over([(row.sysid, row.revision)], actor=actor, to_user_id=scenario.admin_a.pk).done
        assert assignee(scenario, task) == scenario.admin_a.pk


def test_who_removes_a_person_hands_the_tasks_in_the_same_step(scenario, subtests):
    start(scenario)
    task = my_task(scenario)
    target = membership(scenario, scenario.member)
    page = reverse("web:access-delete", args=[scenario.a.pk, "memberships", target.pk])
    client = support.login(scenario.admin_a, password=FIXTURE_PASSWORD, csrf=False)
    text = client.get(page).content.decode()
    data = {
        "revision": hidden(text, "revision"),
        "tasks": hidden(text, "tasks"),
        "to_user_id": str(scenario.admin_a.pk),
    }
    with subtests.test("the page names the tasks and asks who takes them"):
        assert "Tarefas abertas de" in text and "Passar a tarefa para" in text
    with subtests.test("a stale page keeps the person and the task"):
        assert client.post(page, {**data, "revision": 99}).status_code == 409
        assert assignee(scenario, task) == scenario.member.pk
        assert membership(scenario, scenario.member).is_active
    with subtests.test("removed, and the task has someone"):
        assert client.post(page, data).status_code == 302
        assert assignee(scenario, task) == scenario.admin_a.pk
        assert not membership(scenario, scenario.member).is_active
