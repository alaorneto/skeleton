"""A plan chosen from the catalogue (#1091): the agent computes the set and fetches it while preparing."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import catalogue as catalogue_module  # noqa: E402
from deployment_agent import planning  # noqa: E402
from deployment_agent import service as service_module  # noqa: E402
from deployment_agent.catalogue import set_request  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import PackageError  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402

pytestmark = pytest.mark.posix


def release(component_id, version, skeleton, *, kind="app", dependencies=None, from_versions=">=0.0.0"):
    return {
        "component_id": component_id,
        "kind": kind,
        "version": version,
        "channel": "stable",
        "compatibility": {"skeleton": skeleton, "python": ">=3", "django": ">=5"},
        "migrations": {"leaves": [], "from_versions": from_versions},
        "dependencies": dependencies or {},
        "conflicts": {},
        "notes": "",
        "digest": "d" * 64,
        "publisher": "org.example",
        "artifact": f"{component_id}-{version}.skapp",
    }


def installed(app_id, version, skeleton, dependencies=None):
    manifest = {
        "app_id": app_id,
        "version": version,
        "compatibility": {"skeleton": skeleton, "python": ">=3", "django": ">=5"},
        "dependencies": dependencies or {},
        "conflicts": {},
    }
    return {"manifest": manifest, "state": "installed"}


CATALOGUE = [
    release("django-skeleton", "0.7.0", ">=0.1", kind="core", from_versions=">=0.6.0"),
    release("acme_c", "1.1.0", ">=0.7,<0.8"),
    release("acme_e", "1.5.0", ">=0.6,<1"),
    release("acme_a", "1.0.5", ">=0.6,<0.7"),
    release("acme_b", "1.0.0", ">=0.6,<0.7", dependencies={"acme_a": ">=1.0.5"}),
    release("acme_x", "1.0.0", ">=0.9"),
]
SUITES = [
    {
        "suite_id": "acme-core",
        "version": "1.0.0",
        "channel": "stable",
        "name": "Acme",
        "description": "",
        "notes": "",
        "members": {"acme_b": "1.0.0"},
    }
]


@pytest.fixture
def agent(tmp_path, monkeypatch):
    inventory = {
        "generation": 3,
        "core": {"version": "0.6.0"},
        "apps": [
            installed("acme_a", "1.0.0", ">=0.6,<0.8"),
            installed("acme_c", "1.0.0", ">=0.6,<0.7"),
            installed("acme_e", "1.0.0", ">=0.6,<1"),
        ],
    }
    service = bare_service(tmp_path, inventory=inventory)
    monkeypatch.setattr(
        catalogue_module,
        "validate_catalog",
        lambda envelope, publishers, *, minimum_generation, channels: envelope["body"],
    )
    folder = tmp_path / "index"
    folder.mkdir()
    body = {"generation": 1, "entries": CATALOGUE, "suites": SUITES}
    (folder / "index.json").write_text(json.dumps({"body": body}))
    service.config["catalogue_sources"] = [{"id": "acme", "path": str(folder / "index.json")}]
    service.check_updates()
    threads = []

    class Thread:
        def __init__(self, *, target, args, daemon, name):
            threads.append(SimpleNamespace(target=target, args=args))

        def start(self):
            pass

    monkeypatch.setattr(service_module.threading, "Thread", Thread)
    monkeypatch.setattr(planning.selfupdate, "agent_version", lambda: "0.7.3")
    fetched = []

    def fetch_release(component_id, version, source_id):
        fetched.append((component_id, version, source_id))
        return {"digest": f"{len(fetched):064x}"}

    service.fetch_release = fetch_release
    return SimpleNamespace(service=service, threads=threads, fetched=fetched, monkeypatch=monkeypatch)


def record(agent, summary):
    return agent.service.store.get("plans", summary["id"])


def fetch_of(plan):
    return [(item["component_id"], item["version"]) for item in plan["request"]["fetch"]]


def test_requests_are_closed(subtests):
    cases = {
        "unknown kind": {"kind": "everything"},
        "not a dict": ["core_step"],
        "extra field": {"kind": "apps_update_all", "artifacts": ["a" * 64]},
        "missing field": {"kind": "core_step", "version": "0.7.0", "source_id": "acme"},
        "empty text": {"kind": "app_install", "component_id": "", "version": "1", "source_id": "acme"},
        "long text": {"kind": "suite_install", "suite_id": "s" * 129, "version": "1", "source_id": "acme"},
        "not text": {"kind": "app_install", "component_id": 1, "version": "1", "source_id": "acme"},
        "bad scope": {"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "some"},
    }
    for name, body in cases.items():
        with subtests.test(name), pytest.raises(AgentError):
            set_request(body)
    assert set_request({"kind": "apps_update_all"}) == {"kind": "apps_update_all"}


def test_core_step_brings_the_required_or_all_compatible_apps(agent):
    summary = agent.service.preview_set(
        {"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "required"}
    )
    assert summary["state"] == "preparing" and agent.threads[-1].args == (summary["id"],)
    plan = record(agent, summary)
    assert plan["state"] == "preparing" and plan["generation"] == 3
    assert plan["request"]["action"] == "core_update" and plan["request"]["artifacts"] == []
    assert fetch_of(plan) == [("django-skeleton", "0.7.0"), ("acme_c", "1.1.0")]
    assert plan["progress"] == {"fetched": 0, "total": 2}
    assert agent.fetched == []  # Nothing is downloaded before the thread runs.
    plan["state"] = "failed"
    agent.service.store.put("plans", summary["id"], plan)
    every = agent.service.preview_set({"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "all"})
    assert fetch_of(record(agent, every)) == [("django-skeleton", "0.7.0"), ("acme_c", "1.1.0"), ("acme_e", "1.5.0")]


def test_core_step_must_be_the_first_step_and_fit_the_agent_line(agent):
    with pytest.raises(AgentError) as raised:
        agent.service.preview_set({"kind": "core_step", "version": "0.6.9", "source_id": "acme", "scope": "all"})
    assert (raised.value.code, raised.value.status) == ("set_step_not_first", 409)
    agent.monkeypatch.setattr(planning.selfupdate, "agent_version", lambda: "0.6.4")
    with pytest.raises(AgentError) as raised:
        agent.service.preview_set({"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "all"})
    assert raised.value.code == "agent_update_required"
    assert agent.threads == [] and list(agent.service.store.plans()) == []


def test_app_install_brings_its_dependencies_in_the_same_plan(agent):
    summary = agent.service.preview_set(
        {"kind": "app_install", "component_id": "acme_b", "version": "1.0.0", "source_id": "acme"}
    )
    plan = record(agent, summary)
    # acme_a is installed below the range acme_b needs: the plan updates it.
    assert plan["request"]["action"] == "update"
    assert fetch_of(plan) == [("acme_a", "1.0.5"), ("acme_b", "1.0.0")]
    assert [change["action"] for change in plan["request"]["set"]["changes"]] == ["update", "install"]


def test_app_install_refusals(agent, subtests):
    cases = {
        "installed already": ({"component_id": "acme_a", "version": "1.0.5"}, "already_installed_or_wrong_action"),
        "not in the catalogue": ({"component_id": "acme_z", "version": "1.0.0"}, "invalid_catalogue_selection"),
        "no compatible set": ({"component_id": "acme_x", "version": "1.0.0"}, "set_unsatisfiable"),
    }
    for name, (fields, code) in cases.items():
        with subtests.test(name), pytest.raises(AgentError) as raised:
            agent.service.preview_set({"kind": "app_install", "source_id": "acme", **fields})
        assert raised.value.code == code
    with pytest.raises(AgentError) as raised:
        agent.service.preview_set(
            {"kind": "app_install", "component_id": "acme_x", "version": "1.0.0", "source_id": "acme"}
        )
    assert raised.value.details[0]["code"] == "no_compatible_release"
    assert agent.threads == []


def test_update_all_and_suite_install(agent):
    every = agent.service.preview_set({"kind": "apps_update_all"})
    assert fetch_of(record(agent, every)) == [("acme_a", "1.0.5"), ("acme_e", "1.5.0")]
    plan = record(agent, every)
    plan["state"] = "failed"
    agent.service.store.put("plans", every["id"], plan)
    suite = agent.service.preview_set(
        {"kind": "suite_install", "suite_id": "acme-core", "version": "1.0.0", "source_id": "acme"}
    )
    plan = record(agent, suite)
    assert fetch_of(plan) == [("acme_a", "1.0.5"), ("acme_b", "1.0.0")]
    plan["state"] = "failed"
    agent.service.store.put("plans", suite["id"], plan)
    with pytest.raises(AgentError) as raised:
        agent.service.preview_set(
            {"kind": "suite_install", "suite_id": "acme-core", "version": "9.0.0", "source_id": "acme"}
        )
    assert raised.value.code == "invalid_catalogue_selection"


def test_nothing_to_update(tmp_path, agent):
    (tmp_path / "other").mkdir()
    service = bare_service(tmp_path / "other", inventory={"generation": 1, "core": {"version": "0.6.0"}, "apps": []})
    service.config["catalogue_sources"] = agent.service.config["catalogue_sources"]
    service.check_updates()
    with pytest.raises(AgentError) as raised:
        service.preview_set({"kind": "apps_update_all"})
    assert (raised.value.code, raised.value.status) == ("nothing_to_update", 409)


def test_the_thread_fetches_each_package_then_prepares(agent):
    summary = agent.service.preview_set(
        {"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "required"}
    )
    progress = []
    original_put = agent.service.store.put

    def put(kind, key, value):
        if isinstance(value, dict) and "progress" in value:
            progress.append(value["progress"])
        return original_put(kind, key, value)

    agent.monkeypatch.setattr(agent.service.store, "put", put)
    assert planning.fetch_set(agent.service, summary["id"]) is True
    assert agent.fetched == [("django-skeleton", "0.7.0", "acme"), ("acme_c", "1.1.0", "acme")]
    assert {"fetched": 1, "total": 2} in progress and {"fetched": 2, "total": 2} in progress
    plan = record(agent, summary)
    assert plan["request"]["artifacts"] == [f"{1:064x}", f"{2:064x}"]
    status = agent.service.plan_status(summary["id"])
    assert status["progress"] == {"fetched": 2, "total": 2}
    assert [item["component_id"] for item in status["request"]["fetch"]] == ["django-skeleton", "acme_c"]
    assert status["request"]["set"]["kind"] == "core_step"
    # A second run does not download again.
    assert planning.fetch_set(agent.service, summary["id"]) is True and len(agent.fetched) == 2


def test_a_core_fetched_as_a_release_package_is_planned_through_its_core_package(agent):
    """The catalogue's core entry is a release package (#1129): the plan names the core it carries."""
    summary = agent.service.preview_set(
        {"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "required"}
    )
    release_digest, core_digest, app_digest = "a" * 64, "b" * 64, "c" * 64

    def fetch_release(component_id, version, source_id):
        agent.fetched.append((component_id, version, source_id))
        if component_id == "django-skeleton":
            # The shape service.upload returns for a release package (_upload_release).
            return {
                "digest": release_digest,
                "kind": "release",
                "manifest": {"kind": "release", "version": version},
                "core": {"digest": core_digest, "manifest": {"kind": "core", "version": version}},
                "target": None,
                "agent": None,
            }
        return {"digest": app_digest, "kind": "app", "manifest": {"app_id": component_id, "version": version}}

    agent.service.fetch_release = fetch_release
    assert planning.fetch_set(agent.service, summary["id"]) is True
    assert agent.fetched == [("django-skeleton", "0.7.0", "acme"), ("acme_c", "1.1.0", "acme")]
    assert record(agent, summary)["request"]["artifacts"] == [core_digest, app_digest]


def test_a_failed_download_fails_the_plan(agent):
    summary = agent.service.preview_set({"kind": "apps_update_all"})

    def broken(component_id, version, source_id):
        raise AgentError("catalogue_artifact_hash_conflict", 409)

    agent.service.fetch_release = broken
    assert planning.prepare(agent.service, summary["id"]) is None
    status = agent.service.plan_status(summary["id"])
    assert (status["state"], status["error"]) == ("failed", "catalogue_artifact_hash_conflict")
    agent.service.ensure_available()  # The next preview is free to start.


def test_a_tampered_cache_offers_no_set(agent):
    def refuse(*args, **kwargs):
        raise PackageError("expired")

    agent.monkeypatch.setattr(catalogue_module, "validate_catalog", refuse)
    with pytest.raises(AgentError) as raised:
        agent.service.preview_set({"kind": "core_step", "version": "0.7.0", "source_id": "acme", "scope": "required"})
    assert raised.value.code == "set_step_not_first"


def test_core_step_accepts_first_step_of_an_alternative_reachable_target(agent, tmp_path):
    """#1124: selecting an intermediate or same-line target whose first step differs from latest."""
    entries = [
        release("django-skeleton", "0.6.1", ">=0.6.0,<=0.6.1", kind="core", from_versions=">=0.6.0,<=0.6.1"),
        *CATALOGUE,
    ]
    (tmp_path / "index" / "index.json").write_text(json.dumps({"body": {"generation": 2, "entries": entries}}))
    agent.service.check_updates()
    summary = agent.service.preview_set({"kind": "core_step", "version": "0.6.1", "source_id": "acme", "scope": "all"})
    plan = record(agent, summary)
    assert fetch_of(plan) == [("django-skeleton", "0.6.1"), ("acme_a", "1.0.5"), ("acme_e", "1.5.0")]
