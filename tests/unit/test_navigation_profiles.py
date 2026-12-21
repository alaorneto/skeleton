"""Order, gates, variants and counts of the menu entries of an app (#1483): manifest and pure rules."""

import json

import pytest
from django.core.exceptions import ImproperlyConfigured

from skeleton.system import navigation_counts
from skeleton.system.app_registry import MenuEntry, MenuVariant
from skeleton.system.applications import WORK_SUBJECT, _passes_extra_gate, rail_groups
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest

READ = "project_demo.item:read"


@pytest.fixture
def manifest():
    value = manifest_template(
        app_id="org.test.demo",
        app_label="project_demo",
        package_name="package_demo",
        publisher="test-publisher",
        app_config_class="DemoConfig",
        service_classes=["DemoService"],
    )
    value["compatibility"]["skeleton"] = ">=0.42.0,<1.0.0"
    value["runtime"]["navigation"] = [
        {
            "label": "Meu fechamento",
            "url_name": "project_demo:mine",
            "table_key": "project_demo.item",
            "subject": "Meu trabalho",
            "order": 30,
            "capability": "members.view",
            "permission": READ,
            "variants": [
                {
                    "permission": "project_demo.item:update",
                    "label": "Fechamento",
                    "url_name": "project_demo:home",
                    "subject": "Financeiro",
                    "order": 10,
                }
            ],
        }
    ]
    return json.loads(canonical_json(value))


def test_order_gates_and_variants_are_declared_in_the_manifest(manifest):
    entry = validate_manifest(manifest)["runtime"]["navigation"][0]
    assert entry["order"] == 30
    assert entry["variants"][0]["label"] == "Fechamento"


def test_refusals_of_the_new_navigation_fields(manifest, subtests):
    cases = [
        ("order", {"order": -1}, "navigation order"),
        ("order type", {"order": True}, "navigation order"),
        ("capability", {"capability": "everything"}, "navigation capability"),
        ("permission", {"permission": "project_demo.item:fly"}, "navigation permission"),
        ("variants type", {"variants": {}}, "navigation variants"),
        ("variant without gate", {"variants": [{"label": "X"}]}, "names the capability or the permission"),
        ("foreign route", {"variants": [{"permission": READ, "url_name": "other:home"}]}, "route of the application"),
        ("unknown field", {"variants": [{"permission": READ, "icon": "home"}]}, None),
    ]
    for case, change, message in cases:
        with subtests.test(case=case):
            value = json.loads(canonical_json(manifest))
            value["runtime"]["navigation"][0].update(change)
            with pytest.raises(PackageError, match=message):
                validate_manifest(value)
    with subtests.test(case="floor"):
        low = json.loads(canonical_json(manifest))
        low["compatibility"]["skeleton"] = ">=0.41.0,<1.0.0"
        with pytest.raises(PackageError, match="core minimum of 0.42.0"):
            validate_manifest(low)


def test_the_extra_gate_asks_every_condition_it_names(subtests):
    permissions = {("project_demo.item", "read")}
    cases = [
        (MenuEntry("A", "a:b", "a.b"), True),
        (MenuEntry("A", "a:b", "a.b", permission=READ), True),
        (MenuVariant(permission="project_demo.item:update"), False),
        (MenuVariant(capability="members.view"), True),
        (MenuVariant(capability="roles.manage", permission=READ), False),
    ]
    for gated, expected in cases:
        with subtests.test(gated=gated):
            assert _passes_extra_gate(gated, permissions=permissions, capabilities={"members.view"}) is expected


def entry(label, subject=""):
    return {"label": label, "subject": subject}


def names(groups):
    return [(group["subject"], [item["label"] for item in group["entries"]]) for group in groups]


def test_tasks_open_the_group_of_work_or_stay_beside_the_start():
    tasks = {"label": "Tarefas"}
    top, groups = rail_groups([entry("Notas"), entry("Chamados", "trabalho")], tasks=tasks)
    assert top == []
    assert names(groups) == [(WORK_SUBJECT, ["Tarefas", "Chamados"]), ("", ["Notas"])]
    top, groups = rail_groups([entry("Notas")], tasks=tasks)
    assert [item["label"] for item in top] == ["Tarefas"]
    assert names(groups) == [("", ["Notas"])]
    assert rail_groups([], tasks=tasks) == ([tasks], [])
    assert rail_groups([entry("Notas")])[0] == []


def test_registration_of_a_count(monkeypatch):
    monkeypatch.setattr(navigation_counts, "_counts", {})

    def count(*, actor):
        return 1

    navigation_counts.register_navigation_count("project_demo:home", count)
    navigation_counts.register_navigation_count("project_demo:home", count)  # the same one: no-op
    for name, value in (("project_demo:home", lambda *, actor: 2), ("project_demo", count), ("project_demo:x", 3)):
        with pytest.raises(ImproperlyConfigured):
            navigation_counts.register_navigation_count(name, value)
    assert navigation_counts.registered_navigation_counts() == frozenset({"project_demo:home"})
