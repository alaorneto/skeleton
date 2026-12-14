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
    # It never passes ahead of the group it joins (#1316): the suite's order stays.
    assert labels(first) == [("Financeiro", ["Faturas", "Contas", "Estoque"])]


def test_without_subjects_everything_is_one_group_without_heading():
    assert labels(group_by_subject([entry("Notas"), entry("Tarefas")])) == [("", ["Notas", "Tarefas"])]
    assert labels(group_by_subject([entry("Estoque", "Operação")])) == [("", ["Estoque"])]
    assert labels(group_by_subject([])) == [("", [])]
