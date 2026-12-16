"""Interface slots drawn on the owner app's screens (#1052), on PostgreSQL with the runtime role.

``slots_orders`` owns a customer screen (``slots_fixture_urls``) with one slot of each kind;
``slots_crm`` contributes to them without importing it. A contribution that is refused or fails
never takes the page down; ``context`` runs once per request, in a savepoint, in the request's
tenant (or portal) context; links carry only the organization and the subject's ``sysid``.
"""

import logging
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext

from skeleton.service_api import Forbidden, NotFound
from skeleton.system import slots
from skeleton.system.slots import Highlight, Notice, Slot, SlotContribution, contribute, declare_slot
from skeleton.tenancy.context import current_context
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import acting_as, build_service_scenario
from skeleton.web.slots import render_slot_html, resolve_slot

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app, pytest.mark.no_api_contract]
ORDERS, CRM = "slots_orders", "slots_crm"
HIGHLIGHTS, NOTICES, PANELS = f"{ORDERS}.customer_highlights", f"{ORDERS}.customer_notices", f"{ORDERS}.customer_panels"
ACTIONS, TABS, PORTAL = f"{ORDERS}.customer_actions", f"{ORDERS}.customer_tabs", f"{ORDERS}.portal_notices"
FAILED = "slots.contribution_failed"
UNAVAILABLE = "Este conteúdo não está disponível agora."


def manifest(label):
    from skeleton.system.app_registry import AppManifest

    return AppManifest(app_label=label, label=label, description="Fixture of the slot tests")


def set_enabled(label, organization, *, enabled):
    from skeleton.system.models import AppInstallation
    from skeleton.tenancy.context import system_context

    with system_context(reason="test:slots-activation", organization_id=organization.pk):
        record = AppInstallation.all_objects.get(organization_id=organization.pk, app_label=label)
        record.enabled = enabled
        record.save(update_fields={"enabled"})


@pytest.fixture
def calls():
    """What each ``context`` saw: its name and whether it ran in the portal."""
    return []


@pytest.fixture
def registry(monkeypatch, calls):
    from skeleton.system.app_registry import register_app, unregister_app

    monkeypatch.setattr(slots, "_slots", {})
    monkeypatch.setattr(slots, "_contributions", {})
    monkeypatch.setattr(slots, "_warned", set())
    for label in (ORDERS, CRM):
        register_app(manifest(label))

    def loyalty(*, request, actor, customer_id):
        calls.append(("loyalty", current_context().external))
        return Highlight(
            label="Cliente desde",
            value="2019",
            tone="info",
            detail="Fidelidade ouro",
            href_name=f"{CRM}:loyalty",
            href_args=("customer_id",),
        )

    def overdue(*, request, actor, customer_id):
        calls.append(("overdue", current_context().external))
        return Notice(tone="warning", title="Pagamento em atraso", text="Duas faturas vencidas.")

    def summary(*, request, actor, customer_id):
        return {"notes": []}

    def closed(*, request, actor, customer_id):
        return False

    for item in (
        Slot(HIGHLIGHTS, ORDERS, "highlight", ("customer_id",), "Destaques do cliente"),
        Slot(NOTICES, ORDERS, "notice", ("customer_id",), "Avisos do cliente"),
        Slot(PANELS, ORDERS, "panel", ("customer_id",), "Painéis do cliente"),
        Slot(ACTIONS, ORDERS, "action", ("customer_id",), "Ações do cliente"),
        Slot(TABS, ORDERS, "tab", ("customer_id",), "Abas do cliente"),
    ):
        declare_slot(item)
    for item in (
        SlotContribution(HIGHLIGHTS, f"{CRM}.loyalty", CRM, "Fidelidade", context=loyalty),
        SlotContribution(NOTICES, f"{CRM}.overdue", CRM, "Cobrança", context=overdue),
        SlotContribution(
            PANELS, f"{CRM}.summary", CRM, "Resumo do relacionamento", context=summary, template=RECENT_TEMPLATE
        ),
        SlotContribution(ACTIONS, f"{CRM}.open", CRM, "Abrir no CRM", url_name=f"{CRM}:loyalty"),
        SlotContribution(ACTIONS, f"{CRM}.sync", CRM, "Sincronizar", url_name=f"{CRM}:history", method="post"),
        SlotContribution(ACTIONS, f"{CRM}.closed", CRM, "Reabrir", url_name=f"{CRM}:history", context=closed),
        SlotContribution(TABS, f"{CRM}.history", CRM, "Histórico", url_name=f"{CRM}:history"),
    ):
        contribute(item)
    try:
        yield
    finally:
        for label in (ORDERS, CRM):
            unregister_app(label)


RECENT_TEMPLATE = "example_notes/widgets/recent.html"


@pytest.fixture
def scenario(registry, settings):
    from examples.notes.models import Note

    settings.ROOT_URLCONF = "slots_fixture_urls"
    found = build_service_scenario(Note, slug="slots-render")
    for label in (ORDERS, CRM):
        open_app(label)
        for organization in (found.a, found.b):
            activate_app(label, organization.pk)
    return found


def request_for(actor, path="/"):
    request = RequestFactory().get(path)
    request.user = actor
    return request


def page(scenario, user, customer_id, organization=None):
    client = Client()
    client.force_login(user)
    organization = organization or scenario.a
    return client.get(f"/o/{organization.pk}/apps/{ORDERS}/customers/{customer_id}/")


def failure_records(caplog):
    return [record for record in caplog.records if getattr(record, "event", "") == FAILED]


def test_the_owner_screen_draws_one_contribution_of_each_kind(scenario, calls):
    customer = uuid4()
    response = page(scenario, scenario.member, customer)
    html = response.content.decode()
    prefix = f"/o/{scenario.a.pk}/apps/{CRM}/customers/{customer}"
    assert response.status_code == 200
    assert "Cliente desde" in html and f'<a href="{prefix}/loyalty/">2019</a>' in html and "Informação:" in html
    assert "Fidelidade ouro" in html
    assert 'class="message warning"' in html and "Pagamento em atraso" in html and "Atenção:" in html
    assert '<section class="card" aria-labelledby="slot-slots-crm-summary">' in html
    assert "Resumo do relacionamento" in html and "Nenhuma anotação ainda." in html
    assert (
        f'<a class="btn btn-secondary" href="{prefix}/loyalty/"><svg ' in html
        and "</svg>Abrir no CRM</a>" in html.replace("\n", "")
    )
    assert f'<form method="post" action="{prefix}/history/"><input type="hidden" name="csrfmiddlewaretoken"' in html
    assert (
        '<button type="button" class="btn btn-secondary" disabled><svg ' in html
        and "</svg>Reabrir</button>" in html.replace("\n", "")
    )
    assert f'<a href="{prefix}/history/"><svg ' in html and "</svg>Histórico</a>" in html.replace("\n", "")
    assert 'id="found">1 destaque(s)' in html
    # slot_items and render_slot on the same screen ran each context once.
    assert calls == [("loyalty", False), ("overdue", False)]


def test_a_refused_or_failed_contribution_never_takes_the_page_down(scenario, caplog, subtests):
    def refused(*, request, actor, customer_id):
        raise Forbidden()

    def missing(*, request, actor, customer_id):
        raise NotFound()

    def broken(*, request, actor, customer_id):
        raise RuntimeError("secret detail of the app")

    def wrong_type(*, request, actor, customer_id):
        return "<b>2019</b>"

    def extra_argument(*, request, actor, customer_id):
        return Highlight(label="x", value="y", href_name=f"{CRM}:loyalty", href_args=("person_id",))

    def bad_query(*, request, actor, customer_id):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist")
        return Highlight(label="x", value="y")

    quiet = {"refused": refused, "missing": missing}
    logged = {"broken": broken, "wrong_type": wrong_type, "extra_argument": extra_argument, "bad_query": bad_query}
    for name, context in {**quiet, **logged}.items():
        contribute(SlotContribution(HIGHLIGHTS, f"{CRM}.{name}", CRM, name, order=1, context=context))
    # A route that does not take the subject: refused, never trimmed to fit.
    contribute(SlotContribution(TABS, f"{CRM}.summary_tab", CRM, "Painel geral", url_name=f"{CRM}:summary"))
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="skeleton.security"):
        response = page(scenario, scenario.member, uuid4())
    html = response.content.decode()
    with subtests.test("the page answers 200 with the healthy contributions"):
        assert response.status_code == 200 and "Cliente desde" in html and "Histórico" in html
        assert "secret detail" not in html and "&lt;b&gt;2019" not in html and "Painel geral" not in html
    with subtests.test("only the unexpected failures are logged, without their message"):
        reasons = sorted(record.reason_code for record in failure_records(caplog))
        assert reasons == sorted([*(f"{CRM}.{name}" for name in logged), f"{CRM}.summary_tab"])
        assert all("secret detail" not in record.getMessage() for record in failure_records(caplog))
        assert {record.source for record in failure_records(caplog)} == {"web:slots"}
    with subtests.test("a failed query in context never breaks the page's transaction"):
        with acting_as(scenario.member, scenario.a) as actor:
            items = resolve_slot(request_for(actor), HIGHLIGHTS, customer_id=uuid4())
            assert scenario.model.objects.count() >= 0
        assert [item.contribution.name for item in items] == [f"{CRM}.loyalty"]


def test_a_failed_panel_shows_the_neutral_box_and_a_refused_one_disappears(scenario, caplog):
    def broken(*, request, actor, customer_id):
        raise RuntimeError("secret detail of the app")

    def refused(*, request, actor, customer_id):
        raise Forbidden()

    def bad_template_value(*, request, actor, customer_id):
        return {"notes": [object()]}  # The template reverses a URL with this value: an error of the app.

    contribute(SlotContribution(PANELS, f"{CRM}.broken", CRM, "Quebrado", context=broken, template=RECENT_TEMPLATE))
    contribute(SlotContribution(PANELS, f"{CRM}.refused", CRM, "Recusado", context=refused, template=RECENT_TEMPLATE))
    contribute(
        SlotContribution(PANELS, f"{CRM}.render", CRM, "Molde", context=bad_template_value, template=RECENT_TEMPLATE)
    )
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="skeleton.security"):
        with acting_as(scenario.member, scenario.a) as actor:
            html = str(render_slot_html(request_for(actor), PANELS, customer_id=uuid4()))
    assert "Resumo do relacionamento" in html and "Quebrado" in html and "Molde" in html and "Recusado" not in html
    assert html.count(UNAVAILABLE) == 2 and "secret detail" not in html
    assert sorted(record.reason_code for record in failure_records(caplog)) == [f"{CRM}.broken", f"{CRM}.render"]


def test_who_sees_what(scenario, calls, subtests):
    customer = uuid4()
    with subtests.test("the contributing app disabled: nothing reaches the template"):
        set_enabled(CRM, scenario.a, enabled=False)
        html = page(scenario, scenario.member, customer).content.decode()
        assert "Cliente desde" not in html and "Abrir no CRM" not in html and calls == []
        set_enabled(CRM, scenario.a, enabled=True)
    with subtests.test("the gate hides a contribution from a person without the table permission"):
        contribute(
            SlotContribution(
                NOTICES,
                f"{CRM}.gated",
                CRM,
                "x",
                context=lambda **kwargs: Notice("info", "Só com leitura"),
                table_key="example_notes.note",
            )
        )
        assert "Só com leitura" in page(scenario, scenario.member, customer).content.decode()
        assert "Só com leitura" not in page(scenario, scenario.denied, customer).content.decode()
    with subtests.test("organization B gets links of B"):
        html = page(scenario, scenario.member, customer, scenario.b).content.decode()
        assert f"/o/{scenario.b.pk}/apps/{CRM}/customers/{customer}/loyalty/" in html
        assert str(scenario.a.pk) not in html.split("<main", 1)[-1]
    with subtests.test("a slot nobody declared draws nothing"):
        with acting_as(scenario.member, scenario.a) as actor:
            assert str(render_slot_html(request_for(actor), "slots_orders.absent", customer_id=customer)) == ""
            assert resolve_slot(request_for(actor), "slots_orders.absent", customer_id=customer) == ()
    with subtests.test("a subject that does not fit the slot is an error of the owner screen"):
        with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ValueError):
            resolve_slot(request_for(actor), HIGHLIGHTS, customer_id=str(customer))


def test_context_runs_once_per_request_and_the_cost_is_fixed(scenario, calls):
    customer = uuid4()
    with acting_as(scenario.member, scenario.a) as actor:
        request = request_for(actor)
        with CaptureQueriesContext(connection) as first:
            items = resolve_slot(request, HIGHLIGHTS, customer_id=customer)
            html = str(render_slot_html(request, HIGHLIGHTS, customer_id=customer))
        with CaptureQueriesContext(connection) as again:
            assert resolve_slot(request, HIGHLIGHTS, customer_id=customer) == items
            for name in (NOTICES, ACTIONS, TABS):
                render_slot_html(request, name, customer_id=customer)
        other = resolve_slot(request, HIGHLIGHTS, customer_id=uuid4())
    assert "Cliente desde" in html and len(items) == 1 and len(other) == 1
    assert calls == [("loyalty", False), ("overdue", False), ("loyalty", False)]  # Once per subject.
    assert len(first) > 0
    # The other slots of the screen reuse the gates already read: no permission query again.
    assert not any("access_tablepermission" in query["sql"] for query in again.captured_queries)


def test_the_contributions_of_a_slot_share_one_savepoint_and_a_failure_runs_them_apart(scenario, calls, caplog):
    """Two statements per contribution were the fixed cost of a slot (#1333): one savepoint holds them
    all; a failure rolls it back and the slot runs again, one savepoint each, logged once."""
    from django.db import ProgrammingError

    from skeleton.web.fragments import deferred_region_html

    def visible(*, actor, customer_id):
        return True

    def second(*, request, actor, customer_id):
        calls.append(("second", False))
        return Highlight(label="Segundo", value="1")

    def caught_then_refused(*, request, actor, customer_id):
        # The app swallows a database error outside a savepoint of its own: only psycopg knows.
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM table_that_does_not_exist")
        except ProgrammingError:
            raise Forbidden() from None

    def savepoints(captured):
        return [query["sql"] for query in captured.captured_queries if query["sql"].startswith("SAVEPOINT")]

    contribute(SlotContribution(HIGHLIGHTS, f"{CRM}.second", CRM, "Segundo", context=second, visible=visible))
    contribute(SlotContribution(HIGHLIGHTS, f"{CRM}.third", CRM, "Terceiro", context=second, visible=visible))
    customer = uuid4()
    with acting_as(scenario.member, scenario.a) as actor:
        with CaptureQueriesContext(connection) as healthy:
            items = resolve_slot(request_for(actor), HIGHLIGHTS, customer_id=customer)
        assert [item.contribution.name for item in items] == [f"{CRM}.loyalty", f"{CRM}.second", f"{CRM}.third"]
        assert len(savepoints(healthy)) == 2  # One for the two ``visible``, one for the three contexts.

        with CaptureQueriesContext(connection) as placeholder:
            deferred_region_html(f"/o/{scenario.a.pk}/apps/{CRM}/x/", request=request_for(actor))
        assert placeholder.captured_queries == []  # No context processor of the shell runs for it.

        last = SlotContribution(HIGHLIGHTS, f"{CRM}.caught", CRM, "Pego", order=999, context=caught_then_refused)
        contribute(last)
        calls.clear()
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="skeleton.security"):
            items = resolve_slot(request_for(actor), HIGHLIGHTS, customer_id=uuid4())
            assert scenario.model.objects.count() >= 0  # The page's transaction still runs queries.
    assert [item.contribution.name for item in items] == [f"{CRM}.loyalty", f"{CRM}.second", f"{CRM}.third"]
    # Second and third ran in the shared savepoint, then again one savepoint each after the last one broke it.
    assert calls.count(("second", False)) == 4
    assert failure_records(caplog) == []  # A refusal, even after a swallowed error, is not logged.


@pytest.fixture
def portal(registry, settings):
    from skeleton.testing.external import external_scenario

    settings.ROOT_URLCONF = "slots_fixture_urls"
    found = external_scenario("slots-portal")
    for label in (ORDERS, CRM):
        open_app(label)
        activate_app(label, found.a.pk)
    declare_slot(Slot(PORTAL, ORDERS, "notice", ("customer_id",), "Avisos do portal", audience="external"))
    return found


def test_an_external_slot_runs_in_the_portal_context(portal, calls):
    from skeleton.service_api.external import ExternalAccessService
    from skeleton.service_api.identity import IdentityService

    def card(*, request, actor, customer_id):
        calls.append(("card", current_context().external))
        ExternalAccessService().me(actor=actor)  # allow_external: works in the portal.
        return Notice("success", "Cartão ativo", href_name=f"{CRM}_portal:customer", href_args=("customer_id",))

    def member_only(*, request, actor, customer_id):
        calls.append(("member_only", current_context().external))
        IdentityService().me(actor=actor)  # Not allow_external: refused in the portal.
        return Notice("info", "Dado de membro")

    contribute(SlotContribution(PORTAL, f"{CRM}.card", CRM, "Cartão", context=card))
    contribute(SlotContribution(PORTAL, f"{CRM}.member_only", CRM, "Membro", context=member_only))
    customer = uuid4()
    client = Client()
    client.force_login(portal.external)
    response = client.get(f"/portal/{portal.a.pk}/apps/{ORDERS}/customers/{customer}/")
    html = response.content.decode()
    assert response.status_code == 200
    assert f'<a href="/portal/{portal.a.pk}/apps/{CRM}/customers/{customer}/">Cartão ativo</a>' in html
    assert "Dado de membro" not in html
    assert calls == [("card", True), ("member_only", True)]
