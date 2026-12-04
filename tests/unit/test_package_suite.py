"""package suite-doctor and suite-version (#1132): one shared version for every member of a suite."""

import json
import shutil

import pytest

from skeleton.system.packages import PackageError, main, run_command
from skeleton.system.packaging.suite import set_suite_version, suite_doctor
from skeleton.system.suite_scaffold import build_suite_scaffold, create_suite

A, B = "com.example.acme.acme-a", "com.example.acme.acme-b"


@pytest.fixture
def suite(tmp_path):
    scaffold = build_suite_scaffold(
        directory="acme",
        suite_id="com.example.acme",
        publisher="example-publisher",
        apps=[("acme_a", A), ("acme_b", B)],
        version="1.4.0",
    )
    root, _files = create_suite(scaffold, tmp_path)
    return root


def edit_manifest(root, package, change):
    path = root / package / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def depend(root, package, dependency, required):
    edit_manifest(root, package, lambda m: m["dependencies"].update({dependency: required}))


def codes(report):
    return [problem["code"] for problem in report["problems"]]


def versions(root):
    return {
        package: json.loads((root / package / "manifest.json").read_text(encoding="utf-8"))["version"]
        for package in ("acme_a", "acme_b")
    }


def test_a_generated_suite_is_consistent(suite):
    report = suite_doctor(suite)
    assert report["ok"] is True and report["problems"] == []
    assert report["suite_id"] == "com.example.acme" and report["version"] == "1.4.0"
    assert {app_id: member["path"] for app_id, member in report["members"].items()} == {A: "acme_a", B: "acme_b"}


def test_suite_doctor_reports_every_suite_problem(suite, subtests):
    def mismatch(root):
        edit_manifest(root, "acme_b", lambda m: m.update(version="1.5.0"))

    def excluded(root):
        depend(root, "acme_b", A, ">=2.0.0,<3.0.0")

    def missing(root):
        (root / "suite.json").write_text(
            json.dumps({"suite_id": "com.example.acme", "name": "Acme", "description": "", "members": [A, B, "x.y"]}),
            encoding="utf-8",
        )

    def duplicated(root):
        (root / "acme_c").mkdir()
        (root / "acme_c" / "manifest.json").write_bytes((root / "acme_a" / "manifest.json").read_bytes())

    def invalid_suite(root):
        (root / "suite.json").write_text('{"suite_id": "com.example.acme"}', encoding="utf-8")

    def no_suite(root):
        (root / "suite.json").unlink()

    def invalid_app(root):
        (root / "acme_x").mkdir()
        (root / "acme_x" / "manifest.json").write_text("{}", encoding="utf-8")

    def member_problem(root):
        (root / "acme_a" / "docs" / "spec.md").unlink()

    cases = {
        "version mismatch": (mismatch, "suite_version_mismatch"),
        "dependency excludes the version": (excluded, "suite_dependency_excludes_version"),
        "member missing": (missing, "suite_member_missing"),
        "app duplicated": (duplicated, "suite_app_duplicated"),
        "invalid suite.json": (invalid_suite, "suite_file_invalid"),
        "no suite.json": (no_suite, "suite_file_missing"),
        "invalid app manifest": (invalid_app, "suite_app_invalid"),
    }
    backup = suite.parent / "backup"
    shutil.copytree(suite, backup)
    for name, (break_it, code) in cases.items():
        with subtests.test(name):
            shutil.rmtree(suite)
            shutil.copytree(backup, suite)
            break_it(suite)
            report = suite_doctor(suite)
            assert report["ok"] is False and code in codes(report), report
    with subtests.test("member doctor problem"):
        shutil.rmtree(suite)
        shutil.copytree(backup, suite)
        member_problem(suite)
        report = suite_doctor(suite)
        assert report["ok"] is False and report["problems"] == []
        assert "documentation_missing" in [p["code"] for p in report["members"][A]["problems"]]


def test_suite_doctor_warnings_keep_the_suite_ok(suite):
    (suite / "suite.json").write_text(
        json.dumps({"suite_id": "com.example.acme", "name": "Acme", "description": "", "members": [A]}),
        encoding="utf-8",
    )
    report = suite_doctor(suite)
    assert report["ok"] is True and codes(report) == ["suite_app_not_member"]
    edit_manifest(suite, "acme_a", lambda m: m.update(publisher="other-publisher"))
    edit_manifest(suite, "acme_b", lambda m: m["compatibility"].update(skeleton=">=0.19.0,<1.0.0"))
    (suite / "suite.json").write_text(
        json.dumps({"suite_id": "com.example.acme", "name": "Acme", "description": "", "members": [A, B]}),
        encoding="utf-8",
    )
    report = suite_doctor(suite)
    assert report["ok"] is True
    assert sorted(codes(report)) == ["suite_compatibility_differs", "suite_publishers_differ"]
    assert all(problem["severity"] == "warning" for problem in report["problems"])


def test_a_member_uses_another_member_only_through_a_declared_dependency(suite):
    with (suite / "acme_b" / "service_api.py").open("a", encoding="utf-8") as handle:
        handle.write("\nfrom applications.acme_a.service_api import ItemService  # noqa: E402,F401\n")
    report = suite_doctor(suite)
    assert report["ok"] is False
    assert "undeclared_dependency" in [p["code"] for p in report["members"][B]["problems"]]
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    assert suite_doctor(suite)["ok"] is True


def test_suite_version_moves_every_member_at_once(suite):
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    result = run_command({"operation": "suite-version", "suite_root": str(suite), "version": "1.5.0"})
    assert result == {"suite_id": "com.example.acme", "previous": "1.4.0", "version": "1.5.0", "members": [A, B]}
    assert versions(suite) == {"acme_a": "1.5.0", "acme_b": "1.5.0"}
    assert suite_doctor(suite)["ok"] is True


def test_suite_version_refuses_and_writes_nothing(suite, subtests):
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    cases = {
        "same version": ("1.4.0", "greater"),
        "older version": ("1.3.9", "greater"),
        "dependency would refuse it": ("2.0.0", "excludes the suite version"),
        "invalid version": ("2.0", None),
    }
    for name, (version, message) in cases.items():
        with subtests.test(name), pytest.raises(PackageError, match=message):
            set_suite_version(suite, version)
        assert versions(suite) == {"acme_a": "1.4.0", "acme_b": "1.4.0"}
    edit_manifest(suite, "acme_b", lambda m: m.update(version="1.4.1"))
    with pytest.raises(PackageError, match="different versions"):
        set_suite_version(suite, "1.6.0")
    assert versions(suite) == {"acme_a": "1.4.0", "acme_b": "1.4.1"}


def test_the_command_line_fails_when_the_suite_is_not_ok(suite, capsys):
    edit_manifest(suite, "acme_b", lambda m: m.update(version="1.5.0"))
    with pytest.raises(SystemExit) as exit_info:
        main(["suite-doctor", str(suite)])
    assert exit_info.value.code == 1
    assert json.loads(capsys.readouterr().out)["problems"][0]["code"] == "suite_version_mismatch"
