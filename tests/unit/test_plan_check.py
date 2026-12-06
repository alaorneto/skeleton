"""The release's verdict on a plan of the deployment agent (#1144): ``plan-check`` of the core."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skeleton.conf.bundled import next_retained_libraries
from skeleton.system.dependencies import resolve_dependencies
from skeleton.system.packages import PackageError, manifest_template, validate_manifest
from skeleton.system.packaging import plan_check

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "tests" / "protocol" / "vectors"
TARGET = {"core": "0.3.0", "python": "3.14.0", "django": "6.1.3"}
packages_need_posix = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW"), reason="Pacotes assinados exigem os.O_NOFOLLOW (Linux ou macOS)."
)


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


def request(**fields):
    return {"plan_check": 1, **fields}


def test_manifest_verdicts_match_the_full_validator(subtests):
    valid = app("demo")
    cases = {
        "valid": valid,
        "unknown field": {**valid, "future_field": 1},
        "bad version": {**valid, "version": "not a version"},
        "missing kind": {key: value for key, value in valid.items() if key != "kind"},
    }
    response = plan_check.plan_check(request(manifests=list(cases.values())))
    for (name, manifest), verdict in zip(cases.items(), response["manifests"], strict=True):
        with subtests.test(name):
            try:
                validate_manifest(manifest)
            except PackageError:
                assert verdict == {"ok": False, "code": "manifest_invalid"}
            else:
                assert verdict == {"ok": True}


def test_the_resolution_is_the_resolver_s_own(subtests):
    base, middle, top = app("base"), app("middle", base=">=0.1"), app("top", middle=">=0.1", base=">=0.1")
    consumer = app("consumer", absent=">=1.0", base=">=0.2")
    cases = {"ordered": [top, middle, base], "problems": [consumer, base], "first-party": [app("cal", calendar=">=0")]}
    for name, manifests in cases.items():
        with subtests.test(name):
            response = plan_check.plan_check(request(manifests=manifests, resolve=TARGET))
            expected = resolve_dependencies(
                manifests, **TARGET, provided=response["bundled"]["app_ids"], target_environment=None
            )
            assert response["resolution"] == {
                "ok": expected.ok,
                "order": list(expected.order),
                "problems": [problem.as_dict() for problem in expected.problems],
            }


def test_the_core_provides_the_libraries_and_the_opted_in_apps(subtests):
    with subtests.test("libraries only"):
        bundled = plan_check.plan_check(request())["bundled"]
        assert bundled == {"ok": True, "opted_in": [], "app_ids": ["org.skeleton.calendar", "org.skeleton.ledger"]}
    with subtests.test("unknown name"):
        bundled = plan_check.plan_check(request(bundled={"opted_in": ["nope"]}, resolve=TARGET))
        assert bundled["bundled"] == {"ok": False, "code": "unknown_bundled_app", "opted_in": [], "app_ids": []}
        assert bundled["resolution"] is None


def test_the_retained_libraries_are_the_core_s_own():
    dependent = {"state": "installed", "manifest": {"dependencies": {"org.skeleton.calendar": ">=0"}}}
    previous = {"apps": [dependent], "retained_libraries": []}
    response = plan_check.plan_check(request(retained={"previous": previous, "entries": []}))
    assert response["retained_libraries"] == next_retained_libraries(previous, [], ()) == ["calendar"]


def test_an_invalid_manifest_skips_the_resolution():
    response = plan_check.plan_check(request(manifests=[{"kind": "app"}], resolve=TARGET))
    assert response["manifests"] == [{"ok": False, "code": "manifest_invalid"}] and response["resolution"] is None


def test_a_request_out_of_its_schema_is_refused(subtests):
    cases = {
        "version": {"plan_check": 2},
        "unknown field": request(extra=1),
        "manifests": request(manifests={}),
        "packages": request(packages=[1]),
        "trust": request(trust={"publisher": "not a key"}),
        "bundled": request(bundled={"opted_in": "calendar"}),
        "resolve": request(resolve={"core": "0.3.0", "unknown": 1}),
        "retained": request(retained={"previous": [], "entries": []}),
        "relative package": request(packages=["relative.skapp"]),
    }
    for name, value in cases.items():
        with subtests.test(name), pytest.raises(PackageError):
            plan_check.plan_check(value)


def test_the_command_reads_and_writes_json_without_django_settings(tmp_path):
    source, output = tmp_path / "request.json", tmp_path / "response.json"
    source.write_text(json.dumps(request(manifests=[app("demo")], resolve=TARGET)), encoding="utf-8")
    environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    completed = subprocess.run(
        [sys.executable, "-m", "skeleton.system.packages", "plan-check", "--input", source, "--output", output],
        cwd=tmp_path,
        env={**environment, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(completed.stdout)["plan_check"] == 1
    response = json.loads(output.read_bytes())
    assert response["manifests"] == [{"ok": True}] and response["resolution"]["order"] == ["org.test.demo"]


def test_a_response_over_the_limit_is_not_written(tmp_path, monkeypatch):
    source, output = tmp_path / "request.json", tmp_path / "response.json"
    source.write_text(json.dumps(request()), encoding="utf-8")
    monkeypatch.setattr(plan_check, "MAX_RESPONSE_BYTES", 10)
    with pytest.raises(PackageError, match="too large"):
        plan_check.run(source, output)
    assert not output.exists()


def _trust():
    return {"fixture-publisher": (VECTORS / "publisher.pub.pem").read_text(encoding="ascii")}


@packages_need_posix
def test_packages_are_verified_again_with_the_core_contract(tmp_path, subtests):
    from tests.unit.release_helpers import read_archive, write_archive

    digests = json.loads((VECTORS / "digests.json").read_text())
    good = str(VECTORS / "app.skapp")
    members = read_archive(VECTORS / "app.skapp")
    broken = tmp_path / "broken.skapp"
    signature = members["manifest.sig"]
    flipped = signature[:10] + (b"B" if signature[10:11] != b"B" else b"C") + signature[11:]
    write_archive(broken, {**members, "manifest.sig": flipped})
    response = plan_check.plan_check(request(trust=_trust(), packages=[good, str(broken)]))
    with subtests.test("verified"):
        assert response["packages"][0] == {"path": good, "ok": True, "kind": "app", "digest": digests["app.skapp"]}
    with subtests.test("refused without its message"):
        assert response["packages"][1] == {"path": str(broken), "ok": False, "code": "package_invalid"}
    with subtests.test("release"):
        release = str(VECTORS / "release.skapp")
        (verdict,) = plan_check.plan_check(request(trust=_trust(), packages=[release]))["packages"]
        assert verdict["ok"] and verdict["kind"] == "release" and verdict["digest"] == digests["release.skapp"]
