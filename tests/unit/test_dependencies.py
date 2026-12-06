"""Structured dependency resolution, independent of built artifacts and of the platform."""

import random

import pytest

from skeleton.system.dependencies import (
    MESSAGES,
    SetChoice,
    dependency_closure,
    dependents_of,
    resolve_dependencies,
    solve_component_set,
)
from skeleton.system.packages import (
    PackageError,
    _catalog,
    manifest_template,
    validate_dependency_graph,
    validate_manifest,
)

TARGET = {"core": "0.3.0", "python": "3.14.0", "django": "6.1.3"}


def app(name, version="0.1.0", **dependencies):
    manifest = manifest_template(
        app_id=f"org.test.{name}",
        app_label=f"project_{name}",
        package_name=name,
        publisher="test-publisher",
        version=version,
    )
    manifest["dependencies"] = {f"org.test.{key}": spec for key, spec in dependencies.items()}
    return manifest


def codes(resolution):
    return [problem.code for problem in resolution.problems]


def test_order_is_dependency_first_and_matches_legacy_wrapper():
    base, middle, top = app("base"), app("middle", base=">=0.1"), app("top", middle=">=0.1", base=">=0.1")
    resolution = resolve_dependencies([top, middle, base], **TARGET)
    assert resolution.ok
    assert resolution.order == ("org.test.base", "org.test.middle", "org.test.top")
    assert validate_dependency_graph([top, base, middle], **TARGET) == list(resolution.order)


def test_reports_every_problem_with_structured_details():
    present = app("present", "0.1.0")
    consumer = app("consumer", absent=">=1.0", present=">=0.2,<1.0")
    consumer["conflicts"] = {"org.test.present": "<0.5"}
    consumer["compatibility"]["django"] = ">=7.0"
    resolution = resolve_dependencies([consumer, present], **TARGET)
    assert codes(resolution) == [
        "incompatible_platform",
        "missing_dependency",
        "incompatible_dependency_version",
        "conflicting_release",
    ]
    platform, missing, version, conflict = (problem.as_dict() for problem in resolution.problems)
    assert platform == {
        "code": "incompatible_platform",
        "component": "org.test.consumer",
        "dependency": "django",
        "required": ">=7.0",
        "found": "6.1.3",
    }
    assert missing == {
        "code": "missing_dependency",
        "component": "org.test.consumer",
        "dependency": "org.test.absent",
        "required": ">=1.0",
    }
    assert version["found"] == "0.1.0" and version["required"] == ">=0.2,<1.0"
    assert conflict["dependency"] == "org.test.present"
    with pytest.raises(PackageError, match="Incompatible django version for org.test.consumer"):
        validate_dependency_graph([consumer, present], **TARGET)


def test_cycle_is_reported_once_with_its_path():
    first, second = app("first", second=">=0"), app("second", first=">=0")
    resolution = resolve_dependencies([first, second], **TARGET)
    assert codes(resolution) == ["dependency_cycle"]
    assert resolution.problems[0].path == ("org.test.first", "org.test.second", "org.test.first")
    with pytest.raises(PackageError, match="Cyclic component dependency"):
        validate_dependency_graph([first, second], **TARGET)


def test_namespace_collision_is_a_problem_not_a_crash():
    first, second = app("first"), app("second")
    second["package_name"] = first["package_name"]
    second["app_config"] = first["app_config"]
    assert codes(resolve_dependencies([first, second], **TARGET)) == ["namespace_collision"]


def test_dependents_and_closure_are_transitive():
    base, middle, top, other = app("base"), app("middle", base=">=0"), app("top", middle=">=0"), app("other")
    manifests = [base, middle, top, other]
    assert dependents_of(manifests, ["org.test.base"]) == ["org.test.middle", "org.test.top"]
    assert dependents_of(manifests, ["org.test.base", "org.test.middle"]) == ["org.test.top"]
    assert dependents_of(manifests, ["org.test.other"]) == []
    assert dependency_closure(manifests, "org.test.top") == ["org.test.base", "org.test.middle"]


def test_applications_cannot_depend_on_the_core_component():
    manifest = app("consumer")
    manifest["dependencies"] = {"django-skeleton": ">=0.3.0"}
    with pytest.raises(PackageError, match="compatibility.skeleton"):
        validate_manifest(manifest)


def catalog(version, **extra):
    entry = {
        "component_id": "org.test.base",
        "kind": "app",
        "version": "0.1.0",
        "channel": "stable",
        "compatibility": {"skeleton": ">=0.3.0,<1.0.0", "python": ">=3.12,<3.15", "django": ">=5.2,<5.3"},
        "artifact": "base.skapp",
        "digest": "a" * 64,
        "signature": "A" * 86 + "==",
        "publisher": "test-publisher",
        "notes": "",
        "migrations": {"leaves": [], "from_versions": ">=0.0.0"},
        **extra,
    }
    return {
        "catalog_version": version,
        "publisher": "test-publisher",
        "generation": 1,
        "expires_at": "2099-01-01T00:00:00+00:00",
        "entries": [entry],
    }


def test_catalog_v2_carries_dependency_ranges_and_v1_stays_valid():
    assert _catalog(catalog(1))["catalog_version"] == 1
    v2 = _catalog(catalog(2, dependencies={"org.test.lib": ">=1.0"}, conflicts={}))
    assert v2["entries"][0]["dependencies"] == {"org.test.lib": ">=1.0"}
    with pytest.raises(PackageError):
        _catalog(catalog(1, dependencies={}, conflicts={}))
    with pytest.raises(PackageError):
        _catalog(catalog(2))
    with pytest.raises(PackageError):
        _catalog(catalog(2, dependencies={"org.test.lib": "not a range"}, conflicts={}))
    with pytest.raises(PackageError):
        _catalog(catalog(3, dependencies={}, conflicts={}))


def write_migration(directory, name, dependencies):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "__init__.py").write_text("")
    (directory / f"{name}.py").write_text(
        "from django.conf import settings\nfrom django.db import migrations\n\n"
        f"class Migration(migrations.Migration):\n    dependencies = {dependencies}\n    operations = []\n"
    )


def test_static_leaves_follow_branches_merges_and_ignore_other_apps(tmp_path):
    from skeleton.system.packages import static_migration_leaves

    migrations = tmp_path / "migrations"
    write_migration(migrations, "0001_initial", '[("sk_audit", "0002_record_infrastructure")]')
    write_migration(migrations, "0002_left", '[("demo", "0001_initial")]')
    write_migration(
        migrations,
        "0002_right",
        '[("demo", "0001_initial"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]',
    )
    assert static_migration_leaves(migrations, "demo") == {"0002_left", "0002_right"}
    write_migration(migrations, "0003_merge", '[("demo", "0002_left"), ("demo", "0002_right")]')
    assert static_migration_leaves(migrations, "demo") == {"0003_merge"}
    assert static_migration_leaves(tmp_path / "absent", "demo") == set()


def test_static_leaves_are_undetermined_for_computed_dependencies(tmp_path):
    from skeleton.system.packages import static_migration_leaves

    migrations = tmp_path / "migrations"
    write_migration(migrations, "0001_initial", "[]")
    write_migration(migrations, "0002_dynamic", "list(DEPENDENCIES)")
    assert static_migration_leaves(migrations, "demo") is None


def test_build_rejects_manifest_leaves_that_differ_from_migration_files(tmp_path):
    from skeleton.system.packages import build_package, canonical_json

    root = tmp_path / "demo"
    write_migration(root / "migrations", "0001_initial", "[]")
    manifest = app("demo")
    manifest["migrations"]["leaves"] = []
    (tmp_path / "manifest.json").write_bytes(canonical_json(manifest))
    with pytest.raises(
        PackageError, match=r"migrations.leaves \[\] differ from the migration files \['0001_initial'\]"
    ):
        build_package(root, tmp_path / "manifest.json", tmp_path / "out.skapp", tmp_path / "unused.pem")
    assert not (tmp_path / "out.skapp").exists()


def test_catalog_candidates_include_prereleases_in_range():
    from skeleton.system.dependencies import catalog_candidates

    entries = [{"component_id": "org.test.base", "version": "1.2.0rc1", "compatibility": {"core": ">=0.1"}}]
    assert catalog_candidates(entries, "org.test.base", ">=1.0", {"core": "0.3.0"}) == entries


def test_app_prerelease_satisfies_dependent_range():
    base, consumer = app("base", "1.2.0-rc.1"), app("consumer", base=">=1.0.0,<2.0.0")
    resolution = resolve_dependencies([consumer, base], **TARGET)
    assert resolution.ok, codes(resolution)


CALENDAR = "org.skeleton.calendar"
BILLING_TARGET = {"core": "0.5.0", "python": "3.14.0", "django": "6.1.3"}


def billing(spec=">=0.5.0,<0.6.0"):
    manifest = app("billing")
    manifest["compatibility"]["skeleton"] = ">=0.5.0,<0.7.0"
    manifest["dependencies"] = {CALENDAR: spec}
    return manifest


def test_provided_first_party_satisfies_dependency():
    """Regression (#254): an installed first-party app satisfies a managed app's dependency."""
    resolution = resolve_dependencies([billing()], **BILLING_TARGET, provided=(CALENDAR,))
    assert resolution.ok
    assert resolution.order == ("org.test.billing",)
    assert validate_dependency_graph([billing()], **BILLING_TARGET, provided=(CALENDAR,)) == ["org.test.billing"]


def test_first_party_not_provided_is_missing_dependency():
    resolution = resolve_dependencies([billing()], **BILLING_TARGET)
    assert codes(resolution) == ["missing_dependency"]
    assert resolution.problems[0].dependency == CALENDAR


def test_provided_first_party_outside_range_is_incompatible():
    resolution = resolve_dependencies([billing()], **{**BILLING_TARGET, "core": "0.6.0"}, provided=(CALENDAR,))
    assert codes(resolution) == ["incompatible_dependency_version"]
    problem = resolution.problems[0]
    assert (problem.dependency, problem.required, problem.found) == (CALENDAR, ">=0.5.0,<0.6.0", "0.6.0")


def test_provided_first_party_is_not_in_order():
    base = app("base")
    consumer = billing()
    consumer["dependencies"]["org.test.base"] = ">=0.1"
    resolution = resolve_dependencies([consumer, base], **BILLING_TARGET, provided=(CALENDAR,))
    assert resolution.ok
    assert resolution.order == ("org.test.base", "org.test.billing")


def test_third_party_cannot_reuse_provided_identity():
    impostor = app("impostor")
    impostor["app_id"] = CALENDAR
    impostor["compatibility"]["skeleton"] = ">=0.5.0,<0.6.0"
    resolution = resolve_dependencies([impostor], **BILLING_TARGET, provided=(CALENDAR,))
    assert codes(resolution) == ["identity_collision"]
    assert resolution.problems[0].component == CALENDAR
    assert resolution.order == ()


def test_conflict_with_provided_first_party_is_reported():
    consumer = app("consumer")
    consumer["compatibility"]["skeleton"] = ">=0.5.0,<0.6.0"
    consumer["conflicts"] = {CALENDAR: "<1.0"}
    resolution = resolve_dependencies([consumer], **BILLING_TARGET, provided=(CALENDAR,))
    assert codes(resolution) == ["conflicting_release"]
    assert resolution.problems[0].found == "0.5.0"
    assert resolve_dependencies([consumer], **BILLING_TARGET).ok  # Not installed: no conflict.


# solve_component_set (#1089): choosing one version per app for a target core.

SET_CORE = "0.5.0"
CURRENT = {"skeleton": ">=0.5.0,<0.6.0", "python": ">=3.12", "django": ">=6.0"}
OUTDATED = {"skeleton": ">=0.4.0,<0.5.0", "python": ">=3.12", "django": ">=6.0"}


def installed_app(version="1.0.0", compatibility=CURRENT, *, local=False, dependencies=None, conflicts=None):
    return {
        "version": version,
        "dependencies": dependencies or {},
        "conflicts": conflicts or {},
        "compatibility": compatibility,
        "local": local,
    }


def release(component, version, compatibility=CURRENT, *, from_versions=">=0", source="main", **fields):
    entry = {
        "component_id": component,
        "kind": "app",
        "version": version,
        "compatibility": compatibility,
        "dependencies": {},
        "conflicts": {},
        "migrations": {"leaves": [], "from_versions": from_versions},
        "digest": f"{component}-{version}",
        "source_id": source,
    }
    entry.update(fields)
    return entry


def solve(installed, candidates, **options):
    return solve_component_set(
        core=SET_CORE, python="3.14.0", django="6.1.3", installed=installed, candidates=candidates, **options
    )


def picked(resolution):
    return {choice.component_id: (choice.action, choice.version) for choice in resolution.choices}


def test_set_keeps_everything_compatible_in_minimal_and_takes_newest_reachable_in_newest():
    installed = {"acme_a": installed_app("1.0.0"), "acme_b": installed_app("2.0.0")}
    candidates = [
        release("acme_a", "1.1.0", from_versions=">=1.0"),
        release("acme_a", "1.2.0", from_versions=">=1.1"),  # Does not migrate from 1.0.
        release("acme_a", "1.3.0", OUTDATED),
    ]
    minimal = solve(installed, candidates)
    assert minimal.ok and minimal.changes == ()
    assert picked(minimal) == {"acme_a": ("keep", "1.0.0"), "acme_b": ("keep", "2.0.0")}
    newest = solve(installed, candidates, prefer="newest")
    assert picked(newest) == {"acme_a": ("update", "1.1.0"), "acme_b": ("keep", "2.0.0")}
    assert [choice.as_dict() for choice in newest.changes] == [
        {
            "component_id": "acme_a",
            "version": "1.1.0",
            "action": "update",
            "installed": "1.0.0",
            "source_id": "main",
            "digest": "acme_a-1.1.0",
            "kind": "app",
        }
    ]
    assert newest.choices[1] == SetChoice("acme_b", "2.0.0", "keep", "2.0.0", None)
    with pytest.raises(ValueError):
        solve(installed, candidates, prefer="latest")


def test_set_updates_an_incompatible_app_or_reports_no_compatible_release(subtests):
    installed = {"acme_a": installed_app("1.0.0", OUTDATED), "acme_b": installed_app()}
    with subtests.test("candidate"):
        resolution = solve(installed, [release("acme_a", "2.0.0")])
        assert picked(resolution) == {"acme_a": ("update", "2.0.0"), "acme_b": ("keep", "1.0.0")}
    with subtests.test("no candidate"):
        resolution = solve(installed, [release("acme_a", "2.0.0", OUTDATED)])
        assert resolution.choices == ()
        assert [problem.as_dict() for problem in resolution.problems] == [
            {
                "code": "no_compatible_release",
                "component": "acme_a",
                "dependency": "skeleton",
                "required": SET_CORE,
                "found": "1.0.0",
            }
        ]
        assert resolution.problems[0].message == MESSAGES["no_compatible_release"].format(component="acme_a")


def test_set_moves_a_dependent_along_with_its_dependency_or_names_the_pair(subtests):
    installed = {
        "acme_a": installed_app("1.0.0", OUTDATED),
        "acme_b": installed_app("1.0.0", dependencies={"acme_a": ">=1,<2"}),
    }
    candidates = [release("acme_a", "2.0.0"), release("acme_a", "1.5.0", OUTDATED)]
    with subtests.test("a dependent release accepts the new dependency"):
        accepting = release("acme_b", "1.1.0", dependencies={"acme_a": ">=2"})
        resolution = solve(installed, [*candidates, accepting])
        assert picked(resolution) == {"acme_a": ("update", "2.0.0"), "acme_b": ("update", "1.1.0")}
    with subtests.test("no dependent release accepts it"):
        resolution = solve(installed, [*candidates, release("acme_b", "1.1.0", dependencies={"acme_a": "<2"})])
        assert [problem.as_dict() for problem in resolution.problems] == [
            {
                "code": "incompatible_dependency_version",
                "component": "acme_b",
                "dependency": "acme_a",
                "required": ">=1,<2",
                "found": "2.0.0",
                "path": ["acme_b", "acme_a"],
            }
        ]


def test_set_installs_new_dependencies_and_checks_provided_ones_against_the_core(subtests):
    installed = {"acme_b": installed_app("1.0.0", OUTDATED)}
    libraries = [release("acme_c", "1.0.0"), release("acme_c", "1.1.0", OUTDATED)]
    with subtests.test("new dependency"):
        candidates = [release("acme_b", "2.0.0", dependencies={"acme_c": ">=1.0"}), *libraries]
        resolution = solve(installed, candidates)
        assert picked(resolution) == {"acme_b": ("update", "2.0.0"), "acme_c": ("install", "1.0.0")}
        assert resolution.choices[1].installed is None and resolution.choices[1].source_id == "main"
    with subtests.test("new dependency without a compatible release"):
        candidates = [release("acme_b", "2.0.0", dependencies={"acme_c": ">=1.0"})]
        problem = solve(installed, candidates).problems[0]
        assert (problem.code, problem.component, problem.found, problem.path) == (
            "no_compatible_release",
            "acme_c",
            None,
            ("acme_b", "acme_c"),
        )
    for spec, ok in ((">=0.5.0,<0.6.0", True), (">=0.6.0", False)):
        with subtests.test("provided", spec=spec):
            candidates = [release("acme_b", "2.0.0", dependencies={CALENDAR: spec})]
            resolution = solve(installed, candidates, provided=(CALENDAR,))
            assert resolution.ok is ok
            if ok:
                assert picked(resolution) == {"acme_b": ("update", "2.0.0")}
            else:
                problem = resolution.problems[0]
                assert (problem.code, problem.dependency, problem.found) == (
                    "incompatible_dependency_version",
                    CALENDAR,
                    SET_CORE,
                )


def test_set_conflicts_exclude_the_combination_in_both_directions(subtests):
    upgrade = release("acme_b", "2.0.0")
    scenarios = {
        "declared by the candidate": (
            {"acme_b": installed_app()},
            release("acme_a", "2.0.0", conflicts={"acme_b": "<2"}),
        ),
        "declared by the installed app": (
            {"acme_b": installed_app(conflicts={"acme_a": ">=2"})},
            release("acme_a", "2.0.0"),
        ),
    }
    for name, (others, candidate) in scenarios.items():
        installed = {"acme_a": installed_app("1.0.0", OUTDATED), **others}
        with subtests.test(name):
            assert picked(solve(installed, [candidate, upgrade])) == {
                "acme_a": ("update", "2.0.0"),
                "acme_b": ("update", "2.0.0"),
            }
            problem = solve(installed, [candidate]).problems[0]
            assert problem.code == "conflicting_release"
            assert {problem.component, problem.dependency} == {"acme_a", "acme_b"}


def test_set_skips_releases_that_do_not_migrate_from_the_installed_version(subtests):
    installed = {"acme_a": installed_app("1.0.0", OUTDATED)}
    for from_versions, expected in (
        (">=1.5", None),
        (">=1.0,<2", ("update", "2.0.0")),
        ("not a range", None),
    ):
        with subtests.test(from_versions=from_versions):
            resolution = solve(installed, [release("acme_a", "2.0.0", from_versions=from_versions)])
            if expected is None:
                assert [problem.code for problem in resolution.problems] == ["no_compatible_release"]
            else:
                assert picked(resolution) == {"acme_a": expected}


def test_set_only_keeps_project_local_apps():
    candidates = [release("acme_local", "2.0.0")]
    kept = solve({"acme_local": installed_app(local=True)}, candidates, prefer="newest")
    assert picked(kept) == {"acme_local": ("keep", "1.0.0")}
    blocked = solve({"acme_local": installed_app(local=True, compatibility=OUTDATED)}, candidates)
    assert [(problem.code, problem.component, problem.found) for problem in blocked.problems] == [
        ("project_local_incompatible", "acme_local", "1.0.0")
    ]


def test_set_required_pins_the_exact_version_and_never_downgrades(subtests):
    installed = {"acme_a": installed_app("1.0.0")}
    candidates = [
        release("acme_a", "1.1.0"),
        release("acme_a", "1.2.0"),
        release("acme_c", "1.0.0"),
        release("acme_c", "2.0.0"),
    ]
    cases = [
        ({"acme_a": "1.1.0"}, {"acme_a": ("update", "1.1.0")}),
        ({"acme_a": "0.9.0"}, {"acme_a": ("keep", "1.0.0")}),
        ({"acme_c": "1.0.0"}, {"acme_a": ("keep", "1.0.0"), "acme_c": ("install", "1.0.0")}),
        ({"acme_c": None}, {"acme_a": ("keep", "1.0.0"), "acme_c": ("install", "2.0.0")}),
    ]
    for required, expected in cases:
        with subtests.test(required=required):
            assert picked(solve(installed, candidates, required=required)) == expected
    with subtests.test("pinned version is not published"):
        problem = solve(installed, candidates, required={"acme_c": "3.0.0"}).problems[0]
        assert (problem.code, problem.component, problem.found) == ("no_compatible_release", "acme_c", None)


def test_set_never_chooses_v1_entries_or_other_kinds():
    installed = {"acme_a": installed_app("1.0.0", OUTDATED)}
    v1 = release("acme_a", "2.0.0")
    del v1["dependencies"]
    core = release("acme_a", "3.0.0", kind="core")
    assert [problem.code for problem in solve(installed, [v1, core]).problems] == ["no_compatible_release"]


def test_set_is_deterministic_and_the_first_source_of_a_version_wins():
    installed = {
        "acme_a": installed_app("1.0.0", OUTDATED),
        "acme_b": installed_app("1.0.0", dependencies={"acme_a": ">=1,<3"}),
    }
    candidates = [
        release("acme_a", version, dependencies={"acme_c": ">=1"}) for version in ("2.0.0", "2.1.0", "3.0.0")
    ] + [release("acme_b", "1.1.0", dependencies={"acme_a": ">=2"}), release("acme_c", "1.0.0")]
    candidates += [release("acme_c", "1.1.0", source=source) for source in ("first", "second")]
    expected = solve(installed, candidates, prefer="newest")
    assert picked(expected) == {
        "acme_a": ("update", "3.0.0"),
        "acme_b": ("update", "1.1.0"),
        "acme_c": ("install", "1.1.0"),
    }
    assert expected.choices[2].source_id == "first"
    shuffler = random.Random(1089)
    for _ in range(20):
        shuffled = list(candidates)
        shuffler.shuffle(shuffled)
        # Only the source of the duplicated acme_c 1.1.0 follows the input order.
        first = [entry for entry in shuffled if entry["source_id"] != "main"][0]["source_id"]
        resolution = solve(installed, shuffled, prefer="newest")
        assert picked(resolution) == picked(expected)
        assert resolution.choices[2].source_id == first


def test_set_budget_exhausted_is_resolution_too_complex():
    # Ten apps with five usable versions each and a last app that rejects every one of them:
    # the search would visit 5**10 combinations before giving up.
    installed = {f"acme_{index}": installed_app("1.0.0", OUTDATED) for index in range(10)}
    installed["acme_z"] = installed_app("1.0.0", OUTDATED)
    candidates = [release(f"acme_{index}", f"2.{minor}.0") for index in range(10) for minor in range(5)]
    candidates.append(release("acme_z", "2.0.0", dependencies={"acme_0": ">=3"}))
    resolution = solve(installed, candidates, budget=1_000)
    assert resolution.choices == ()
    assert [problem.as_dict() for problem in resolution.problems] == [
        {"code": "resolution_too_complex", "component": "*"}
    ]
    assert solve({"acme_0": installed["acme_0"]}, candidates, budget=1).ok


# Suites as one unit (#1140): a dependency on a suite, and a suite in the set.


def test_a_dependency_on_a_suite_is_satisfied_by_the_suite_of_the_target(subtests):
    member, user = app("member", "1.2.0"), app("user", **{})
    user["dependencies"] = {"org.test.suite": ">=1.0"}
    suite = {"version": "1.2.0", "dependencies": {"org.test.base": ">=0.1"}, "conflicts": {}}
    with subtests.test("satisfied"):
        assert resolve_dependencies([member, user, app("base")], suites={"org.test.suite": suite}, **TARGET).ok
    with subtests.test("missing suite"):
        assert codes(resolve_dependencies([member, user], **TARGET)) == ["missing_dependency"]
    with subtests.test("suite out of range"):
        old = {**suite, "version": "0.9.0"}
        resolution = resolve_dependencies([member, user, app("base")], suites={"org.test.suite": old}, **TARGET)
        assert codes(resolution) == ["incompatible_dependency_version"]
    with subtests.test("the suite's own dependency is missing"):
        resolution = resolve_dependencies([member, user], suites={"org.test.suite": suite}, **TARGET)
        assert [(problem.code, problem.component) for problem in resolution.problems] == [
            ("missing_dependency", "org.test.suite")
        ]


def suite_release(version, members, compatibility=CURRENT, **fields):
    return release(
        "acme",
        version,
        compatibility,
        kind="suite",
        dependencies={member: f"=={version}" for member in members},
        **fields,
    )


def test_a_suite_pins_its_members_and_moves_them_together():
    installed = {
        "acme_a": installed_app("1.0.0"),
        "acme_b": installed_app("1.0.0"),
        "acme": {**installed_app("1.0.0", dependencies={"acme_a": "==1.0.0", "acme_b": "==1.0.0"}), "kind": "suite"},
    }
    candidates = [
        release("acme_a", "1.1.0"),
        release("acme_b", "1.1.0"),
        release("acme_a", "1.2.0"),  # Published without its suite: never taken alone.
        suite_release("1.1.0", ["acme_a", "acme_b"]),
    ]
    newest = solve(installed, candidates, prefer="newest")
    assert picked(newest) == {"acme": ("update", "1.1.0"), "acme_a": ("update", "1.1.0"), "acme_b": ("update", "1.1.0")}
    assert {choice.component_id: choice.kind for choice in newest.choices} == {
        "acme": "suite",
        "acme_a": "app",
        "acme_b": "app",
    }
    assert solve(installed, candidates).changes == ()
    required = solve({}, candidates, required={"acme": "1.1.0"})
    assert picked(required) == {
        "acme": ("install", "1.1.0"),
        "acme_a": ("install", "1.1.0"),
        "acme_b": ("install", "1.1.0"),
    }
