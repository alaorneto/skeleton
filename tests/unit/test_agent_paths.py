"""Update paths of the agent (#493): one minor line at a time, patches may be skipped."""

import pytest

from deployment_agent.paths import MAX_STEPS, component_path


def entry(version, *, source="s", from_versions=None, compatible=True):
    major, minor, _ = version.split(".")[:3]
    previous = f"{major}.{int(minor) - 1}.0" if int(minor) else f"{int(major) - 1}.0.0" if int(major) else "0.0.0"
    return {
        "version": version,
        "source_id": source,
        "from_versions": from_versions or f">={previous},<={version}",
        "compatible": compatible,
    }


def path(installed, entries, *, enforce_lines=True):
    return component_path("django-skeleton", "core", installed, entries, enforce_lines=enforce_lines)


def test_core_path_takes_the_newest_patch_of_each_line():
    result = path("0.5.2", [entry("0.5.3"), entry("0.6.0"), entry("0.6.4"), entry("0.7.1")])
    assert result["steps"] == [{"version": "0.6.4", "source_id": "s"}, {"version": "0.7.1", "source_id": "s"}]
    assert (result["latest"], result["blocked"]) == ("0.7.1", None)
    assert (result["component_id"], result["kind"], result["installed"]) == ("django-skeleton", "core", "0.5.2")


def test_missing_line_blocks_after_the_reachable_steps():
    result = path("0.5.2", [entry("0.5.3"), entry("0.7.1")])
    assert result["steps"] == [{"version": "0.5.3", "source_id": "s"}]
    assert (result["latest"], result["blocked"]) == ("0.7.1", "missing_intermediate_release")


def test_only_incompatible_newer_entries_block_as_runtime():
    result = path("0.5.2", [entry("0.5.3", compatible=False), entry("0.6.0", compatible=False)])
    assert result["steps"] == []
    assert (result["latest"], result["blocked"]) == ("0.6.0", "incompatible_runtime")


def test_up_to_date_component_has_no_path():
    result = path("0.7.1", [entry("0.5.3"), entry("0.7.1")])
    assert (result["latest"], result["steps"], result["blocked"]) == (None, [], None)
    assert path("0.7.1", [])["latest"] is None


def test_wide_from_versions_still_stops_at_each_line_when_enforced():
    wide = [entry(version, from_versions=">=0.1.0") for version in ("0.6.2", "0.7.0", "0.8.3")]
    assert [step["version"] for step in path("0.5.2", wide)["steps"]] == ["0.6.2", "0.7.0", "0.8.3"]
    assert [step["version"] for step in path("0.5.2", wide, enforce_lines=False)["steps"]] == ["0.8.3"]


def test_app_paths_may_skip_lines():
    result = component_path(
        "org.example.notes", "app", "1.2.0", [entry("1.5.0", from_versions=">=1.0.0")], enforce_lines=False
    )
    assert result["steps"] == [{"version": "1.5.0", "source_id": "s"}] and result["blocked"] is None


def test_first_entry_of_a_repeated_version_is_the_one_offered():
    # evaluate() drops repeated versions keeping the first source; component_path keeps their order.
    result = path("0.5.2", [entry("0.6.0", source="first"), entry("0.6.0", source="second")])
    assert result["steps"] == [{"version": "0.6.0", "source_id": "first"}]


def test_prereleases_are_ordinary_steps():
    result = path("0.5.2", [entry("0.6.0rc1", from_versions=">=0.5.0")])
    assert result["steps"] == [{"version": "0.6.0rc1", "source_id": "s"}]


def test_steps_are_bounded():
    entries = [entry(f"0.{minor}.0", from_versions=">=0.0.0") for minor in range(1, MAX_STEPS + 5)]
    result = path("0.0.1", entries)
    assert len(result["steps"]) == MAX_STEPS
    assert result["blocked"] == "missing_intermediate_release"


@pytest.mark.parametrize("bad", [{"from_versions": "not a range"}, {"version": "x"}, {"from_versions": None}])
def test_malformed_entries_are_never_steps(bad):
    result = path("0.5.2", [{**entry("0.6.0"), **bad}])
    assert result["steps"] == []


# --------------------------------------------------------------------------- chosen target (#653)

PUBLISHED = [entry("0.3.1"), entry("0.4.0"), entry("0.4.2"), entry("0.5.0")]


def test_reachable_targets_are_the_newest_of_each_line():
    from deployment_agent.paths import reachable_targets

    targets = reachable_targets("0.3.0", PUBLISHED, enforce_lines=True)
    assert [target["version"] for target in targets] == ["0.3.1", "0.4.2", "0.5.0"]
    chosen = targets[-1]["steps"]
    assert [step["version"] for step in chosen] == ["0.4.2", "0.5.0"]
    full = component_path("django-skeleton", "core", "0.3.0", PUBLISHED, enforce_lines=True, with_targets=True)
    assert full["targets"] == targets and "targets" not in path("0.3.0", PUBLISHED)


def test_steps_to_a_target(subtests):
    from deployment_agent.paths import steps_to

    for case, installed, entries, target, expected in (
        ("patch skipped", "0.3.0", PUBLISHED, "0.4.2", ["0.4.2"]),
        ("older patch of a line", "0.3.0", PUBLISHED, "0.4.0", ["0.4.0"]),
        ("same line", "0.3.0", PUBLISHED, "0.3.1", ["0.3.1"]),
        ("missing intermediate line", "0.3.0", [entry("0.3.1"), entry("0.5.0")], "0.5.0", None),
        ("not published", "0.3.0", PUBLISHED, "0.4.1", None),
        ("installed already", "0.5.0", PUBLISHED, "0.5.0", None),
        ("downgrade", "0.5.0", PUBLISHED, "0.4.2", None),
        ("incompatible target", "0.3.0", [entry("0.3.1", compatible=False)], "0.3.1", None),
        ("not a version", "0.3.0", PUBLISHED, "latest", None),
    ):
        with subtests.test(case=case):
            steps = steps_to(installed, entries, target, enforce_lines=True)
            assert (None if steps is None else [step["version"] for step in steps]) == expected


def test_jumps_allowed_reach_a_target_in_one_step():
    from deployment_agent.paths import steps_to

    entries = [entry("0.3.1"), entry("0.5.0", from_versions=">=0.3.0,<=0.5.0")]
    assert steps_to("0.3.0", entries, "0.5.0", enforce_lines=True) is None
    assert [step["version"] for step in steps_to("0.3.0", entries, "0.5.0", enforce_lines=False)] == ["0.5.0"]


# --------------------------------------------------------------------------- the apps of each core step (#1090)


def app(app_id, version, skeleton, *, dependencies=None, from_versions=">=0.0.0", source="apps"):
    return {
        "component_id": app_id,
        "kind": "app",
        "version": version,
        "source_id": source,
        "digest": "d" * 64,
        "compatibility": {"skeleton": skeleton, "python": ">=3", "django": ">=5"},
        "migrations": {"leaves": [], "from_versions": from_versions},
        "dependencies": dependencies or {},
        "conflicts": {},
    }


def installed_app(version, skeleton, dependencies=None):
    return {
        "version": version,
        "dependencies": dependencies or {},
        "conflicts": {},
        "compatibility": {"skeleton": skeleton, "python": ">=3", "django": ">=5"},
        "local": False,
    }


def solver(candidates):
    """The solve callable of evaluate(), over the given catalogue app entries."""
    from skeleton.system.dependencies import solve_component_set

    index = {(entry["component_id"], entry["version"]): entry for entry in candidates}

    def solve(core, state, prefer):
        resolution = solve_component_set(
            core=core, python="3.13.0", django=None, installed=state, candidates=candidates, prefer=prefer
        )
        after = dict(state)
        for choice in resolution.changes:
            entry = index[(choice.component_id, choice.version)]
            after[choice.component_id] = {**installed_app(entry["version"], ""), **entry, "local": False}
        return resolution, after

    return solve


def apps_path(installed, cores, state, candidates):
    from deployment_agent.paths import core_path_with_apps

    return core_path_with_apps(
        "django-skeleton", installed, cores, enforce_lines=True, apps_state=state, solve=solver(candidates)
    )


CORES = [entry("0.7.0", from_versions=">=0.6.0"), entry("0.8.0", from_versions=">=0.7.0")]


def test_a_core_step_waits_for_a_compatible_release_of_every_installed_app():
    state = {"acme_c": installed_app("1.0.0", ">=0.6,<0.7")}
    blocked = apps_path("0.6.0", CORES[:1], state, [])
    assert (blocked["steps"], blocked["blocked"], blocked["targets"]) == ([], "apps_incompatible", [])
    assert blocked["blocking"]["version"] == "0.7.0"
    assert [(p["code"], p["component"]) for p in blocked["blocking"]["problems"]] == [
        ("no_compatible_release", "acme_c")
    ]
    ready = apps_path("0.6.0", CORES[:1], state, [app("acme_c", "1.1.0", ">=0.7,<0.8")])
    assert ready["blocked"] is None and "blocking" not in ready
    [step] = ready["steps"]
    assert step["version"] == "0.7.0"
    assert [(c["component_id"], c["installed"], c["version"], c["action"]) for c in step["apps"]] == [
        ("acme_c", "1.0.0", "1.1.0", "update")
    ]


def test_the_step_follows_the_chain_between_apps_and_installs_new_dependencies():
    state = {
        "acme_a": installed_app("1.0.0", ">=0.6,<0.7"),
        "acme_b": installed_app("1.0.0", ">=0.6,<0.7", {"acme_a": ">=1,<2"}),
    }
    candidates = [
        app("acme_a", "2.0.0", ">=0.7,<0.8"),
        app("acme_b", "1.1.0", ">=0.7,<0.8", dependencies={"acme_a": ">=1,<2"}),
        app("acme_b", "2.0.0", ">=0.7,<0.8", dependencies={"acme_a": ">=2", "acme_d": ">=1"}),
        app("acme_d", "1.0.0", ">=0.6,<1"),
    ]
    [step] = apps_path("0.6.0", CORES[:1], state, candidates)["steps"]
    assert [(c["component_id"], c["version"], c["action"]) for c in step["apps"]] == [
        ("acme_a", "2.0.0", "update"),
        ("acme_b", "2.0.0", "update"),
        ("acme_d", "1.0.0", "install"),
    ]


def test_each_step_starts_from_the_apps_of_the_previous_one_and_targets_need_every_step():
    state = {"acme_c": installed_app("1.0.0", ">=0.6,<0.7")}
    line_7 = app("acme_c", "1.1.0", ">=0.7,<0.8")
    line_8 = app("acme_c", "1.2.0", ">=0.8,<0.9", from_versions=">=1.1.0")
    full = apps_path("0.6.0", CORES, state, [line_7, line_8])
    assert [s["version"] for s in full["steps"]] == ["0.7.0", "0.8.0"]
    assert [c["installed"] for c in full["steps"][1]["apps"]] == ["1.1.0"]
    assert [t["version"] for t in full["targets"]] == ["0.7.0", "0.8.0"]
    partial = apps_path("0.6.0", CORES, state, [line_7])
    assert [s["version"] for s in partial["steps"]] == ["0.7.0"]
    assert (partial["blocked"], partial["blocking"]["version"]) == ("apps_incompatible", "0.8.0")
    assert [t["version"] for t in partial["targets"]] == ["0.7.0"]


def test_apps_all_adds_the_optional_updates_of_the_step():
    state = {"acme_e": installed_app("1.0.0", ">=0.6,<1")}
    [step] = apps_path("0.6.0", CORES[:1], state, [app("acme_e", "1.5.0", ">=0.6,<1")])["steps"]
    assert step["apps"] == []
    assert [(c["component_id"], c["version"]) for c in step["apps_all"]] == [("acme_e", "1.5.0")]


def test_without_apps_the_path_jumps_directly_to_the_newest_lineage_version():
    with_apps = apps_path("0.3.0", PUBLISHED, {}, [])
    assert [(s["version"], s.get("skipped_versions")) for s in with_apps["steps"]] == [("0.5.0", ["0.4.2"])]
    assert [t["version"] for t in with_apps["targets"]] == ["0.3.1", "0.4.2", "0.5.0"]
    assert [(t["version"], [s["version"] for s in t["steps"]]) for t in with_apps["targets"]] == [
        ("0.3.1", ["0.3.1"]),
        ("0.4.2", ["0.4.2"]),
        ("0.5.0", ["0.5.0"]),
    ]
    assert all(s["apps"] == [] and s["apps_all"] == [] for s in with_apps["steps"])
    assert apps_path("0.3.0", [entry("0.3.1"), entry("0.5.0")], {}, [])["blocked"] == "missing_intermediate_release"


def test_direct_jump_bridges_intermediate_lines_without_compatible_apps():
    """#1125: 0.16 -> 0.19 directly when 0.17 and 0.18 lack compatible apps."""
    cores = [
        entry("0.17.0", from_versions=">=0.16.0,<=0.17.0"),
        entry("0.18.0", from_versions=">=0.17.0,<=0.18.0"),
        entry("0.19.0", from_versions=">=0.18.0,<=0.19.0"),
    ]
    state = {"medvita.core": installed_app("0.5.1", ">=0.16,<0.17")}
    candidates = [app("medvita.core", "0.8.0", ">=0.19,<0.20", from_versions=">=0.5.0")]
    result = apps_path("0.16.0", cores, state, candidates)
    assert result["blocked"] is None and "blocking" not in result
    assert [(s["version"], s.get("skipped_versions")) for s in result["steps"]] == [("0.19.0", ["0.17.0", "0.18.0"])]
    assert [(c["component_id"], c["installed"], c["version"]) for c in result["steps"][0]["apps"]] == [
        ("medvita.core", "0.5.1", "0.8.0")
    ]
    assert [t["version"] for t in result["targets"]] == ["0.19.0"]


def test_direct_jump_skips_intermediate_lines_even_when_they_have_compatible_apps():
    """#1125: every compatible line is a direct 1-step target; default goes straight to the newest."""
    cores = [
        entry("0.17.0", from_versions=">=0.16.0,<=0.17.0"),
        entry("0.18.0", from_versions=">=0.17.0,<=0.18.0"),
        entry("0.19.0", from_versions=">=0.18.0,<=0.19.0"),
    ]
    state = {"medvita.core": installed_app("0.5.1", ">=0.16,<0.17")}
    candidates = [
        app("medvita.core", "0.6.0", ">=0.17,<0.18", from_versions=">=0.5.0"),
        app("medvita.core", "0.7.0", ">=0.18,<0.19", from_versions=">=0.5.0"),
        app("medvita.core", "0.8.0", ">=0.19,<0.20", from_versions=">=0.5.0"),
    ]
    result = apps_path("0.16.0", cores, state, candidates)
    assert result["blocked"] is None
    assert [(s["version"], s.get("skipped_versions")) for s in result["steps"]] == [("0.19.0", ["0.17.0", "0.18.0"])]
    assert [
        (t["version"], [(s["version"], s.get("skipped_versions")) for s in t["steps"]]) for t in result["targets"]
    ] == [
        ("0.17.0", [("0.17.0", None)]),
        ("0.18.0", [("0.18.0", ["0.17.0"])]),
        ("0.19.0", [("0.19.0", ["0.17.0", "0.18.0"])]),
    ]


def test_direct_jump_never_crosses_a_missing_core_release_and_blocks_newest_incompatible():
    """#1125: missing intermediate core line stays blocked; newer incompatible line reports blocking."""
    gap = [entry("0.18.0", from_versions=">=0.17.0,<=0.18.0"), entry("0.19.0", from_versions=">=0.18.0,<=0.19.0")]
    state = {"medvita.core": installed_app("0.5.1", ">=0.16,<0.17")}
    candidates = [app("medvita.core", "0.8.0", ">=0.19,<0.20", from_versions=">=0.5.0")]
    blocked_gap = apps_path("0.16.0", gap, state, candidates)
    assert (blocked_gap["steps"], blocked_gap["blocked"], blocked_gap["targets"]) == (
        [],
        "missing_intermediate_release",
        [],
    )
    cores = [
        entry("0.17.0", from_versions=">=0.16.0,<=0.17.0"),
        entry("0.18.0", from_versions=">=0.17.0,<=0.18.0"),
        entry("0.19.0", from_versions=">=0.18.0,<=0.19.0"),
        entry("0.20.0", from_versions=">=0.19.0,<=0.20.0"),
    ]
    partial = apps_path("0.16.0", cores, state, candidates)
    assert [(s["version"], s.get("skipped_versions")) for s in partial["steps"]] == [("0.19.0", ["0.17.0", "0.18.0"])]
    assert (partial["blocked"], partial["blocking"]["version"]) == ("apps_incompatible", "0.20.0")
    assert [t["version"] for t in partial["targets"]] == ["0.19.0"]


def test_core_lineage_skipped_validates_verified_lineage_and_rejects_gaps():
    from deployment_agent.paths import core_lineage_skipped

    cores = [
        entry("0.16.1", from_versions=">=0.16.0,<=0.16.1"),
        entry("0.17.0", from_versions=">=0.16.0,<=0.17.0"),
        entry("0.18.0", from_versions=">=0.17.0,<=0.18.0"),
        entry("0.19.0", from_versions=">=0.18.0,<=0.19.0"),
    ]
    assert core_lineage_skipped("0.16.0", "0.16.1", cores, enforce_lines=True) == []
    assert core_lineage_skipped("0.16.0", "0.17.0", cores, enforce_lines=True) == []
    assert core_lineage_skipped("0.16.0", "0.19.0", cores, enforce_lines=True) == ["0.17.0", "0.18.0"]
    assert core_lineage_skipped("0.16.0", "0.15.0", cores, enforce_lines=True) is None
    assert core_lineage_skipped("0.16.0", "0.19.0", [cores[0], cores[2], cores[3]], enforce_lines=True) is None
