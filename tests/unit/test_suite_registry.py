"""The installed suite in the core registry and its checks (#1149)."""

from dataclasses import replace

import pytest
from django.core.exceptions import ValidationError

from skeleton.system import app_registry
from skeleton.system.app_registry import (
    AppManifest,
    SuiteManifest,
    all_suites,
    get_suite,
    load_suites,
    register_suite,
    suite_member_labels,
    suite_of,
)
from skeleton.system.checks.suites import suite_checks

SUITE = "com.example.acme"
RECORD = {
    "version": "1.4.0",
    "digest": "b" * 64,
    "publisher": "acme",
    "name": "Acme",
    "description": "Gestão Acme.",
    "documentation_root": "docs",
    "configuration": [
        {"name": "region", "type": "str", "default": "sul", "label": "Região"},
        {"name": "seats", "type": "int", "default": 3, "managed_by": "platform"},
    ],
    "icon": '<path d="M4 4h16"/>',
    "compatibility": {"skeleton": ">=0.21.0", "python": ">=3.12"},
    "dependencies": {},
    "conflicts": {},
    "members": {"required": ["com.example.acme.b", "com.example.acme.a"], "optional": ["com.example.acme.c"]},
    "origin": "installed",
}


def app(label, version="1.4.0", *, suite=SUITE):
    canonical = {"suite": suite} if suite else {}
    return AppManifest(
        app_label=label,
        label=label.title(),
        description="",
        app_id=f"com.example.acme.{label[-1]}",
        version=version,
        canonical=canonical,
    )


@pytest.fixture
def registry(monkeypatch):
    """Empty app and suite registries for one test; the originals come back afterwards."""
    monkeypatch.setattr(app_registry, "_manifests", {})
    monkeypatch.setattr(app_registry, "_suites", {})
    return app_registry


class Inventory:
    def __init__(self, suites):
        self.suites = suites


def test_the_inventory_record_becomes_an_immutable_suite_manifest(registry):
    load_suites(Inventory({SUITE: RECORD}))
    suite = get_suite(SUITE)
    assert all_suites() == (suite,)
    assert (suite.name, suite.description, suite.version, suite.publisher) == ("Acme", "Gestão Acme.", "1.4.0", "acme")
    # The order of the suite manifest, required first.
    assert suite.members == ("com.example.acme.b", "com.example.acme.a", "com.example.acme.c")
    assert suite.optional == ("com.example.acme.c",)
    region, seats = suite.configuration_fields
    assert (region.name, region.value_type, region.default, region.label) == ("region", str, "sul", "Região")
    assert (seats.value_type, seats.managed_by, seats.section_id) == (int, "platform", None)
    assert suite.icon == RECORD["icon"] and suite.documentation_root == "docs"
    with pytest.raises(AttributeError):
        suite.version = "2.0.0"  # type: ignore[misc]
    load_suites(None)  # No inventory: nothing registered, nothing removed.
    assert all_suites() == (suite,)


def test_suite_of_answers_for_members_only(registry):
    load_suites(Inventory({SUITE: RECORD}))
    for label in ("acme_a", "acme_b", "acme_c"):
        registry._manifests[label] = app(label)
    registry._manifests["loose"] = app("loose", suite=None)
    assert suite_of("acme_a") == get_suite(SUITE) and suite_of("acme_c") == get_suite(SUITE)
    assert suite_of("loose") is None and suite_of("missing") is None
    assert list(suite_member_labels(get_suite(SUITE)).items()) == [
        ("com.example.acme.b", "acme_b"),
        ("com.example.acme.a", "acme_a"),
        ("com.example.acme.c", "acme_c"),
    ]


def test_register_suite_refuses_incoherent_suites(registry, subtests):
    good = SuiteManifest.from_inventory(SUITE, RECORD)
    register_suite(good)
    register_suite(good)  # The same suite again is idempotent.
    other = {**RECORD, "members": {"required": ["com.example.acme.a"], "optional": []}}
    cases = {
        "another suite under the same id": SuiteManifest.from_inventory(SUITE, other),
        "a member of another suite": SuiteManifest.from_inventory("com.example.other", other),
        "unstable id": SuiteManifest.from_inventory("Acme Suite", other),
        "no required member": SuiteManifest.from_inventory(
            "com.example.none", {**RECORD, "members": {"required": [], "optional": ["com.example.z"]}}
        ),
        "the suite as its own member": SuiteManifest.from_inventory(
            "com.example.self", {**RECORD, "members": {"required": ["com.example.self"], "optional": []}}
        ),
    }
    for name, suite in cases.items():
        with subtests.test(name), pytest.raises(ValidationError):
            register_suite(suite)
    with pytest.raises(ValidationError):
        SuiteManifest.from_inventory(SUITE, {**RECORD, "configuration": [{"name": "api_token", "type": "str"}]})


def _codes(problems):
    return sorted((problem.id, problem.obj) for problem in problems)


def test_checks_accept_a_coherent_suite_and_name_each_divergence(registry, subtests):
    load_suites(Inventory({SUITE: RECORD}))
    members = {label: app(label) for label in ("acme_a", "acme_b", "acme_c")}
    registry._manifests.update(members)
    assert suite_checks() == []
    cases = {
        "required member missing": ({"acme_b": None}, [("skeleton.E063", SUITE)]),
        "member at another version": ({"acme_a": app("acme_a", "1.3.0")}, [("skeleton.E063", SUITE)]),
        "member that does not declare the suite": ({"acme_c": app("acme_c", suite=None)}, [("skeleton.E063", SUITE)]),
        "standalone app of a suite not installed": (
            {"acme_d": app("acme_d", suite="com.example.later")},
            [("skeleton.W063", "acme_d")],
        ),
    }
    for name, (changes, expected) in cases.items():
        with subtests.test(name):
            registry._manifests.clear()
            registry._manifests.update(members)
            for label, manifest in changes.items():
                if manifest is None:
                    registry._manifests.pop(label)
                else:
                    registry._manifests[label] = manifest
            problems = suite_checks()
            assert _codes(problems) == expected
            assert not any("/" in problem.msg.replace("docs/updates.md", "") for problem in problems)


def test_the_suite_icon_is_rebuilt_by_the_core_and_anything_else_dropped(registry, subtests):
    """#1141: the inventory text is never drawn as HTML as it is."""
    cases = {
        "geometry": ('<path d="M4 4h16"/>', '<path d="M4 4h16"/>'),
        "script": ("<script>alert(1)</script>", None),
        "attribute": ('<path d="M4 4h16" onload="x()"/>', None),
        "broken": ("<path", None),
        "empty": ("", None),
    }
    for name, (icon, expected) in cases.items():
        with subtests.test(name):
            suite = SuiteManifest.from_inventory(SUITE, {**RECORD, "icon": icon})
            assert suite.icon == expected


def test_navigation_groups_members_under_their_suite_in_manifest_order(registry):
    """#1141: presentation only; the entries given are the only ones placed."""
    from skeleton.system.suites import group_by_suite

    load_suites(Inventory({SUITE: RECORD}))
    for label in ("acme_a", "acme_b", "acme_c"):
        registry._manifests[label] = app(label)
    registry._manifests["loose"] = app("loose", suite=None)
    entries = [
        {"app_label": "loose", "label": "Loose"},
        {"app_label": "acme_a", "label": "A1"},
        {"app_label": "acme_a", "label": "A2"},
        {"app_label": "acme_b", "label": "B"},
    ]
    [suite, standalone] = group_by_suite(entries)
    assert suite["suite"]["suite_id"] == SUITE and suite["suite"]["name"] == "Acme"
    assert [entry["label"] for entry in suite["entries"]] == ["B", "A1", "A2"]  # b before a, as in the manifest.
    assert standalone == {"suite": None, "entries": [{"app_label": "loose", "label": "Loose"}]}
    assert group_by_suite([entries[0]]) == [{"suite": None, "entries": [entries[0]]}]
    assert group_by_suite([]) == [{"suite": None, "entries": []}]


def test_the_menu_keeps_the_suite_order_when_grouped_by_subject(registry):
    """#1316: members in the suite's order, standalone apps after; a lone subject never goes first."""
    from skeleton.system.applications import group_by_subject, in_suite_order

    load_suites(Inventory({SUITE: RECORD}))
    for label in ("acme_a", "acme_b"):
        registry._manifests[label] = app(label)
    registry._manifests["loose"] = app("loose", suite=None)
    # The order of the app labels, as navigation_for_user reads the manifests.
    entries = [
        {"app_label": "acme_a", "label": "A1", "subject": "Atendimento"},
        {"app_label": "acme_a", "label": "A2", "subject": "Atendimento"},
        {"app_label": "acme_b", "label": "B", "subject": "Gestão"},
        {"app_label": "loose", "label": "Loose", "subject": "Atendimento"},
    ]
    ordered = in_suite_order(entries)
    assert [entry["label"] for entry in ordered] == ["B", "A1", "A2", "Loose"]
    groups = group_by_subject(ordered)
    assert [(group["subject"], [entry["label"] for entry in group["entries"]]) for group in groups] == [
        ("Atendimento", ["A1", "A2", "Loose", "B"])
    ]
    assert in_suite_order([]) == []


def test_a_suite_under_development_is_checked_but_may_be_loaded_in_part(registry, monkeypatch, subtests):
    """#1192: the suite of SKELETON_DEV_APPS: members left out are fine, a divergent version is not."""
    from skeleton.conf import dev_apps

    development = {**RECORD, "origin": "development", "members": {**RECORD["members"], "optional": []}}
    load_suites(None, {SUITE: development})
    assert get_suite(SUITE).origin == "development"
    monkeypatch.setattr(dev_apps, "registered_checkouts", lambda: {"acme_a": None, "acme_d": None})
    cases = {
        "only one member loaded": ({"acme_a": app("acme_a")}, []),
        "member at another version": ({"acme_a": app("acme_a", "1.3.0")}, [("skeleton.E063", SUITE)]),
        "checkout of a suite without its suite.json": (
            {"acme_d": replace(app("acme_d", suite="com.example.later"), package_name="acme_d")},
            [("skeleton.W063", "acme_d")],
        ),
    }
    for name, (manifests, expected) in cases.items():
        with subtests.test(name):
            registry._manifests.clear()
            registry._manifests.update(manifests)
            problems = suite_checks()
            assert _codes(problems) == expected
            if expected == [("skeleton.E063", SUITE)]:
                assert "suite-version" in problems[0].hint
            if expected == [("skeleton.W063", "acme_d")]:
                assert "suite.json" in problems[0].msg


def test_a_suite_under_development_never_replaces_an_installed_one(registry):
    from django.core.exceptions import ImproperlyConfigured

    with pytest.raises(ImproperlyConfigured):
        load_suites(Inventory({SUITE: RECORD}), {SUITE: {**RECORD, "origin": "development"}})
