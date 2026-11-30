"""Dashboard widgets as contributions to the core's slot ``skeleton.dashboard`` (#1055), without a database.

``register_dashboard_widget`` keeps its contract and also registers the equivalent contribution;
the checks and the ``skeleton_slots`` listing see it, check E045 keeps validating the widget.
"""

import json
from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command

from skeleton.system import dashboard_widgets, slots
from skeleton.system.dashboard_widgets import (
    DASHBOARD_SLOT,
    DashboardWidget,
    WidgetContext,
    get_dashboard_widget,
    register_dashboard_widget,
    unregister_dashboard_widget,
    widget_contribution,
)
from skeleton.system.slots import CORE_OWNER, MAX_SLOT_LIMIT, SlotContribution, contribute, get_contribution

TEMPLATE = "skeleton/web/pages/widget-unavailable.html"


def context(*, request, actor):
    return [("greeting", f"hello {actor}")]


def widget(name="sk_flows.box", **values):
    values = {"owner_app": "sk_flows", "label": "Box", "template": TEMPLATE, "context": context, **values}
    return DashboardWidget(name=name, **values)


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(dashboard_widgets, "_registry", {})
    monkeypatch.setattr(slots, "_slots", {DASHBOARD_SLOT.name: DASHBOARD_SLOT})
    monkeypatch.setattr(slots, "_contributions", {})
    monkeypatch.setattr(slots, "_warned", set())


def test_the_core_declares_the_dashboard_slot():
    from skeleton.system.checks.slots import slot_problems

    assert DASHBOARD_SLOT.name == "skeleton.dashboard" and DASHBOARD_SLOT.owner_app == CORE_OWNER
    assert (DASHBOARD_SLOT.kind, DASHBOARD_SLOT.subject, DASHBOARD_SLOT.audience) == (
        "panel",
        ("organization_id",),
        "member",
    )
    assert DASHBOARD_SLOT.limit == MAX_SLOT_LIMIT
    assert slot_problems(DASHBOARD_SLOT) == []  # E055 accepts it.


def test_the_contribution_is_equivalent_to_the_widget(subtests):
    gated = widget(table_key="sk_tenancy.organizationsettings", action="update", capability="apps.manage")
    contribution = widget_contribution(gated)
    with subtests.test("same name, app, label, template and gate"):
        assert contribution.slot == DASHBOARD_SLOT.name
        assert (contribution.name, contribution.owner_app, contribution.label, contribution.template) == (
            gated.name,
            gated.owner_app,
            gated.label,
            gated.template,
        )
        assert (contribution.table_key, contribution.action, contribution.capability) == (
            "sk_tenancy.organizationsettings",
            "update",
            "apps.manage",
        )
        assert (contribution.order, contribution.visible, contribution.url_name) == (100, None, "")
    with subtests.test("it fits the panel slot"):
        assert slots.kind_mismatch(DASHBOARD_SLOT, contribution) is None
    with subtests.test("the context takes the slot's subject and returns the widget's mapping"):
        assert contribution.context(request=None, actor="ana", organization_id="org") == {"greeting": "hello ana"}
    with subtests.test("not a mapping is an error of the app, never 'nothing to show'"):
        broken = widget_contribution(widget(context=lambda **kwargs: None))
        with pytest.raises(TypeError):
            broken.context(request=None, actor="ana", organization_id="org")
    with subtests.test("the same widget gives an equal contribution"):
        assert widget_contribution(widget()) == widget_contribution(widget())


def test_registering_a_widget_registers_its_contribution():
    registered = register_dashboard_widget(widget())
    assert get_contribution(registered.name) == widget_contribution(registered)
    assert register_dashboard_widget(widget()) is registered  # A second ready() changes nothing.
    assert slots.slot_contributions(DASHBOARD_SLOT.name) == (widget_contribution(registered),)
    unregister_dashboard_widget(registered.name)
    assert get_dashboard_widget(registered.name) is None and get_contribution(registered.name) is None


def test_a_contribution_with_the_widget_s_name_refuses_the_widget():
    other = contribute(SlotContribution("sk_jobs.panels", "sk_flows.box", "sk_flows", "Other", context=context))
    with pytest.raises(ImproperlyConfigured):
        register_dashboard_widget(widget())
    assert get_dashboard_widget("sk_flows.box") is None and get_contribution("sk_flows.box") is other
    unregister_dashboard_widget("sk_flows.box")  # Never removes a contribution that is not a widget's.
    assert get_contribution("sk_flows.box") is other


def test_checks_leave_widgets_to_e045_and_refuse_direct_contributions_to_the_dashboard(subtests):
    from skeleton.system.checks.slots import slot_checks
    from skeleton.system.checks.widgets import dashboard_widget_checks

    with subtests.test("a valid widget passes both"):
        register_dashboard_widget(widget())
        assert slot_checks() == [] and dashboard_widget_checks() == []
    with subtests.test("a broken widget is reported once, by E045"):
        register_dashboard_widget(widget("sk_flows.missing", template="nope/missing.html"))
        assert slot_checks() == []
        assert [error.id for error in dashboard_widget_checks()] == ["skeleton.E045"]
        unregister_dashboard_widget("sk_flows.missing")
    with subtests.test("contribute to skeleton.dashboard is E056"):
        contribute(
            SlotContribution(
                DASHBOARD_SLOT.name, "sk_jobs.direct", "sk_jobs", "Direct", context=context, template=TEMPLATE
            )
        )
        errors = slot_checks()
        assert [error.id for error in errors] == ["skeleton.E056"]
        assert "sk_jobs.direct" in errors[0].msg and "register_dashboard_widget" in errors[0].hint
    assert isinstance(get_contribution("sk_flows.box").context, WidgetContext)


def test_skeleton_slots_lists_the_widgets_as_contributions_of_the_dashboard():
    register_dashboard_widget(widget())
    register_dashboard_widget(widget("sk_jobs.summary", owner_app="sk_jobs"))
    out = StringIO()
    call_command("skeleton_slots", "--json", stdout=out)
    [dashboard] = json.loads(out.getvalue())["slots"]
    assert (dashboard["name"], dashboard["owner_app"], dashboard["kind"], dashboard["subject"]) == (
        "skeleton.dashboard",
        "skeleton",
        "panel",
        ["organization_id"],
    )
    assert [(item["name"], item["owner_app"], item["inert"]) for item in dashboard["contributions"]] == [
        ("sk_flows.box", "sk_flows", False),
        ("sk_jobs.summary", "sk_jobs", False),
    ]


def test_system_ready_declared_the_dashboard_slot(monkeypatch):
    monkeypatch.undo()  # The real registries, as SystemConfig.ready() left them.
    assert slots.get_slot("skeleton.dashboard") == DASHBOARD_SLOT
