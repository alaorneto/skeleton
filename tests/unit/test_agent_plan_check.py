"""The agent asks the target release for its verdict on a plan (#1144).

The release is the core of this checkout, run in process: ``python`` of the fake backend calls
the same ``plan-check`` the release would run in its own environment.
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import plan_check, releases  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import manifest_template  # noqa: E402
from skeleton.system.packaging import plan_check as release_plan_check  # noqa: E402
from skeleton_protocol.contract import ENVELOPE  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "tests" / "protocol" / "vectors"
ENVIRONMENT = {"python_full_version": "3.14.0", "python_version": "3.14", "sys_platform": "linux"}
RESOLVE = {"core": "0.21.0", "python": "3.14.0", "django": "6.1.3", "target_environment": ENVIRONMENT, "suites": {}}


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


def core(version="0.21.0"):
    manifest = app("core", version)
    for key in ("app_id", "app_label", "package_name", "app_config", "runtime"):
        manifest.pop(key)
    manifest.update(kind="core", component_id="django-skeleton")
    manifest["migrations"] = {"leaves": [], "from_versions": ">=0.0.0"}
    return manifest


class Store:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, kind, name):
        return self.root / kind / name


class Release:
    """A backend whose ``python`` runs the checkout's plan-check; it records every call."""

    def __init__(self, *, answer=None):
        self.calls = []
        self.answer = answer

    def prepare(self, release):
        self.calls.append("prepare")

    def manage(self, release, arguments, profile, *, code):
        self.calls.append(arguments[0])

    def python(self, release, arguments, profile, *, code):
        self.calls.append("plan-check")
        assert arguments[:4] == ["-m", "skeleton.system.packages", "plan-check", "--input"]
        source, output = Path(arguments[4]), Path(arguments[6])
        if self.answer is None:
            release_plan_check.run(source, output)
        else:
            output.write_bytes(self.answer(json.loads(source.read_bytes())))


def config(tmp_path):
    return {
        "approved_publishers": {"fixture-publisher": str(VECTORS / "publisher.pub.pem")},
        "platform_publishers": False,
    }


def check(tmp_path, backend, manifests, **options):
    return plan_check.check_release(
        config(tmp_path),
        Store(tmp_path),
        backend,
        tmp_path,
        core=options.pop("core", core()),
        manifests=manifests,
        packages=options.pop("packages", []),
        resolve=RESOLVE,
        previous={"apps": []},
        entries=[],
        opted_in=options.pop("opted_in", ()),
    )


def test_only_a_core_from_the_minimum_answers(subtests):
    for version, expected in {
        "0.19.1": False,
        "0.20.0": False,
        "0.21.0": True,
        "1.0.0": True,
        "0.21.0rc1": False,
    }.items():
        with subtests.test(version):
            assert plan_check.supported({"version": version}) is expected
    assert plan_check.supported(None) is False and plan_check.supported({"version": "x"}) is False


def test_a_release_without_plan_check_runs_none_of_its_code(tmp_path):
    backend = Release()
    assert check(tmp_path, backend, [app("demo")], core=core("0.19.1")) is None
    assert backend.calls == []


def test_the_release_resolves_the_set_and_names_the_libraries(tmp_path):
    backend = Release()
    calendar = {**app("cal"), "dependencies": {"org.skeleton.calendar": ">=0"}}  # A library the core provides.
    response = check(tmp_path, backend, [app("top", base=">=0"), app("base"), calendar])
    resolution = plan_check.resolution_of(response["resolution"])
    assert resolution.ok and set(resolution.order) == {"org.test.base", "org.test.top", "org.test.cal"}
    assert resolution.order.index("org.test.base") < resolution.order.index("org.test.top")
    assert response["retained_libraries"] == [] and backend.calls == ["plan-check"]
    assert list(Path(tmp_path, "probe").iterdir()) == []  # Request and response removed.


def test_a_manifest_the_release_refuses_keeps_today_s_code(tmp_path, subtests):
    with subtests.test("manifest"), pytest.raises(AgentError) as raised:
        check(tmp_path, Release(), [{**app("demo"), "future_field": 1}])
    assert (raised.value.code, raised.value.status) == ("package_verification_failed", 409)
    with subtests.test("first-party name"), pytest.raises(AgentError) as raised:
        check(tmp_path, Release(), [app("demo")], opted_in=["unknown"])
    assert raised.value.code == "unknown_bundled_app"
    with subtests.test("dependency"):
        response = check(tmp_path, Release(), [app("consumer", absent=">=1.0")])
        error = releases.dependency_error(plan_check.resolution_of(response["resolution"]))
        assert error.code == "dependency_unsatisfied" and error.details[0]["code"] == "missing_dependency"


def test_a_field_this_agent_does_not_know_is_accepted_when_the_release_knows_it(tmp_path, monkeypatch):
    """The agent keeps the field (envelope); the release that defines it validates the manifest."""
    manifest = {**app("demo"), "future_field": {"anything": 1}}
    assert ENVELOPE.manifest(manifest)["future_field"] == {"anything": 1}

    validate = release_plan_check.validate_manifest

    def knows_the_field(value):
        return validate({k: v for k, v in value.items() if k != "future_field"})

    monkeypatch.setattr(release_plan_check, "validate_manifest", knows_the_field)
    response = check(tmp_path, Release(), [manifest])
    assert response["manifests"] == [{"ok": True}, {"ok": True}]


@pytest.mark.skipif(not hasattr(__import__("os"), "O_NOFOLLOW"), reason="Pacotes exigem os.O_NOFOLLOW.")
def test_a_package_is_verified_by_the_release_with_this_node_s_publishers(tmp_path):
    response = check(tmp_path, Release(), [], packages=[str(VECTORS / "app.skapp")])
    assert response["packages"][0]["ok"] and response["packages"][0]["kind"] == "app"


def _valid(request):
    return json.loads(release_plan_check.canonical_json(release_plan_check.plan_check(request)))


def test_a_response_out_of_its_schema_fails_closed(subtests):
    request = plan_check.build_request(manifests=[app("demo"), app("other")], resolve=RESOLVE)
    good = _valid(request)
    assert plan_check.validate_response(request, good) is good
    problem = {"code": "missing_dependency", "component": "org.test.demo"}
    cases = {
        "not an object": [],
        "extra field": {**good, "message": "trust me"},
        "missing field": {key: value for key, value in good.items() if key != "bundled"},
        "version": {**good, "plan_check": 2},
        "fewer verdicts": {**good, "manifests": good["manifests"][:1]},
        "manifest message": {
            **good,
            "manifests": [{"ok": False, "code": "manifest_invalid", "error": "x"}, {"ok": True}],
        },
        "manifest code": {**good, "manifests": [{"ok": False, "code": "other"}, {"ok": True}]},
        "unknown problem": {
            **good,
            "resolution": {"ok": False, "order": [], "problems": [{**problem, "code": "new_code"}]},
        },
        "ok with problems": {**good, "resolution": {"ok": True, "order": [], "problems": [problem]}},
        "long text": {**good, "resolution": {"ok": True, "order": ["x" * 600], "problems": []}},
        "unrequested retained": {**good, "retained_libraries": ["calendar"]},
        "bundled": {**good, "bundled": {"ok": True, "opted_in": [], "app_ids": [1]}},
        "package for another path": {**good, "packages": [{"path": "/x", "ok": False, "code": "package_invalid"}]},
    }
    for name, response in cases.items():
        with subtests.test(name), pytest.raises(AgentError) as raised:
            plan_check.validate_response(request, response)
        assert (raised.value.code, raised.value.status) == ("plan_check_invalid", 502)


def test_a_missing_malformed_or_oversized_answer_fails_closed(tmp_path, monkeypatch, subtests):
    cases = {
        "malformed": lambda request: b"{not json",
        "oversized": lambda request: b" " * 64 + b"{}",
        "foreign": lambda request: json.dumps({"plan_check": 1}).encode(),
    }
    monkeypatch.setattr(plan_check, "MAX_RESPONSE_BYTES", 32)
    for name, answer in cases.items():
        with subtests.test(name), pytest.raises(AgentError) as raised:
            check(tmp_path, Release(answer=answer), [app("demo")])
        assert raised.value.code == "plan_check_invalid"

    class Silent(Release):
        def python(self, release, arguments, profile, *, code):
            self.calls.append("plan-check")

    with subtests.test("no answer"), pytest.raises(AgentError) as raised:
        check(tmp_path, Silent(), [app("demo")])
    assert raised.value.code == "plan_check_invalid"


def test_a_tampered_package_is_refused_before_any_release_code_runs(tmp_path):
    """``verified`` reads every package of the plan before the release is built (#1144)."""
    pytest.importorskip("fcntl")
    from tests.unit.release_helpers import read_archive, write_archive

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    members = read_archive(VECTORS / "app.skapp")
    signature = members["manifest.sig"]
    write_archive(uploads / ("a" * 64), {**members, "manifest.sig": signature[:-4] + b"AAA="})
    with pytest.raises(AgentError) as raised:
        releases.verified(Store(tmp_path), config(tmp_path), "a" * 64)
    assert raised.value.code == "package_verification_failed"


def test_the_build_takes_the_release_s_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(releases, "build_lock", lambda *arguments, **options: {"django": {"version": "6.1.3"}})
    backend = Release()
    release = tmp_path / "release"
    release.mkdir()
    base, top = app("base"), app("top", base=">=0")
    entries = {manifest["app_id"]: {"manifest": manifest, "state": "installed"} for manifest in (top, base)}
    result = releases._finalize(
        config(tmp_path),
        Store(tmp_path),
        backend,
        release,
        {"generation": 3, "apps": []},
        {"version": "0.21.0", "manifest": core(), "digest": "c" * 64},
        entries,
        [top, base],
        ENVIRONMENT,
        [],
        [],
        {},
        [],
    )
    assert backend.calls == ["prepare", "plan-check", "check", "collectstatic"]
    assert [entry["manifest"]["app_id"] for entry in result["apps"]] == ["org.test.base", "org.test.top"]
    assert result["retained_libraries"] == [] and result["generation"] == 4
    assert json.loads((release / "inventory.json").read_text())["generation"] == 4


class Probe:
    """A backend whose ``python`` runs the probe in this interpreter, as the release's would."""

    def __init__(self, active, *, fail=False):
        self.active_path, self.fail, self.calls = active, fail, []

    def active(self):
        return self.active_path

    def python(self, release, arguments, profile, *, code):
        import subprocess
        import sys

        self.calls.append((profile, code))
        if self.fail:
            raise AgentError(code, 409)
        root = Path(__file__).resolve().parents[2]
        subprocess.run([sys.executable, *map(str, arguments)], check=True, cwd=root, capture_output=True)


def test_without_a_core_beside_the_agent_an_older_release_answers_through_a_probe(tmp_path, monkeypatch, subtests):
    """An agent installed from its own package (#1153) has no core: the active release answers."""
    from deployment_agent import config as agent_config
    from skeleton.conf.bundled import library_app_ids

    def missing(config):
        raise ModuleNotFoundError("skeleton")

    monkeypatch.setattr(agent_config, "installed_bundled_app_ids", missing)
    active = tmp_path / "active"
    active.mkdir()
    (active / "inventory.json").write_text(json.dumps({"core": {"manifest": core("0.19.0")}}))
    with subtests.test("probe"):
        backend = Probe(active)
        ids = plan_check.provided_app_ids({}, backend, Store(tmp_path))
        assert ids == library_app_ids() and backend.calls == [("build", "bundled_map_unavailable")]
        assert list((tmp_path / "probe").iterdir()) == []  # The answer file never stays.
    with subtests.test("the release cannot answer"), pytest.raises(AgentError) as raised:
        plan_check.provided_app_ids({}, Probe(active, fail=True), Store(tmp_path))
    assert raised.value.code == "bundled_map_unavailable"
