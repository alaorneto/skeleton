"""Threads of one web process never share a request, a tenant or a session (#1169).

The web runs Gunicorn's ``gthread`` worker (``skeleton.conf.gunicorn``): several requests of
different organizations run at once in one process. The request, tenant and timing state live in
``ContextVar`` and Django opens a database connection per thread; these tests run two people of
two organizations side by side, released together by a barrier, and check every answer.

Runs on PostgreSQL with the runtime role.
"""

import threading
from collections.abc import Callable
from uuid import uuid4

import pytest
from django.db import connection, connections
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.common.context import current_context
from skeleton.tenancy.context import request_context, tenant_context
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Threaded-requests-Password-2026!"
ROUNDS = 8


@pytest.fixture
def people():
    alice, a = bootstrap_identity(
        email="thread-a@example.test", organization="thread-a", name="Alfa", password=PASSWORD
    )
    bruno, b = bootstrap_identity(
        email="thread-b@example.test", organization="thread-b", name="Beta", password=PASSWORD
    )
    return (alice, a), (bruno, b)


def run_together(*workers: Callable[[], None]) -> list[BaseException]:
    """Start the workers at the same time, each in its own thread; the failures they raised."""
    barrier = threading.Barrier(len(workers))
    failures: list[BaseException] = []

    def run(work):
        try:
            barrier.wait(timeout=10)
            work()
        except BaseException as error:  # noqa: BLE001 - reported to the test thread.
            failures.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=(work,)) for work in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "a thread did not finish"
    return failures


def test_pages_of_two_organizations_at_once_answer_each_person_only(people):
    (alice, a), (bruno, b) = people
    clients = {alice.pk: support.login(alice, password=PASSWORD, csrf=False)}
    clients[bruno.pk] = support.login(bruno, password=PASSWORD, csrf=False)

    def browse(user, own, other):
        client = clients[user.pk]
        mine = reverse("web:dashboard", kwargs={"organization_id": own.pk})
        theirs = reverse("web:dashboard", kwargs={"organization_id": other.pk})

        def work():
            for _ in range(ROUNDS):
                response = client.get(mine)
                assert response.status_code == 200
                assert response.wsgi_request.user.pk == user.pk
                assert own.name in response.text and other.name not in response.text
                assert client.get(theirs).status_code in (403, 404)

        return work

    assert run_together(browse(alice, a, b), browse(bruno, b, a)) == []


def test_tenant_contexts_in_threads_never_see_each_other(people):
    (alice, a), (bruno, b) = people

    def stay_in(user, organization):
        def work():
            for _ in range(ROUNDS):
                with request_context(actor=user, request_id=uuid4(), source="test:threads"):
                    with tenant_context(organization_id=organization.pk, actor=user, source="test:threads"):
                        context = current_context()
                        assert (context.organization_id, context.actor) == (organization.pk, user.pk)
                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT current_setting('skeleton.tenant_id', true), "
                                "current_setting('skeleton.user_id', true)"
                            )
                            assert cursor.fetchone() == (str(organization.pk), str(user.pk))
                assert current_context().organization_id is None

        return work

    assert run_together(stay_in(alice, a), stay_in(bruno, b)) == []
