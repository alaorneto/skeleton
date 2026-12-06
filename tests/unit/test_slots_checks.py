"""Checks E055/E056/W056 and the skeleton_slots listing (#1053), without a database.

Each test starts from an empty slot registry; routes come from a test URLconf so a url_name can
resolve with the organization and the subject.
"""

import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError, SystemCheckError
from django.http import HttpResponse
from django.urls import include, path

from skeleton.system import slots
from skeleton.system.checks.slots import slot_checks
from skeleton.system.slots import Highlight, Slot, SlotContribution, contribute, declare_slot
from skeleton.tenancy.routing import ORG

TEMPLATE = "skeleton/web/pages/widget-unavailable.html"
TABLE = "sk_tenancy.organizationsettings"


def view(request, **kwargs):
    return HttpResponse()


class Routes:
    """A URLconf whose routes take the organization and a customer, like a route of an app."""

    urlpatterns = [
        path(
            "",
            include(
                (
                    [
                        path(f"{ORG}customers/<uuid:customer_id>/points/", view, name="points"),
                        path(f"{ORG}overview/", view, name="overview"),
                    ],
                    "sk_jobs",
                ),
                namespace="sk_jobs",
            ),
        )
    ]


def context(*, request, actor, **subject):
    return Highlight(label="Cliente desde", value="2019")


def slot(slug="customer_highlights", kind="highlight", **values):
    values = {"subject": ("customer_id",), "label": "Destaques", **values}
    owner = values.pop("owner_app", "sk_flows")
    return Slot(name=f"{owner}.{slug}", owner_app=owner, kind=kind, **values)


def contribution(slug="loyalty", slot_name="sk_flows.customer_highlights", **values):
    values = {"label": "Fidelidade", "context": context, **values}
    owner = values.pop("owner_app", "sk_jobs")
    return SlotContribution(slot=slot_name, name=f"{owner}.{slug}", owner_app=owner, **values)


@pytest.fixture(autouse=True)
def registry(monkeypatch, settings):
    monkeypatch.setattr(slots, "_slots", {})
    monkeypatch.setattr(slots, "_contributions", {})
    monkeypatch.setattr(slots, "_warned", set())
    settings.ROOT_URLCONF = Routes
    settings.SKELETON_SLOTS_STRICT = False


def declare_every_kind():
    declare_slot(slot())
    declare_slot(slot("customer_notices", "notice"))
    declare_slot(slot("customer_panels", "panel", limit=50))
    declare_slot(slot("customer_actions", "action", audience="external"))
    declare_slot(slot("customer_tabs", "tab", limit=1))
    declare_slot(slot("home", "panel", owner_app="skeleton", subject=("organization_id",)))


def contribute_to_every_kind():
    contribute(contribution(table_key=TABLE, action="update"))
    contribute(contribution("notice", "sk_flows.customer_notices", capability="flows.manage"))
    contribute(contribution("panel", "sk_flows.customer_panels", template=TEMPLATE))
    contribute(contribution("act", "sk_flows.customer_actions", context=None, url_name="sk_jobs:points", method="post"))
    contribute(contribution("tab", "sk_flows.customer_tabs", context=None, url_name="sk_jobs:points"))
    contribute(contribution("home", "skeleton.home", template=TEMPLATE))


def test_correct_declarations_of_every_kind_report_nothing():
    declare_every_kind()
    contribute_to_every_kind()
    assert slot_checks() == []


def test_each_slot_problem_is_an_e055_error_with_a_hint(subtests):
    cases = {
        "owner app not installed": (slot(owner_app="nope_app"), "owner_app"),
        "unknown kind": (slot(kind="banner"), "kind"),
        "unknown audience": (slot(audience="public"), "audience"),
        "empty subject": (slot(subject=()), "subject"),
        "subject not a tuple": (slot(subject="customer_id"), "subject"),
        "repeated subject": (slot(subject=("customer_id", "customer_id")), "repeated"),
        "subject without _id": (slot(subject=("customer",)), "_id"),
        "subject not an identifier": (slot(subject=("customer-id",)), "_id"),
        "limit zero": (slot(limit=0), "limit"),
        "limit above the maximum": (slot(limit=51), "limit"),
        "limit not an integer": (slot(limit=True), "limit"),
    }
    for name, (item, word) in cases.items():
        with subtests.test(name):
            slots._slots.clear()
            declare_slot(item)
            errors = slot_checks()
            assert [error.id for error in errors] == ["skeleton.E055"]
            assert errors[0].msg.startswith(f"Slot {item.name}:") and word in errors[0].msg
            assert errors[0].hint


def test_each_contribution_problem_is_an_e056_error_with_a_hint(subtests):
    declare_every_kind()
    cases = {
        "owner app not installed": (contribution(owner_app="nope_app"), "owner_app"),
        "template outside a panel": (contribution(template=TEMPLATE), "template"),
        "panel without template": (contribution("p", "sk_flows.customer_panels"), "template"),
        "url_name outside action or tab": (contribution(url_name="sk_jobs:points"), "url_name"),
        "action without url_name": (contribution("a", "sk_flows.customer_actions", context=None), "url_name"),
        "tab without url_name": (contribution("t", "sk_flows.customer_tabs", context=None), "url_name"),
        "post outside an action": (
            contribution("t", "sk_flows.customer_tabs", context=None, url_name="sk_jobs:points", method="post"),
            "method",
        ),
        "highlight without context": (contribution(context=None), "context"),
        "notice without context": (contribution("n", "sk_flows.customer_notices", context=None), "context"),
        "missing template": (contribution("p", "sk_flows.customer_panels", template="nope/missing.html"), "template"),
        "url_name that does not exist": (
            contribution("a", "sk_flows.customer_actions", context=None, url_name="sk_jobs:nope"),
            "url_name",
        ),
        "url_name without the subject": (
            contribution("a", "sk_flows.customer_actions", context=None, url_name="sk_jobs:overview"),
            "customer_id",
        ),
        "unknown table": (contribution(table_key="nope.table"), "table_key"),
        "invalid action": (contribution(action="drop"), "action"),
    }
    for name, (item, word) in cases.items():
        with subtests.test(name):
            slots._contributions.clear()
            contribute(item)
            errors = slot_checks()
            assert [error.id for error in errors] == ["skeleton.E056"]
            assert errors[0].msg.startswith(f"Slot contribution {item.name}:") and word in errors[0].msg
            assert errors[0].hint


def test_a_contribution_to_a_slot_not_declared_is_inert_unless_strict(settings):
    contribute(contribution("elsewhere", "absent_app.customer_highlights", template="nope/missing.html"))
    assert slot_checks() == []  # Not checked at all: the owner app is not installed here.
    settings.SKELETON_SLOTS_STRICT = True
    warnings = slot_checks()
    assert [warning.id for warning in warnings] == ["skeleton.W056"]
    assert "sk_jobs.elsewhere" in warnings[0].msg and "absent_app.customer_highlights" in warnings[0].msg
    declare_every_kind()
    contribute_to_every_kind()
    assert [warning.id for warning in slot_checks()] == ["skeleton.W056"]  # Declared slots never warn.


def test_manage_py_check_reports_the_slot_errors():
    declare_slot(slot(kind="banner"))
    contribute(contribution("p", "sk_flows.customer_panels"))
    declare_slot(slot("customer_panels", "panel"))
    with pytest.raises(SystemCheckError) as raised:
        call_command("check")
    assert "skeleton.E055" in str(raised.value) and "skeleton.E056" in str(raised.value)


def listing(*args):
    from io import StringIO

    out = StringIO()
    call_command("skeleton_slots", *args, stdout=out)
    return out.getvalue()


def test_skeleton_slots_json_lists_slots_contributions_and_inert_ones():
    declare_slot(slot())
    declare_slot(slot("customer_tabs", "tab", limit=3))
    contribute(contribution(order=200))
    contribute(contribution("anniversary", order=10, owner_app="sk_flows"))
    contribute(contribution("elsewhere", "absent_app.invoice_notices"))
    first = listing("--json")
    assert listing("--json") == first  # Stable output.
    assert json.loads(first) == {
        "slots": [
            {
                "name": "absent_app.invoice_notices",
                "declared": False,
                "owner_app": None,
                "kind": None,
                "audience": None,
                "subject": [],
                "limit": None,
                "label": None,
                "contributions": [{"name": "sk_jobs.elsewhere", "owner_app": "sk_jobs", "order": 100, "inert": True}],
            },
            {
                "name": "sk_flows.customer_highlights",
                "declared": True,
                "owner_app": "sk_flows",
                "kind": "highlight",
                "audience": "member",
                "subject": ["customer_id"],
                "limit": 12,
                "label": "Destaques",
                "contributions": [
                    {"name": "sk_flows.anniversary", "owner_app": "sk_flows", "order": 10, "inert": False},
                    {"name": "sk_jobs.loyalty", "owner_app": "sk_jobs", "order": 200, "inert": False},
                ],
            },
            {
                "name": "sk_flows.customer_tabs",
                "declared": True,
                "owner_app": "sk_flows",
                "kind": "tab",
                "audience": "member",
                "subject": ["customer_id"],
                "limit": 3,
                "label": "Destaques",
                "contributions": [],
            },
        ]
    }
    only_jobs = json.loads(listing("--json", "--app", "sk_jobs"))["slots"]
    assert [(entry["name"], [item["name"] for item in entry["contributions"]]) for entry in only_jobs] == [
        ("absent_app.invoice_notices", ["sk_jobs.elsewhere"]),
        ("sk_flows.customer_highlights", ["sk_jobs.loyalty"]),
    ]
    only_flows = json.loads(listing("--json", "--app", "sk_flows"))["slots"]
    assert [entry["name"] for entry in only_flows] == ["sk_flows.customer_highlights", "sk_flows.customer_tabs"]
    assert len(only_flows[0]["contributions"]) == 2  # The owner sees every contribution to its slots.


def test_skeleton_slots_text_output_and_unknown_app():
    assert listing() == "No slots or contributions.\n"
    declare_slot(slot())
    contribute(contribution())
    contribute(contribution("elsewhere", "absent_app.invoice_notices"))
    text = listing()
    assert "sk_flows.customer_highlights  owner sk_flows, highlight, member, subject customer_id, limit 12" in text
    assert "sk_jobs.loyalty  (sk_jobs)" in text
    assert "absent_app.invoice_notices  not declared by any installed app" in text
    assert "sk_jobs.elsewhere  (sk_jobs, inert)" in text
    with pytest.raises(CommandError):
        listing("--app", "nope_app")


def test_service_api_inspection_lists_the_slots_of_each_app():
    from skeleton.service_api.inspection import AppSlots, app_slots

    assert app_slots() == {}
    declared = declare_slot(slot())
    mine = contribute(contribution())
    theirs = contribute(contribution("elsewhere", "absent_app.invoice_notices", owner_app="sk_flows"))
    assert app_slots() == {
        "sk_flows": AppSlots(slots=(declared,), contributions=(theirs,)),
        "sk_jobs": AppSlots(contributions=(mine,)),
    }


def test_deferred_is_only_for_a_member_panel_and_needs_its_core_floor(monkeypatch, subtests):
    """#1166: a deferred panel runs in a route of its own, which only member panel slots have."""
    from types import SimpleNamespace

    from skeleton.system import app_registry

    declare_every_kind()
    declare_slot(slot("portal_panels", "panel", audience="external"))
    panel = {"template": TEMPLATE, "deferred": True}
    cases = {
        "deferred in a highlight slot": contribution(deferred=True),
        "deferred in an external panel slot": contribution("pp", "sk_flows.portal_panels", **panel),
    }
    for name, item in cases.items():
        with subtests.test(name):
            slots._contributions.clear()
            contribute(item)
            errors = slot_checks()
            assert [error.id for error in errors] == ["skeleton.E056"] and "deferred" in errors[0].msg
    with subtests.test("a member panel takes it"):
        slots._contributions.clear()
        contribute(contribution("p", "sk_flows.customer_panels", **panel))
        assert slot_checks() == []
    for floor, expected in ((">=0.19.0,<1.0.0", ["skeleton.E056"]), (">=0.20.0,<1.0.0", [])):
        with subtests.test(f"an app declaring {floor}"):
            manifest = SimpleNamespace(canonical={"compatibility": {"skeleton": floor}})
            monkeypatch.setattr(app_registry, "get_app", lambda label, manifest=manifest: manifest)
            errors = slot_checks()
            assert [error.id for error in errors] == expected
            if expected:
                assert "compatibility.skeleton" in errors[0].msg and "0.20.0" in errors[0].hint
