"""The suite manifest (#1147), package suite-doctor, suite-version and suite-migrate (#1132)."""

import copy
import json
import shutil
from pathlib import Path

import pytest

from skeleton.system.packages import PackageError, main, run_command, validate_manifest
from skeleton.system.packaging.limits import SUITES_CORE_MINIMUM
from skeleton.system.packaging.suite import (
    LegacySuiteFile,
    range_covers,
    read_suite_file,
    set_suite_version,
    suite_doctor,
    validate_suite_manifest,
)
from skeleton.system.suite_scaffold import build_suite_scaffold, create_suite
from skeleton.versioning import validate_specifier

A, B, C = "com.example.acme.acme-a", "com.example.acme.acme-b", "com.example.acme.acme-c"
SUITE_ID = "com.example.acme"


@pytest.fixture
def suite(tmp_path):
    scaffold = build_suite_scaffold(
        directory="acme",
        suite_id=SUITE_ID,
        publisher="example-publisher",
        apps=[("acme_a", A), ("acme_b", B)],
        optional_apps=[("acme_c", C)],
        version="1.4.0",
    )
    root, _files = create_suite(scaffold, tmp_path)
    return root


def edit_manifest(root, package, change):
    path = root / package / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    change(manifest)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def edit_suite(root, change):
    path = root / "suite.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    change(value)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def depend(root, package, dependency, required):
    edit_manifest(root, package, lambda m: m["dependencies"].update({dependency: required}))


def codes(report):
    return [problem["code"] for problem in report["problems"]]


def versions(root):
    found = {
        package: json.loads((root / package / "manifest.json").read_text(encoding="utf-8"))["version"]
        for package in ("acme_a", "acme_b", "acme_c")
    }
    found["suite"] = json.loads((root / "suite.json").read_text(encoding="utf-8"))["version"]
    return found


def test_a_generated_suite_is_a_consistent_manifest(suite):
    report = suite_doctor(suite)
    assert report["ok"] is True and report["problems"] == []
    assert report["suite_id"] == SUITE_ID and report["version"] == "1.4.0"
    assert report["required"] == [A, B] and report["optional"] == [C]
    assert {app_id: member["path"] for app_id, member in report["members"].items()} == {
        A: "acme_a",
        B: "acme_b",
        C: "acme_c",
    }
    manifest = read_suite_file(suite / "suite.json")
    assert manifest["kind"] == "suite" and manifest["publisher"] == "example-publisher"
    assert manifest["compatibility"]["skeleton"] == validate_specifier(f">={SUITES_CORE_MINIMUM},<1.0.0")
    assert manifest["icon"] == "icon.svg" and (suite / "docs" / "README.md").is_file()
    for package in ("acme_a", "acme_b", "acme_c"):
        member = json.loads((suite / package / "manifest.json").read_text(encoding="utf-8"))
        assert member["suite"] == SUITE_ID and member["version"] == "1.4.0"


def test_suite_doctor_reports_every_suite_problem(suite, subtests):
    def undeclared(root):
        edit_manifest(root, "acme_b", lambda m: m.pop("suite"))

    def other_suite(root):
        edit_manifest(root, "acme_b", lambda m: m.update(suite="com.example.other"))

    def mismatch(root):
        edit_manifest(root, "acme_b", lambda m: m.update(version="1.5.0"))

    def publisher(root):
        edit_manifest(root, "acme_b", lambda m: m.update(publisher="other-publisher"))

    def narrower(root):
        edit_manifest(root, "acme_b", lambda m: m["compatibility"].update(skeleton=">=0.22.0,<1.0.0"))

    def python(root):
        edit_manifest(root, "acme_b", lambda m: m["compatibility"].update(python=">=3.13,<3.15"))

    def excluded(root):
        depend(root, "acme_b", A, ">=2.0.0,<3.0.0")

    def required_on_optional(root):
        depend(root, "acme_a", C, ">=1.4.0,<2.0.0")

    def missing(root):
        edit_suite(root, lambda s: s["members"]["required"].append("x.y"))

    def not_listed(root):
        edit_suite(root, lambda s: s["members"]["optional"].clear())

    def duplicated(root):
        (root / "acme_d").mkdir()
        (root / "acme_d" / "manifest.json").write_bytes((root / "acme_a" / "manifest.json").read_bytes())

    def invalid_suite(root):
        (root / "suite.json").write_text('{"suite_id": "com.example.acme", "kind": "suite"}', encoding="utf-8")

    def legacy(root):
        (root / "suite.json").write_text(
            json.dumps({"suite_id": SUITE_ID, "name": "Acme", "description": "", "members": [A, B, C]}),
            encoding="utf-8",
        )

    def no_suite(root):
        (root / "suite.json").unlink()

    def invalid_app(root):
        (root / "acme_x").mkdir()
        (root / "acme_x" / "manifest.json").write_text("{}", encoding="utf-8")

    def bad_icon(root):
        (root / "icon.svg").write_text('<svg viewBox="0 0 24 24"><script/></svg>', encoding="utf-8")

    def no_docs(root):
        shutil.rmtree(root / "docs")

    cases = {
        "member without suite": (undeclared, "suite_member_not_declared"),
        "member of another suite": (other_suite, "suite_member_other_suite"),
        "version mismatch": (mismatch, "suite_version_mismatch"),
        "publisher mismatch": (publisher, "suite_publisher_mismatch"),
        "member range narrower than the suite": (narrower, "suite_compatibility_not_covered"),
        "member python narrower than the suite": (python, "suite_compatibility_not_covered"),
        "dependency excludes the version": (excluded, "suite_dependency_excludes_version"),
        "required depends on optional": (required_on_optional, "suite_required_depends_on_optional"),
        "member missing": (missing, "suite_member_missing"),
        "app claims the suite but is not listed": (not_listed, "suite_app_not_member"),
        "app duplicated": (duplicated, "suite_app_duplicated"),
        "invalid suite.json": (invalid_suite, "suite_file_invalid"),
        "first suite.json format": (legacy, "suite_file_outdated"),
        "no suite.json": (no_suite, "suite_file_missing"),
        "invalid app manifest": (invalid_app, "suite_app_invalid"),
        "icon is not a stroke icon": (bad_icon, "suite_file_invalid"),
        "documentation root missing": (no_docs, "suite_file_invalid"),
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
        (suite / "acme_a" / "docs" / "spec.md").unlink()
        report = suite_doctor(suite)
        assert report["ok"] is False and report["problems"] == []
        assert "documentation_missing" in [p["code"] for p in report["members"][A]["problems"]]


def test_an_unrelated_app_in_the_repository_is_only_a_warning(suite):
    (suite / "tools_app").mkdir()
    shutil.copytree(suite / "acme_a", suite / "tools_app", dirs_exist_ok=True)
    edit_manifest(
        suite,
        "tools_app",
        lambda m: (m.pop("suite"), m.update(app_id="com.example.tools")),
    )
    report = suite_doctor(suite)
    assert [(p["code"], p.get("severity")) for p in report["problems"]] == [("suite_app_not_member", "warning")]


def test_a_wider_member_range_covers_the_suite():
    assert range_covers(">=0.19.0,<1.0.0", ">=0.21.0,<1.0.0")
    assert range_covers(">=0.21.0,<2.0.0", ">=0.21.0,<1.0.0")
    assert not range_covers(">=0.21.0,<0.30.0", ">=0.21.0,<1.0.0")
    assert not range_covers(">=0.21.1,<1.0.0", ">=0.21.0,<1.0.0")
    assert not range_covers(">=0.21.0,<1.0.0,!=0.25.0", ">=0.21.0,<1.0.0")


def manifest_value(suite):
    return json.loads((suite / "suite.json").read_text(encoding="utf-8"))


def test_the_suite_manifest_is_a_closed_format(suite, subtests):
    good = manifest_value(suite)
    assert validate_suite_manifest(copy.deepcopy(good))["members"] == {"required": [A, B], "optional": [C]}
    field = {"name": "region", "type": "str", "default": "", "label": "Região"}
    with_configuration = {**copy.deepcopy(good), "configuration": [field]}
    assert validate_suite_manifest(with_configuration)["configuration"] == [field]
    cases = {
        "unknown field": lambda v: v.update(extra=True),
        "kind other than suite": lambda v: v.update(kind="app"),
        "other manifest version": lambda v: v.update(manifest_version=2),
        "missing version": lambda v: v.pop("version"),
        "suite id of a member": lambda v: v.update(suite_id=A),
        "member twice": lambda v: v["members"]["required"].append(A),
        "member both required and optional": lambda v: v["members"]["optional"].append(A),
        "no required member": lambda v: v["members"].update(required=[]),
        "members as a list": lambda v: v.update(members=[A, B]),
        "icon not an svg path": lambda v: v.update(icon="icon.png"),
        "unsafe icon path": lambda v: v.update(icon="../icon.svg"),
        "configuration field invalid": lambda v: v.update(configuration=[{"name": "x", "type": "float", "default": 1}]),
        "configuration secret": lambda v: v.update(configuration=[{"name": "api_token", "type": "str", "default": ""}]),
        "configuration section": lambda v: v.update(configuration=[{**field, "section_id": "general"}]),
        "core floor before suites": lambda v: v["compatibility"].update(skeleton=">=0.19.0,<1.0.0"),
        "django range": lambda v: v["compatibility"].update(django=">=6.1"),
        "dependency on the core": lambda v: v["dependencies"].update({"django-skeleton": ">=0.21.0"}),
        "dependency on a member": lambda v: v["dependencies"].update({B: ">=1.0.0"}),
        "depends on and conflicts with": lambda v: (
            v["dependencies"].update({"com.example.crm": ">=1.0.0"}),
            v["conflicts"].update({"com.example.crm": "<2.0.0"}),
        ),
    }
    for name, change in cases.items():
        with subtests.test(name):
            value = copy.deepcopy(good)
            change(value)
            with pytest.raises(PackageError):
                validate_suite_manifest(value)
    with subtests.test("first format"), pytest.raises(LegacySuiteFile, match="suite-migrate"):
        validate_suite_manifest({"suite_id": SUITE_ID, "name": "Acme", "description": "", "members": [A]})


def test_the_app_manifest_declares_its_suite(suite, subtests):
    member = json.loads((suite / "acme_a" / "manifest.json").read_text(encoding="utf-8"))
    assert validate_manifest(copy.deepcopy(member))["suite"] == SUITE_ID
    standalone = copy.deepcopy(member)
    standalone.pop("suite")
    assert "suite" not in validate_manifest(standalone)
    cases = {
        "its own app id": lambda m: m.update(suite=m["app_id"]),
        "invalid id": lambda m: m.update(suite="Not An Id"),
        "core floor before suites": lambda m: m["compatibility"].update(skeleton=">=0.18.0,<1.0.0"),
    }
    for name, change in cases.items():
        with subtests.test(name):
            value = copy.deepcopy(member)
            change(value)
            with pytest.raises(PackageError):
                validate_manifest(value)
    with subtests.test("first-party app"):
        bundled = json.loads(Path("skeleton/contrib/calendar/manifest.json").read_text(encoding="utf-8"))
        bundled["suite"] = SUITE_ID
        bundled["compatibility"]["skeleton"] = f">={SUITES_CORE_MINIMUM},<1.0.0"
        with pytest.raises(PackageError, match="third-party"):
            validate_manifest(bundled)


def test_a_member_uses_another_member_only_through_a_declared_dependency(suite):
    with (suite / "acme_b" / "service_api.py").open("a", encoding="utf-8") as handle:
        handle.write("\nfrom applications.acme_a.service_api import ItemService  # noqa: E402,F401\n")
    report = suite_doctor(suite)
    assert report["ok"] is False
    assert "undeclared_dependency" in [p["code"] for p in report["members"][B]["problems"]]
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    assert suite_doctor(suite)["ok"] is True


def test_suite_version_moves_the_suite_and_every_member_at_once(suite):
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    result = run_command({"operation": "suite-version", "suite_root": str(suite), "version": "1.5.0"})
    assert result == {"suite_id": SUITE_ID, "previous": "1.4.0", "version": "1.5.0", "members": [A, B, C]}
    assert versions(suite) == {"acme_a": "1.5.0", "acme_b": "1.5.0", "acme_c": "1.5.0", "suite": "1.5.0"}
    assert suite_doctor(suite)["ok"] is True


def test_suite_version_refuses_and_writes_nothing(suite, subtests, monkeypatch):
    depend(suite, "acme_b", A, ">=1.4.0,<2.0.0")
    before = {"acme_a": "1.4.0", "acme_b": "1.4.0", "acme_c": "1.4.0", "suite": "1.4.0"}
    cases = {
        "same version": ("1.4.0", "greater"),
        "older version": ("1.3.9", "greater"),
        "dependency would refuse it": ("2.0.0", "excludes the suite version"),
        "invalid version": ("2.0", None),
    }
    for name, (version, message) in cases.items():
        with subtests.test(name), pytest.raises(PackageError, match=message):
            set_suite_version(suite, version)
        assert versions(suite) == before
    with subtests.test("a member ahead of the suite"):
        edit_manifest(suite, "acme_b", lambda m: m.update(version="1.6.0"))
        with pytest.raises(PackageError, match="greater than 1.6.0"):
            set_suite_version(suite, "1.5.0")
        edit_manifest(suite, "acme_b", lambda m: m.update(version="1.4.0"))
    with subtests.test("a write fails half way"):
        original = Path.write_text
        calls = []

        def failing(self, *args, **kwargs):
            calls.append(self)
            if len(calls) == 3:
                raise OSError("disk full")
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", failing)
        with pytest.raises(OSError):
            set_suite_version(suite, "1.5.0")
        monkeypatch.undo()
        assert versions(suite) == before


def test_the_first_format_is_migrated_once(suite):
    edit_suite(suite, lambda s: None)
    (suite / "suite.json").write_text(
        json.dumps({"suite_id": SUITE_ID, "name": "Acme", "description": "Office", "members": [A, B, C]}),
        encoding="utf-8",
    )
    for package in ("acme_a", "acme_b", "acme_c"):
        edit_manifest(suite, package, lambda m: m.pop("suite"))
    shutil.rmtree(suite / "docs")
    assert codes(suite_doctor(suite)) == ["suite_file_outdated"]
    result = run_command({"operation": "suite-migrate", "suite_root": str(suite)})
    assert result == {"suite_id": SUITE_ID, "version": "1.4.0", "members": [A, B, C]}
    manifest = read_suite_file(suite / "suite.json")
    assert manifest["members"] == {"required": [A, B, C], "optional": []}
    assert manifest["publisher"] == "example-publisher" and manifest["description"] == "Office"
    assert suite_doctor(suite)["ok"] is True
    with pytest.raises(PackageError):
        run_command({"operation": "suite-migrate", "suite_root": str(suite)})


def test_migration_needs_shared_values_or_options(suite):
    (suite / "suite.json").write_text(
        json.dumps({"suite_id": SUITE_ID, "name": "Acme", "description": "", "members": [A, B, C]}),
        encoding="utf-8",
    )
    edit_manifest(suite, "acme_b", lambda m: m.update(version="1.4.1"))
    before = (suite / "acme_a" / "manifest.json").read_bytes()
    with pytest.raises(PackageError, match="--version"):
        run_command({"operation": "suite-migrate", "suite_root": str(suite)})
    assert (suite / "acme_a" / "manifest.json").read_bytes() == before
    run_command({"operation": "suite-migrate", "suite_root": str(suite), "version": "1.5.0"})
    assert versions(suite) == {"acme_a": "1.5.0", "acme_b": "1.5.0", "acme_c": "1.5.0", "suite": "1.5.0"}


def test_the_command_line_fails_when_the_suite_is_not_ok(suite, capsys):
    edit_manifest(suite, "acme_b", lambda m: m.update(version="1.5.0"))
    with pytest.raises(SystemExit) as exit_info:
        main(["suite-doctor", str(suite)])
    assert exit_info.value.code == 1
    assert json.loads(capsys.readouterr().out)["problems"][0]["code"] == "suite_version_mismatch"
