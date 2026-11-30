"""Who sees a contribution to an interface slot (#1051), on PostgreSQL with the runtime role.

Two fixture apps play the owner of a slot (``slots_orders``) and the app that contributes to it
(``slots_crm``) without importing it; the table gate uses the example Notes table. Effective apps,
gates, ``visible``, order and limit, isolation between organizations and the number of queries.
"""

import logging
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext

from skeleton.system import slots
from skeleton.system.slots import (
    Highlight,
    Slot,
    SlotContribution,
    contribute,
    declare_slot,
    visible_contributions,
)
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
ORDERS, CRM = "slots_orders", "slots_crm"
SLOT = f"{ORDERS}.customer_highlights"
LOYALTY = f"{CRM}.loyalty"
NOTES_TABLE = "example_notes.note"


def highlight(*, request, actor, customer_id):
    return Highlight(label="Cliente desde", value="2019", tone="info")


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
def scenario(monkeypatch):
    from examples.notes.models import Note
    from skeleton.system.app_registry import register_app, unregister_app

    monkeypatch.setattr(slots, "_slots", {})
    monkeypatch.setattr(slots, "_contributions", {})
    monkeypatch.setattr(slots, "_warned", set())
    scenario = build_service_scenario(Note, slug="slots")
    for label in (ORDERS, CRM):
        register_app(manifest(label))
    try:
        for label in (ORDERS, CRM):
            open_app(label)
            for organization in (scenario.a, scenario.b):
                activate_app(label, organization.pk)
        declare_slot(Slot(SLOT, ORDERS, "highlight", ("customer_id",), "Destaques do cliente"))
        contribute(SlotContribution(SLOT, LOYALTY, CRM, "Fidelidade", context=highlight, table_key=NOTES_TABLE))
        yield scenario
    finally:
        for label in (ORDERS, CRM):
            unregister_app(label)


def names(user, organization, slot=SLOT, *, actor=None):
    with acting_as(actor or user, organization):
        found = visible_contributions(slot, user=user, subject={"customer_id": uuid4()})
    return [item.name for item in found]


def test_effective_apps_on_both_sides_decide_whether_the_contribution_shows(scenario, subtests):
    from skeleton.system.app_registry import register_app, unregister_app

    with subtests.test("both apps effective and the gate passed"):
        assert names(scenario.member, scenario.a) == [LOYALTY]
    with subtests.test("owner app disabled, then enabled again"):
        set_enabled(ORDERS, scenario.a, enabled=False)
        assert names(scenario.member, scenario.a) == []
        set_enabled(ORDERS, scenario.a, enabled=True)
        assert names(scenario.member, scenario.a) == [LOYALTY]
    with subtests.test("owner app not installed"):
        unregister_app(ORDERS)
        try:
            assert names(scenario.member, scenario.a) == []
        finally:
            register_app(manifest(ORDERS))
        assert names(scenario.member, scenario.a) == [LOYALTY]
    with subtests.test("contributing app disabled"):
        set_enabled(CRM, scenario.a, enabled=False)
        assert names(scenario.member, scenario.a) == []
        set_enabled(CRM, scenario.a, enabled=True)
    with subtests.test("disabled in B only: A keeps it, B loses it"):
        set_enabled(CRM, scenario.b, enabled=False)
        assert names(scenario.member, scenario.a) == [LOYALTY]
        assert names(scenario.member, scenario.b) == []
        set_enabled(CRM, scenario.b, enabled=True)
        assert names(scenario.member, scenario.b) == [LOYALTY]
    with subtests.test("table of a disabled app closes the gate"):
        scenario_notes_off = scenario.application_disabled(scenario.a)
        with scenario_notes_off:
            assert names(scenario.member, scenario.a) == []


def test_gates_and_visible_only_hide(scenario, subtests, caplog):
    def hidden(*, actor, customer_id):
        return False

    def broken(*, actor, customer_id):
        raise RuntimeError("secret detail of the app")

    def refused(*, actor, customer_id):
        raise PermissionDenied()

    contribute(SlotContribution(SLOT, f"{CRM}.admin_only", CRM, "Admin", context=highlight, capability="apps.manage"))
    contribute(SlotContribution(SLOT, f"{CRM}.hidden", CRM, "Hidden", context=highlight, visible=hidden))
    contribute(SlotContribution(SLOT, f"{CRM}.broken", CRM, "Broken", context=highlight, visible=broken))
    contribute(SlotContribution(SLOT, f"{CRM}.refused", CRM, "Refused", context=highlight, visible=refused))
    with subtests.test("table gate: default deny"):
        assert names(scenario.denied, scenario.a) == []
    with subtests.test("capability gate"):
        assert f"{CRM}.admin_only" in names(scenario.admin_a, scenario.a)
        assert f"{CRM}.admin_only" not in names(scenario.member, scenario.a)
    with subtests.test("visible false, raising or refusing hides; only the unexpected error is logged"):
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="skeleton.security"):
            assert names(scenario.member, scenario.a) == [LOYALTY]
        records = [record for record in caplog.records if getattr(record, "event", "") == "slots.visible_failed"]
        assert [record.reason_code for record in records] == [f"{CRM}.broken"]
        assert "secret detail" not in records[0].getMessage()
    with subtests.test("a failed query in visible never breaks the page's transaction"):

        def bad_query(*, actor, customer_id):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM table_that_does_not_exist")
            return True

        contribute(SlotContribution(SLOT, f"{CRM}.bad_query", CRM, "Bad", context=highlight, visible=bad_query))
        with acting_as(scenario.member, scenario.a) as actor:
            found = visible_contributions(SLOT, user=actor, subject={"customer_id": uuid4()})
            assert scenario.model.objects.count() >= 0
        assert [item.name for item in found] == [LOYALTY]


def test_who_resolves_and_where(scenario, subtests):
    with subtests.test("a person without membership cannot even open the context"):
        with pytest.raises(PermissionDenied):
            names(scenario.outsider, scenario.a)
    with subtests.test("a user other than the actor of the context sees nothing"):
        assert names(scenario.outsider, scenario.a, actor=scenario.member) == []
        assert names(scenario.admin_a, scenario.a, actor=scenario.member) == []
    with subtests.test("a slot nobody declared is empty"):
        contribute(SlotContribution("shipping.package_panels", f"{CRM}.parcel", CRM, "Parcel", context=highlight))
        assert names(scenario.member, scenario.a, "shipping.package_panels") == []
    with subtests.test("an external slot is empty outside the portal"):
        declare_slot(Slot(f"{ORDERS}.portal_notices", ORDERS, "notice", ("customer_id",), "x", audience="external"))
        contribute(SlotContribution(f"{ORDERS}.portal_notices", f"{CRM}.portal", CRM, "Portal", context=highlight))
        assert names(scenario.member, scenario.a, f"{ORDERS}.portal_notices") == []
    with subtests.test("a slot of the core is effective without a manifest"):
        declare_slot(Slot("skeleton.test_highlights", "skeleton", "highlight", ("customer_id",), "x"))
        contribute(SlotContribution("skeleton.test_highlights", f"{CRM}.core", CRM, "Core", context=highlight))
        assert names(scenario.member, scenario.a, "skeleton.test_highlights") == [f"{CRM}.core"]
    with subtests.test("a subject that does not fit the slot is a programming error"):
        with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ValueError):
            visible_contributions(SLOT, user=actor, subject={"order_id": uuid4()})


def test_order_limit_and_kind_mismatch(scenario, caplog):
    declare_slot(Slot(f"{ORDERS}.short", ORDERS, "highlight", ("customer_id",), "Short", limit=3))
    for index, order in enumerate((50, 10, 10, 90, 30)):
        contribute(SlotContribution(f"{ORDERS}.short", f"{CRM}.item_{index}", CRM, "x", order=order, context=highlight))
    contribute(
        SlotContribution(f"{ORDERS}.short", f"{CRM}.panel", CRM, "x", order=1, context=highlight, template="x.html")
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="skeleton.security"):
        assert names(scenario.member, scenario.a, f"{ORDERS}.short") == [
            f"{CRM}.item_1",
            f"{CRM}.item_2",
            f"{CRM}.item_4",
        ]
        names(scenario.member, scenario.a, f"{ORDERS}.short")
    warnings = [
        record for record in caplog.records if getattr(record, "event", "") == "slots.incompatible_contribution"
    ]
    assert [record.reason_code for record in warnings] == [f"{CRM}.panel"]  # Logged once, not per request.


def test_three_slots_cost_the_same_queries_as_one(scenario):
    slot_names = [f"{ORDERS}.box_{index}" for index in range(3)]
    for slot_name in slot_names:
        declare_slot(Slot(slot_name, ORDERS, "highlight", ("customer_id",), "Box"))
        for index in range(10):
            gate = {"table_key": NOTES_TABLE} if index % 2 else {"capability": "apps.manage"}
            name = f"{CRM}.{slot_name.split('.')[1]}_{index}"
            contribute(SlotContribution(slot_name, name, CRM, "x", order=index, context=highlight, **gate))

    def resolve(names_to_resolve):
        with acting_as(scenario.admin_a, scenario.a) as actor:
            with CaptureQueriesContext(connection) as captured:
                found = [
                    visible_contributions(slot_name, user=actor, subject={"customer_id": uuid4()})
                    for slot_name in names_to_resolve
                ]
        return captured, found

    one, found_one = resolve(slot_names[:1])
    three, found_three = resolve(slot_names)
    assert len(found_one[0]) >= 5  # At least the capability-gated half; the table half when the admin reads Notes.
    assert [len(items) for items in found_three] == [len(found_one[0])] * 3
    assert len(one) == len(three)
    assert sum("access_tablepermission" in query["sql"] for query in three.captured_queries) <= 1
