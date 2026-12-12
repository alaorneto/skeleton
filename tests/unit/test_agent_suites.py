"""The suite installed as one unit (#1140): inventory, plan kinds, member refusals and upload.

Signed packages need ``os.O_NOFOLLOW``: these tests run on Linux or macOS.
"""

import shutil

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import planning  # noqa: E402
from deployment_agent.catalogue import AppSets, set_selection, suite_view  # noqa: E402
from deployment_agent.paths import core_path_with_apps  # noqa: E402
from deployment_agent.storage import AgentError, atomic_json  # noqa: E402
from deployment_agent.suites import apply_suites, directives, preview_suites  # noqa: E402
from skeleton.system.packages import build_package, build_suite_package  # noqa: E402
from skeleton.system.suite_scaffold import build_suite_scaffold, create_suite  # noqa: E402
from tests.unit.agent_helpers import RELEASE_COMMANDS, bare_service  # noqa: E402
from tests.unit.release_helpers import PUBLISHER  # noqa: E402
from tests.unit.test_suite_package import PACKAGES, SUITE_ID, A, B, C, index, keys  # noqa: E402, F401

pytestmark = pytest.mark.posix
CORE = "0.21.0"
RUNTIME = {"python": "3.14.0", "django": "6.1.3"}


def publish_version(tmp_path, private, version, *, required=(A, B), optional=(C,)):
    """The members and the .sksuite of one suite version, in ``tmp_path/dist-<version>``."""
    names = {app_id: package for app_id, package in PACKAGES.items()}
    scaffold = build_suite_scaffold(
        directory="acme",
        suite_id=SUITE_ID,
        publisher=PUBLISHER,
        apps=[(names[app_id], app_id) for app_id in required],
        optional_apps=[(names[app_id], app_id) for app_id in optional],
        version=version,
    )
    root, _files = create_suite(scaffold, tmp_path / f"src-{version}")
    out = tmp_path / f"dist-{version}"
    out.mkdir()
    members = {
        app_id: build_package(
            root / names[app_id],
            root / names[app_id] / "manifest.json",
            out / f"{names[app_id]}-{version}.skapp",
            private,
        )
        for app_id in (*required, *optional)
    }
    build_suite_package(root, members, out / f"acme-{version}.sksuite", private)
    return out


@pytest.fixture
def suite_agent(tmp_path, keys):  # noqa: F811
    """An agent on core 0.21.0 whose local source serves suite 1.4.0 (A, B and optional C)."""
    source = tmp_path / "source-dir"
    source.mkdir()
    service = bare_service(
        tmp_path,
        inventory={
            "generation": 3,
            "core": {"version": CORE, "digest": "c" * 64, "publisher": PUBLISHER},
            "apps": [],
            "runtime": RUNTIME,
        },
    )
    service.config["approved_publishers"] = {PUBLISHER: str(keys["pem"])}
    service.config["catalogue_sources"] = [{"id": "local", "path": str(source / "index.json")}]
    state = {"generation": 1}

    def publish(*versions, **layout):
        for version in versions:
            for path in publish_version(tmp_path, keys["private"], version, **layout).iterdir():
                shutil.copy(path, source / path.name)
        artifacts = sorted(source.glob("*.skapp")) + sorted(source.glob("*.sksuite"))
        built = source.parent / f"index-{state['generation']}.json"
        index(keys, built, *artifacts, generation=state["generation"])
        shutil.copy(built, source / "index.json")
        state["generation"] += 1
        service.check_updates()

    service.publish = publish
    service.source = source
    publish("1.4.0")
    return service


def install(service, version="1.4.0", *, optional=(C,)):
    """The inventory of the suite installed at ``version`` from the source's packages."""
    apps, members = [], {}
    for app_id in (A, B, *optional):
        result = service.fetch_release(app_id, version, "local")
        members[app_id] = result["digest"]
        apps.append(
            {"manifest": result["manifest"], "digest": result["digest"], "state": "installed", "suite_id": SUITE_ID}
        )
    suite = service.fetch_suite(SUITE_ID, version, "local")
    inventory = {
        "generation": 3,
        "core": {"version": CORE},
        "apps": apps,
        "runtime": RUNTIME,
        "suites": {
            SUITE_ID: {
                "version": version,
                "digest": suite["digest"],
                "publisher": PUBLISHER,
                "name": suite["manifest"]["suite"]["name"],
                "compatibility": suite["manifest"]["suite"]["compatibility"],
                "dependencies": {},
                "conflicts": {},
                "members": {"required": sorted([A, B]), "optional": sorted(optional)},
                "origin": "installed",
            }
        },
    }
    write_inventory(service, inventory)
    return inventory


def write_inventory(service, inventory):
    state = service.state()
    atomic_json(service.store.root / "active.json", {**state, "inventory": inventory})


def fetched_plan(service, body):
    """The record of a ``/plan-set`` request after its packages were fetched (no release built)."""
    plan_id = planning.request_set_preview(service, body)
    assert planning.fetch_set(service, plan_id)
    record = service.store.get("plans", plan_id)
    service.store.put("plans", plan_id, {**record, "state": "failed"})  # Frees the agent for the next request.
    return record["request"]


def packages_of(service, request):
    from deployment_agent.releases import verified

    return [(value, verified(service.store, service.config, value).manifest) for value in request["artifacts"]]


def test_suite_install_writes_the_suite_and_marks_each_member(suite_agent):
    request = fetched_plan(
        suite_agent,
        {"kind": "suite_install", "suite_id": SUITE_ID, "version": "1.4.0", "source_id": "local", "optional": [C]},
    )
    assert request["action"] == "install" and request["app_ids"] == []
    assert sorted(item["component_id"] for item in request["fetch"]) == sorted([A, B, C])
    [directive] = request["suite_plan"]
    assert (directive["suite_id"], directive["optional"], directive["keep"]) == (SUITE_ID, [C], [])
    inventory = suite_agent.state()["inventory"]
    suites = preview_suites(
        suite_agent.store, suite_agent.config, inventory, packages_of(suite_agent, request), [], request["suite_plan"]
    )
    record = suites[SUITE_ID]
    assert (
        record["version"] == "1.4.0" and record["digest"] == directive["artifact"] and record["publisher"] == PUBLISHER
    )
    assert record["members"] == {"required": [A, B], "optional": [C]} and record["origin"] == "installed"
    # What the core shows and configures (#1149), from the signed suite manifest.
    package = suite_agent.fetch_suite(SUITE_ID, "1.4.0", "local")["manifest"]["suite"]
    assert (record["name"], record["description"], record["documentation_root"]) == (
        package["name"],
        package["description"],
        package["documentation_root"],
    )
    assert record["configuration"] == package.get("configuration", [])
    assert ("icon" in record) == ("icon" in package) and "<" in record.get("icon", "<")
    without = fetched_plan(
        suite_agent, {"kind": "suite_install", "suite_id": SUITE_ID, "version": "1.4.0", "source_id": "local"}
    )
    assert sorted(item["component_id"] for item in without["fetch"]) == sorted([A, B])


def test_a_member_never_moves_alone(suite_agent, subtests):
    inventory = install(suite_agent)
    digests = {entry["manifest"]["app_id"]: entry["digest"] for entry in inventory["apps"]}
    for action in ("install", "update", "reinstall"):
        with subtests.test(action), pytest.raises(AgentError) as error:
            planning.check_preview(suite_agent, action, [digests[A]], [])
        assert (error.value.code, error.value.status) == ("suite_member", 409)
        assert error.value.details == {
            "suite_id": SUITE_ID,
            "name": inventory["suites"][SUITE_ID]["name"],
            "component": A,
        }
    with subtests.test("uninstall"), pytest.raises(AgentError) as error:
        planning.check_preview(suite_agent, "uninstall", [], [B])
    assert error.value.code == "suite_member"
    with subtests.test("upload preview"), pytest.raises(AgentError) as error:
        suite_agent.preview("update", artifacts=[digests[A]])
    assert error.value.code == "suite_member"
    with subtests.test("catalogue app_install"), pytest.raises(AgentError) as error:
        write_inventory(suite_agent, {**inventory, "apps": [], "suites": {}})
        set_selection(suite_agent, {"kind": "app_install", "component_id": A, "version": "1.4.0", "source_id": "local"})
    assert error.value.code == "suite_member" and error.value.details["suite_id"] == SUITE_ID
    with subtests.test("apply without directive"), pytest.raises(AgentError) as error:
        entries = {entry["manifest"]["app_id"]: dict(entry) for entry in inventory["apps"]}
        apply_suites(suite_agent.store, suite_agent.config, inventory, entries, [], [], {A})
    assert error.value.code == "suite_member"
    assert not [record for _, record, _ in suite_agent.store.plans()]  # No plan was created.


def test_suite_update_moves_every_member_and_handles_dropped_and_optional_members(suite_agent, subtests):
    inventory = install(suite_agent)
    suite_agent.publish("1.5.0", required=(A,), optional=(C,))  # B leaves the suite in 1.5.0.
    body = {"kind": "suite_update", "suite_id": SUITE_ID, "version": "1.5.0", "source_id": "local"}
    with subtests.test("dropped member removed"):
        request = fetched_plan(suite_agent, body)
        assert request["action"] == "update" and request["app_ids"] == [B]
        assert sorted((item["component_id"], item["version"]) for item in request["fetch"]) == sorted(
            [(A, "1.5.0"), (C, "1.5.0")]
        )
        suites = preview_suites(
            suite_agent.store,
            suite_agent.config,
            inventory,
            packages_of(suite_agent, request),
            [B],
            request["suite_plan"],
        )
        assert suites[SUITE_ID]["version"] == "1.5.0"
        assert suites[SUITE_ID]["members"] == {"required": [A], "optional": [C]}
    with subtests.test("dropped member kept alone"):
        request = fetched_plan(suite_agent, {**body, "keep": [B]})
        assert request["app_ids"] == [] and request["suite_plan"][0]["keep"] == [B]
        entries = {entry["manifest"]["app_id"]: dict(entry) for entry in inventory["apps"]}
        for value, manifest in packages_of(suite_agent, request):
            entries[manifest["app_id"]] = {"manifest": manifest, "digest": value, "state": "installed"}
        changed = {manifest["app_id"] for _, manifest in packages_of(suite_agent, request)}
        apply_suites(suite_agent.store, suite_agent.config, inventory, entries, request["suite_plan"], [], changed)
        assert "suite_id" not in entries[B] and entries[A]["suite_id"] == SUITE_ID
    with subtests.test("optional member left out"):
        request = fetched_plan(suite_agent, {**body, "optional": []})
        assert request["app_ids"] == [B, C]
    with subtests.test("dropped member neither removed nor kept"), pytest.raises(AgentError) as error:
        request = fetched_plan(suite_agent, body)
        preview_suites(
            suite_agent.store,
            suite_agent.config,
            inventory,
            packages_of(suite_agent, request),
            [],
            request["suite_plan"],
        )
    assert error.value.code == "suite_member_dropped"
    with subtests.test("keep must name a dropped member"), pytest.raises(AgentError) as error:
        set_selection(suite_agent, {**body, "keep": [A]})
    assert error.value.code == "invalid_catalogue_selection"


def test_update_all_moves_the_whole_suite(suite_agent):
    install(suite_agent)
    suite_agent.publish("1.5.0")
    selection = set_selection(suite_agent, {"kind": "apps_update_all"})
    assert sorted(
        (change["component_id"], change["kind"], change["version"]) for change in selection["changes"]
    ) == sorted([(SUITE_ID, "suite", "1.5.0"), (A, "app", "1.5.0"), (B, "app", "1.5.0"), (C, "app", "1.5.0")])
    assert [(item["suite_id"], item["version"], item["optional"]) for item in selection["suites"]] == [
        (SUITE_ID, "1.5.0", [C])
    ]
    assert SUITE_ID not in {item["component_id"] for item in selection["fetch"]}


def test_suite_uninstall_takes_every_member_out_unless_something_depends_on_one(suite_agent, subtests):
    inventory = install(suite_agent)
    with subtests.test("every member"):
        selection = set_selection(suite_agent, {"kind": "suite_uninstall", "suite_id": SUITE_ID})
        assert selection["action"] == "uninstall" and selection["removals"] == sorted([A, B, C])
        assert selection["suite_plan"] == [{"suite_id": SUITE_ID, "remove": True}] and selection["fetch"] == []
        entries = {entry["manifest"]["app_id"]: dict(entry) for entry in inventory["apps"]}
        for app_id in (A, B, C):
            entries[app_id]["state"] = "schema_retained"
        suites = apply_suites(
            suite_agent.store, suite_agent.config, inventory, entries, selection["suite_plan"], [A, B, C], []
        )
        assert suites == {} and not any("suite_id" in entry for entry in entries.values())
    for dependency in (A, SUITE_ID):
        with subtests.test(f"depends on {dependency}"), pytest.raises(AgentError) as error:
            user = {
                "manifest": {"app_id": "com.example.user", "version": "1.0.0", "dependencies": {dependency: ">=1"}},
                "digest": "e" * 64,
                "state": "installed",
            }
            write_inventory(suite_agent, {**inventory, "apps": [*inventory["apps"], user]})
            set_selection(suite_agent, {"kind": "suite_uninstall", "suite_id": SUITE_ID})
        assert error.value.code == "installed_dependents"
        assert error.value.details[0]["component"] == "com.example.user"
    with subtests.test("not installed"), pytest.raises(AgentError) as error:
        write_inventory(suite_agent, {**inventory, "suites": {}})
        set_selection(suite_agent, {"kind": "suite_uninstall", "suite_id": SUITE_ID})
    assert error.value.code == "suite_not_installed"


def test_an_uploaded_suite_with_its_members_prepares_the_suite_install(suite_agent, subtests):
    suite_bytes = (suite_agent.source / "acme-1.4.0.sksuite").read_bytes()
    suite = suite_agent.upload(suite_bytes)
    members = {
        app_id: suite_agent.upload((suite_agent.source / f"{package}-1.4.0.skapp").read_bytes())["digest"]
        for app_id, package in PACKAGES.items()
    }
    inventory = suite_agent.state()["inventory"]
    action, artifacts, removals, plan = planning.uploaded_suite(
        suite_agent, "install", [suite["digest"], members[A], members[B]], []
    )
    assert (action, sorted(artifacts), removals) == ("install", sorted([members[A], members[B]]), [])
    assert plan == [{"suite_id": SUITE_ID, "artifact": suite["digest"], "optional": [], "keep": []}]
    packages = packages_of(suite_agent, {"artifacts": artifacts})
    assert set(preview_suites(suite_agent.store, suite_agent.config, inventory, packages, [], plan)) == {SUITE_ID}
    with subtests.test("optional sent"):
        _, _, _, plan = planning.uploaded_suite(suite_agent, "install", [suite["digest"], *members.values()], [])
        assert plan[0]["optional"] == [C]
    with subtests.test("a required member missing"), pytest.raises(AgentError) as error:
        preview_suites(suite_agent.store, suite_agent.config, inventory, packages[:1], [], plan[:1])
    assert error.value.code == "suite_member_missing"
    with subtests.test("two suites"), pytest.raises(AgentError) as error:
        planning.uploaded_suite(suite_agent, "install", [suite["digest"], suite["digest"]], [])
    assert error.value.code == "invalid_action_targets"


def test_directives_are_closed(subtests):
    cases = {
        "not a list": {"suite_id": SUITE_ID},
        "unknown field": [{"suite_id": SUITE_ID, "artifact": "a" * 64, "extra": 1}],
        "bad artifact": [{"suite_id": SUITE_ID, "artifact": "nope"}],
        "repeated suite": [{"suite_id": SUITE_ID, "remove": True}, {"suite_id": SUITE_ID, "remove": True}],
        "bad optional": [{"suite_id": SUITE_ID, "artifact": "a" * 64, "optional": [1]}],
    }
    for name, value in cases.items():
        with subtests.test(name), pytest.raises(AgentError):
            directives(value)
    assert directives(None) == []


def view(version, members, skeleton=">=0.21.0,<0.22.0", optional=()):
    suite = {
        "suite_id": "acme",
        "kind": "suite",
        "version": version,
        "name": "Acme",
        "description": "",
        "notes": "",
        "compatibility": {"skeleton": skeleton, "python": ">=3.12"},
        "dependencies": {},
        "conflicts": {},
        "digest": "a" * 64,
        "members": {
            **{app_id: {"version": version, "digest": "b" * 64, "optional": False} for app_id in members},
            **{app_id: {"version": version, "digest": "b" * 64, "optional": True} for app_id in optional},
        },
    }
    return {**suite_view(suite), "source_id": "local"}


def app_entry(app_id, version, skeleton=">=0.21.0,<1.0.0", dependencies=None):
    return {
        "component_id": app_id,
        "kind": "app",
        "version": version,
        "compatibility": {"skeleton": skeleton, "python": ">=3.12", "django": ">=6.0"},
        "dependencies": dependencies or {},
        "conflicts": {},
        "migrations": {"leaves": [], "from_versions": ">=0"},
        "digest": f"{app_id}-{version}",
        "source_id": "local",
    }


def installed_suite_inventory():
    def entry(app_id):
        manifest = {
            "app_id": app_id,
            "version": "1.0.0",
            "compatibility": {"skeleton": ">=0.21.0,<1.0.0", "python": ">=3.12", "django": ">=6.0"},
            "dependencies": {},
            "conflicts": {},
        }
        return {"manifest": manifest, "state": "installed", "suite_id": "acme"}

    record = {
        "version": "1.0.0",
        "compatibility": {"skeleton": ">=0.21.0,<0.22.0", "python": ">=3.12"},
        "members": {"required": ["acme_a", "acme_b"], "optional": []},
    }
    return {"core": {"version": "0.21.0"}, "apps": [entry("acme_a"), entry("acme_b")], "suites": {"acme": record}}


def test_the_core_step_waits_for_a_compatible_suite_version():
    entries = [
        app_entry("acme_a", "1.0.0"),
        app_entry("acme_b", "1.0.0"),
        app_entry("acme_a", "1.1.0"),
        app_entry("acme_b", "1.1.0"),
    ]
    core = [{"version": "0.22.0", "source_id": "local", "from_versions": ">=0.21.0", "compatible": True}]

    def path(suites):
        sets = AppSets(installed_suite_inventory(), entries, python="3.14.0", provided=(), suites=suites)
        return core_path_with_apps(
            "django-skeleton",
            "0.21.0",
            core,
            enforce_lines=False,
            apps_state=sets.installed,
            solve=lambda version, state, prefer: sets.solve(version, state, prefer, django="6.1.3"),
        )

    blocked = path([view("1.0.0", ["acme_a", "acme_b"])])
    assert blocked["steps"] == [] and blocked["blocked"] == "apps_incompatible"
    ready = path([view("1.0.0", ["acme_a", "acme_b"]), view("1.1.0", ["acme_a", "acme_b"], ">=0.21.0,<0.23.0")])
    [step] = ready["steps"]
    assert sorted((change["component_id"], change["version"]) for change in step["apps"]) == [
        ("acme", "1.1.0"),
        ("acme_a", "1.1.0"),
        ("acme_b", "1.1.0"),
    ]


def test_a_dependency_on_a_suite_brings_the_suite_and_its_members():
    entries = [
        app_entry("acme_a", "1.0.0"),
        app_entry("acme_b", "1.0.0"),
        app_entry("user", "1.0.0", dependencies={"acme": ">=1.0"}),
    ]
    inventory = {"core": {"version": "0.21.0"}, "apps": []}
    sets = AppSets(inventory, entries, python="3.14.0", provided=(), suites=[view("1.0.0", ["acme_a", "acme_b"])])
    resolution, _ = sets.solve("0.21.0", sets.installed, "minimal", django="6.1.3", required={"user": "1.0.0"})
    assert resolution.ok
    assert sorted((choice.component_id, choice.kind, choice.action) for choice in resolution.choices) == [
        ("acme", "suite", "install"),
        ("acme_a", "app", "install"),
        ("acme_b", "app", "install"),
        ("user", "app", "install"),
    ]


def standalone_inventory(*app_ids, skeleton=">=0.21.0,<0.22.0"):
    """Apps installed on their own before their suite was signed (a v3 suite, #1088)."""

    def entry(app_id):
        manifest = {
            "app_id": app_id,
            "version": "1.0.0",
            "compatibility": {"skeleton": skeleton, "python": ">=3.12", "django": ">=6.0"},
            "dependencies": {},
            "conflicts": {},
        }
        return {"manifest": manifest, "state": "installed"}

    return {"core": {"version": "0.21.0"}, "apps": [entry(app_id) for app_id in app_ids]}


def test_the_core_step_moves_apps_installed_alone_into_their_signed_suite(subtests):
    """#1210: a member version picked for a core step brings its suite, never the member alone."""
    old = ">=0.21.0,<0.22.0"
    entries = [
        app_entry("acme_a", "1.0.0", old),
        app_entry("acme_b", "1.0.0", old),
        app_entry("acme_c", "1.0.0", old),
        app_entry("other", "1.0.0", old),
        app_entry("acme_a", "1.1.0"),
        app_entry("acme_b", "1.1.0"),
        app_entry("acme_c", "1.1.0"),
        app_entry("other", "1.1.0"),
    ]
    core = [{"version": "0.22.0", "source_id": "local", "from_versions": ">=0.21.0", "compatible": True}]
    suite = view("1.1.0", ["acme_a", "acme_b"], ">=0.21.0,<0.23.0", optional=["acme_c"])

    def step(inventory, entries=entries):
        sets = AppSets(inventory, entries, python="3.14.0", provided=(), suites=[suite])
        path = core_path_with_apps(
            "django-skeleton",
            "0.21.0",
            core,
            enforce_lines=False,
            apps_state=sets.installed,
            solve=lambda version, state, prefer: sets.solve(version, state, prefer, django="6.1.3"),
        )
        [found] = path["steps"]
        return sorted(
            (change["component_id"], change.get("kind", "app"), change["version"]) for change in found["apps"]
        )

    with subtests.test("required members and the optional one installed"):
        assert step(standalone_inventory("acme_a", "acme_b", "acme_c", "other")) == [
            ("acme", "suite", "1.1.0"),
            ("acme_a", "app", "1.1.0"),
            ("acme_b", "app", "1.1.0"),
            ("acme_c", "app", "1.1.0"),
            ("other", "app", "1.1.0"),  # Not a member: it still moves on its own.
        ]
    with subtests.test("an optional member not installed stays out"):
        assert step(standalone_inventory("acme_a", "acme_b")) == [
            ("acme", "suite", "1.1.0"),
            ("acme_a", "app", "1.1.0"),
            ("acme_b", "app", "1.1.0"),
        ]
    with subtests.test("the same version from another source is not the suite's"):
        foreign = [
            {**entry, "source_id": "other-source"} if entry["component_id"] == "other" else entry for entry in entries
        ]
        foreign.append({**app_entry("acme_a", "1.2.0"), "source_id": "other-source"})
        sets = AppSets(standalone_inventory("acme_a"), foreign, python="3.14.0", provided=(), suites=[suite])
        by_id = {(entry["component_id"], entry["version"]): entry for entry in sets.entries}
        assert by_id[("acme_a", "1.1.0")]["dependencies"] == {"acme": "==1.1.0"}
        assert by_id[("acme_a", "1.2.0")]["dependencies"] == {}
        assert by_id[("other", "1.1.0")]["dependencies"] == {}


def test_apps_installed_alone_join_the_signed_suite_in_the_plan(suite_agent, subtests):
    """#1210: the set of a step that moves members carries the suite directive and passes the preview."""
    for optional in ((C,), ()):
        with subtests.test(optional=optional):
            apps = []
            for app_id in (A, B, *optional):
                result = suite_agent.fetch_release(app_id, "1.4.0", "local")
                apps.append({"manifest": result["manifest"], "digest": result["digest"], "state": "installed"})
            inventory = {"generation": 3, "core": {"version": CORE}, "apps": apps, "runtime": RUNTIME}
            write_inventory(suite_agent, inventory)
            if optional:
                suite_agent.publish("1.5.0")
            selection = set_selection(suite_agent, {"kind": "apps_update_all"})
            assert sorted((change["component_id"], change["kind"]) for change in selection["changes"]) == sorted(
                [(SUITE_ID, "suite"), *((app_id, "app") for app_id in (A, B, *optional))]
            )
            assert [(item["suite_id"], item["version"], item["optional"]) for item in selection["suites"]] == [
                (SUITE_ID, "1.5.0", list(optional))
            ]
            request = fetched_plan(suite_agent, {"kind": "apps_update_all"})
            suites = preview_suites(
                suite_agent.store,
                suite_agent.config,
                inventory,
                packages_of(suite_agent, request),
                request["app_ids"],
                request["suite_plan"],
            )
            assert suites[SUITE_ID]["version"] == "1.5.0"
            assert suites[SUITE_ID]["members"] == {"required": [A, B], "optional": list(optional)}
            # The member refusal of the preview (#1140) no longer applies: the plan moves the suite.
            planning.check_preview(
                suite_agent, request["action"], request["artifacts"], request["app_ids"], suites=request["suite_plan"]
            )


def test_prepare_builds_the_release_with_the_directives_and_shows_them_in_the_plan(suite_agent, monkeypatch):
    from deployment_agent import assembly

    inventory = suite_agent.state()["inventory"]
    seen = {}

    def create_release(config, store, backend, base, artifacts, app_ids, release, **options):
        seen.update(options)
        release.mkdir()
        (release / "approved.txt").write_text("after")
        record = {"version": "1.4.0", "name": "Acme", "members": {"required": sorted([A, B]), "optional": []}}
        return {**base, "generation": base["generation"] + 1, "suites": {SUITE_ID: record}, "retained_schema_paths": []}

    monkeypatch.setattr(
        planning, "check_preview", lambda *args, **kwargs: (suite_agent.state(), suite_agent.source, inventory)
    )
    monkeypatch.setattr(planning, "create_release", create_release)
    suite_agent.backend.manage = lambda *args, **kwargs: None
    suite_agent.backend.export_infrastructure = lambda release, path: path.write_text("{}")
    suite_agent.backend.active = lambda: suite_agent.source
    suite_agent.config["backend"] = "fake"
    suite_agent.config["active_link"] = str(suite_agent.source.parent / "active")
    suite_agent.backend.probe = lambda release: {
        "commands": RELEASE_COMMANDS,
        "migrations": [],
        "applied": [],
        "targets": [],
        "impact": {},
    }
    (suite_agent.store.root.parent / "releases").mkdir(exist_ok=True)
    plan_id = planning.request_set_preview(
        suite_agent, {"kind": "suite_install", "suite_id": SUITE_ID, "version": "1.4.0", "source_id": "local"}
    )
    plan = planning.prepare(suite_agent, plan_id)
    assert plan is not None, suite_agent.store.get("plans", plan_id)
    [directive] = seen["suites"]
    assert directive["suite_id"] == SUITE_ID and directive["optional"] == []
    [change] = plan["suites"]
    assert (change["operation"], change["installed"], change["version"]) == ("install", None, "1.4.0")
    assert change["members"] == {"required": sorted([A, B]), "optional": []}
    assert directive["artifact"] in assembly.referenced_artifacts(suite_agent)
