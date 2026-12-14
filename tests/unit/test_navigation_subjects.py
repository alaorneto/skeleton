"""The rail groups app entries by subject, never by suite (#1276): manifest field and grouping."""

import json

import pytest

from skeleton.system.applications import group_by_subject
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest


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
    value["compatibility"]["skeleton"] = ">=0.26.0,<1.0.0"
    value["runtime"]["navigation"] = [
        {"label": "Demo", "url_name": "demo:home", "table_key": "project_demo.item", "subject": "Financeiro"}
    ]
    return json.loads(canonical_json(value))


def entry(label, subject=""):
    return {"label": label, "subject": subject}


def labels(groups):
    return [(group["subject"], [item["label"] for item in group["entries"]]) for group in groups]


def test_a_navigation_entry_declares_its_subject(manifest):
    assert validate_manifest(manifest)["runtime"]["navigation"][0]["subject"] == "Financeiro"


def test_navigation_subject_refusals(manifest, subtests):
    cases = [
        ("empty", ""),
        ("spaces", " Financeiro "),
        ("long", "x" * 41),
        ("type", 3),
        ("two lines", "Finan\nceiro"),
    ]
    for case, subject in cases:
        with subtests.test(case=case):
            value = json.loads(canonical_json(manifest))
            value["runtime"]["navigation"][0]["subject"] = subject
            with pytest.raises(PackageError, match="navigation subject"):
                validate_manifest(value)
    with subtests.test(case="floor"):
        low = json.loads(canonical_json(manifest))
        low["compatibility"]["skeleton"] = ">=0.25.0,<1.0.0"
        with pytest.raises(PackageError, match="navigation subject requires a core minimum of 0.26.0"):
            validate_manifest(low)


def test_entries_group_by_subject_in_the_order_they_appear():
    groups = group_by_subject(
        [
            entry("Faturas", "Financeiro"),
            entry("Agenda", "Atendimento"),
            entry("Contas", "financeiro"),
            entry("Fila", "Atendimento"),
            entry("Notas"),
        ]
    )
    assert labels(groups) == [
        ("Financeiro", ["Faturas", "Contas"]),
        ("Atendimento", ["Agenda", "Fila"]),
        ("", ["Notas"]),
    ]


def test_a_subject_of_one_entry_joins_the_nearest_group():
    groups = group_by_subject(
        [entry("Faturas", "Financeiro"), entry("Contas", "Financeiro"), entry("Estoque", "Operação")]
    )
    assert labels(groups) == [("Financeiro", ["Faturas", "Contas", "Estoque"])]
    first = group_by_subject(
        [entry("Estoque", "Operação"), entry("Faturas", "Financeiro"), entry("Contas", "Financeiro")]
    )
    assert labels(first) == [("Financeiro", ["Faturas", "Contas", "Estoque"])]  # After the group (#1316).


def test_without_subjects_everything_is_one_group_without_heading():
    assert labels(group_by_subject([entry("Notas"), entry("Tarefas")])) == [("", ["Notas", "Tarefas"])]
    assert labels(group_by_subject([entry("Estoque", "Operação")])) == [("", ["Estoque"])]
    assert labels(group_by_subject([])) == [("", [])]


def test_a_subject_of_one_entry_never_jumps_ahead_of_the_group_it_joins():
    """#1316: the work of the day first; a lone subject that comes first goes to the group's end."""
    groups = group_by_subject(
        [
            entry("Financeiro", "Gestão"),
            entry("Agenda médica", "Atendimento"),
            entry("Pacientes", "Atendimento"),
            entry("Prontuário", "Atendimento"),
        ]
    )
    assert labels(groups) == [("Atendimento", ["Agenda médica", "Pacientes", "Prontuário", "Financeiro"])]


class _Suite:
    def __init__(self, *labels):
        self.labels = labels


def _app(label, subject=""):
    from skeleton.system.app_registry import AppManifest, MenuEntry

    entry = MenuEntry(label=label.title(), url_name=f"{label}:home", table_key=f"{label}.item", subject=subject)
    return AppManifest(app_label=label, label=label, description="", navigation=(entry,))


@pytest.fixture
def suites(monkeypatch):
    """Installed suites as all_suites() and suite_member_labels() give them, in members order."""
    from skeleton.system import app_registry

    installed: list[_Suite] = []
    monkeypatch.setattr(app_registry, "all_suites", lambda: tuple(installed))
    monkeypatch.setattr(app_registry, "suite_member_labels", lambda suite: {f"id.{x}": x for x in suite.labels})
    return installed


def test_apps_follow_the_members_order_of_their_suite_then_the_others(suites):
    """#1316: members [b, a] put b first, whatever the order of the app labels."""
    from skeleton.system.applications import in_suite_order

    apps = [_app(label) for label in ("acme_a", "acme_b", "loose", "other_z", "other_y")]
    suites.extend([_Suite("acme_b", "acme_a"), _Suite("other_z", "other_y")])
    assert [item.app_label for item in in_suite_order(apps)] == ["acme_b", "acme_a", "other_z", "other_y", "loose"]
    suites.clear()
    assert in_suite_order(apps) == apps, "Without suites the order does not change."


def test_the_rail_entries_keep_the_suite_order_with_or_without_subjects(suites, monkeypatch):
    """#1316: navigation_for_user lists a suite's apps in members order, before grouping by subject."""
    from types import SimpleNamespace

    from skeleton.common.models import SecuredRecord
    from skeleton.system import app_icons, applications, navigation_visibility, registry

    class Item(SecuredRecord):
        class Meta:
            abstract = True
            app_label = "acme"

    apps = [_app("acme_a"), _app("acme_b")]
    suites.append(_Suite("acme_b", "acme_a"))
    monkeypatch.setattr(applications, "all_apps", lambda: apps)
    monkeypatch.setattr(applications, "application_states", lambda: {a.app_label: {"effective": True} for a in apps})
    monkeypatch.setattr(applications, "current_context", lambda: SimpleNamespace(organization_id="org"))
    monkeypatch.setattr(applications, "reverse", lambda name, kwargs: "/" + name)
    monkeypatch.setattr(registry, "get_spec", lambda key: SimpleNamespace(model=Item, expose_api=True))
    monkeypatch.setattr(navigation_visibility, "navigation_visible", lambda label, actor: True)
    monkeypatch.setattr(app_icons, "icons_shared_between_apps", lambda: set())
    monkeypatch.setattr(app_icons, "entry_icon", lambda m, e, shared: SimpleNamespace(concept="apps", markup=""))
    allowed = {(Item._meta.label_lower, "read")}
    entries = applications.navigation_for_user(object(), permissions=allowed)
    assert [item["app_label"] for item in entries] == ["acme_b", "acme_a"]
    assert labels(group_by_subject(entries)) == [("", ["Acme_B", "Acme_A"])]
    apps[:] = [_app("acme_a", "Atendimento"), _app("acme_b", "Atendimento")]
    entries = applications.navigation_for_user(object(), permissions=allowed)
    assert labels(group_by_subject(entries)) == [("Atendimento", ["Acme_B", "Acme_A"])]
