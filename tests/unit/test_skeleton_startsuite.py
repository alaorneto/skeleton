"""skeleton_startsuite and skeleton_startapp --suite (#1132): the repository of a suite of apps."""

import io
import json
import re
import shutil
import subprocess
import tomllib

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from skeleton.system.app_scaffold import core_docs_url
from skeleton.system.packages import load_manifest, run_command
from skeleton.system.packaging.limits import SUITES_CORE_MINIMUM
from skeleton.versioning import core_version, validate_specifier

APP_FILES = {
    "__init__.py",
    "apps.py",
    "models.py",
    "service_api.py",
    "views.py",
    "urls.py",
    "api_urls.py",
    "docs/spec.md",
    "docs/adr.md",
    "docs/service-api.md",
    "manifest.json",
    "migrations/__init__.py",
    "tests/__init__.py",
    "tests/conftest.py",
    "tests/test_service_api.py",
    "AGENTS.md",
}
ROOT_FILES = {
    "suite.json",
    "icon.svg",
    "docs/README.md",
    "README.md",
    "AGENTS.md",
    ".gitattributes",
    ".gitignore",
    "pyproject.toml",
    ".github/workflows/ci.yml",
    ".github/install-core.sh",
}
SUITE = {"suite_id": "com.example.acme", "publisher": "example-publisher"}


def startsuite(tmp_path, name="acme", apps=("acme_sales", "acme_stock"), **options):
    stdout = io.StringIO()
    arguments = [f"--app={app}" for app in apps]  # call_command cannot pass a list to an append option
    call_command(
        "skeleton_startsuite", name, *arguments, directory=str(tmp_path), stdout=stdout, **{**SUITE, **options}
    )
    return stdout.getvalue()


def generated(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}


def app_files(package):
    return {f"{package}/{name}" for name in APP_FILES} | {
        f"{package}/templates/{package}/{page}.html" for page in ("home", "summary")
    }


def test_generates_the_repository_of_a_suite(tmp_path):
    output = startsuite(
        tmp_path,
        apps=("acme_sales", "acme_stock=com.example.stock"),
        display_name="Acme",
        description="Apps base da Acme.",
        suite_version="1.4.0",
    )
    root = tmp_path / "acme"
    assert generated(root) == ROOT_FILES | app_files("acme_sales") | app_files("acme_stock")
    assert json.loads((root / "suite.json").read_text(encoding="utf-8")) == {
        "manifest_version": 1,
        "kind": "suite",
        "suite_id": "com.example.acme",
        "name": "Acme",
        "description": "Apps base da Acme.",
        "version": "1.4.0",
        "publisher": "example-publisher",
        "compatibility": {
            "skeleton": validate_specifier(f">={SUITES_CORE_MINIMUM},<1.0.0"),
            "python": validate_specifier(">=3.12,<3.15"),
        },
        "members": {"required": ["com.example.acme.acme-sales", "com.example.stock"], "optional": []},
        "dependencies": {},
        "conflicts": {},
        "documentation_root": "docs",
        "icon": "icon.svg",
        "configuration": [],
    }
    manifests = [load_manifest(root / package / "manifest.json") for package in ("acme_sales", "acme_stock")]
    assert [m["app_id"] for m in manifests] == ["com.example.acme.acme-sales", "com.example.stock"]
    assert {m["version"] for m in manifests} == {"1.4.0"}
    assert {m["publisher"] for m in manifests} == {"example-publisher"}
    assert {m["suite"] for m in manifests} == {"com.example.acme"}
    assert manifests[0]["compatibility"] == manifests[1]["compatibility"]
    report = run_command({"operation": "suite-doctor", "suite_root": str(root)})
    assert report["ok"] is True, report
    assert report["version"] == "1.4.0" and set(report["members"]) == {m["app_id"] for m in manifests}
    assert "suite-doctor acme --git-ref HEAD" in output and "suite-version acme" in output
    assert "PROJECT_APPS" not in output

    attributes = (root / ".gitattributes").read_text(encoding="utf-8")
    for name in (".gitattributes", ".gitignore", ".github", "pyproject.toml", "README.md", "AGENTS.md"):
        assert f"\n{name} export-ignore" in attributes
    assert "suite.json export-ignore" not in attributes
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    options = pyproject["tool"]["pytest"]["ini_options"]
    assert options["DJANGO_SETTINGS_MODULE"] == "skeleton.testing.host.settings"
    assert "testpaths" not in options and "project" not in pyproject
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert f"https://github.com/alaorneto/skeleton/blob/v{core_version()['version']}/AGENTS.md" in agents
    assert "suite-version" in agents
    assert "(../AGENTS.md)" in (root / "acme_sales" / "AGENTS.md").read_text(encoding="utf-8")


def test_the_generated_ci_tests_every_app_and_has_no_secret(tmp_path):
    startsuite(tmp_path)
    text = (tmp_path / "acme" / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "\t" not in text and "${directory}" not in text and "$$" not in text
    assert f'SKELETON_VERSION: "{core_version()["version"]}"' in text
    assert "for manifest in */manifest.json" in text and "GITHUB_ENV" in text
    assert "suite-doctor acme --git-ref HEAD" in text and "path: acme" in text
    assert "skeleton_protocol-" not in text and "bash acme/.github/install-core.sh" in text  # #1194
    assert "django check --fail-level WARNING" in text  # The suite is read from suite.json (#1192).
    assert "secrets." not in text and "PRIVATE KEY" not in text
    assert not re.search(r"(^|[\s(\[])@[A-Za-z0-9-]", text, re.MULTILINE)  # no GitHub mention
    yaml = pytest.importorskip("yaml")  # not a dependency of the core
    assert {"test"} <= set(yaml.safe_load(text)["jobs"])


@pytest.mark.parametrize(
    ("name", "apps", "options"),
    [
        ("Acme", ("acme_a",), {}),
        ("acme", (), {}),
        ("acme", ("acme_a", "acme_a"), {}),
        ("acme", ("acme_a=com.example.x", "acme_b=com.example.x"), {}),
        ("acme", ("acme_a=",), {}),
        ("acme", ("sk_acme",), {}),
        ("acme", ("Acme",), {}),
        ("acme", ("acme_a=com.example.acme",), {}),
        ("acme", ("acme_a",), {"suite_id": "Bad Id"}),
        ("acme", ("acme_a",), {"publisher": "-bad"}),
        ("acme", ("acme_a",), {"suite_version": "1.0"}),
        ("acme", ("acme_a",), {"display_name": 'com "aspas"'}),
    ],
    ids=[
        "directory",
        "no-app",
        "repeated-label",
        "repeated-app-id",
        "empty-app-id",
        "reserved-label",
        "label",
        "app-id-is-suite-id",
        "suite-id",
        "publisher",
        "version",
        "display-name",
    ],
)
def test_refuses_invalid_input_without_writing(tmp_path, name, apps, options):
    with pytest.raises(CommandError):
        startsuite(tmp_path, name=name, apps=apps, **options)
    assert list(tmp_path.iterdir()) == []


def test_never_overwrites_an_existing_directory(tmp_path):
    (tmp_path / "acme").mkdir()
    (tmp_path / "acme" / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(CommandError, match="already exists"):
        startsuite(tmp_path)
    assert generated(tmp_path / "acme") == {"keep.txt"}


def test_a_committed_suite_passes_the_suite_doctor(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    startsuite(tmp_path)
    root = tmp_path / "acme"
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
    for arguments in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "initial"]):
        subprocess.run(["git", *identity, *arguments], cwd=root, check=True, capture_output=True)
    report = run_command({"operation": "suite-doctor", "suite_root": str(root), "git_ref": "HEAD"})
    assert report["ok"] is True, report
    assert len(report["commit"]) == 40


def test_generated_docs_never_link_outside_the_suite(tmp_path):
    startsuite(tmp_path)
    root = (tmp_path / "acme").resolve()
    version = core_version()["version"]
    allowed = (f"{core_docs_url(version)}/", f"https://github.com/alaorneto/skeleton/blob/v{version}/AGENTS.md")
    external = []
    for document in sorted(root.rglob("*.md")):
        for target in re.findall(r"\]\(([^)\s]+)\)", document.read_text(encoding="utf-8")):
            if "://" in target:
                external.append(target)
                continue
            path = target.split("#", 1)[0]
            resolved = (document.parent / path).resolve() if path else document
            assert resolved.is_relative_to(root) and resolved.is_file(), f"{document.relative_to(root)}: {target}"
    assert external
    for target in external:
        assert target.startswith(allowed), target


def startapp(suite_root, label="acme_extra", **options):
    stdout = io.StringIO()
    call_command(
        "skeleton_startapp",
        label,
        suite=str(suite_root),
        stdout=stdout,
        **{"app_id": "com.example.acme.extra", "publisher": "example-publisher", **options},
    )
    return stdout.getvalue()


def test_startapp_adds_an_app_to_a_suite_at_its_version(tmp_path):
    startsuite(tmp_path, suite_version="2.3.1")
    root = tmp_path / "acme"
    output = startapp(root, model="Order")
    assert {f"acme_extra/{path}" for path in generated(root / "acme_extra")} == app_files("acme_extra")
    manifest = load_manifest(root / "acme_extra" / "manifest.json")
    assert manifest["version"] == "2.3.1"
    assert manifest["suite"] == "com.example.acme"
    suite = json.loads((root / "suite.json").read_text(encoding="utf-8"))
    assert suite["members"]["required"][-1] == "com.example.acme.extra" and len(suite["members"]["required"]) == 3
    assert suite["members"]["optional"] == []
    assert "2.3.1" in output and "SKELETON_DEV_APPS" in output and "members.required" in output
    assert run_command({"operation": "suite-doctor", "suite_root": str(root)})["ok"] is True


def test_startapp_adds_an_optional_member(tmp_path):
    startsuite(tmp_path)
    root = tmp_path / "acme"
    output = startapp(root, optional=True)
    suite = json.loads((root / "suite.json").read_text(encoding="utf-8"))
    assert suite["members"]["optional"] == ["com.example.acme.extra"]
    assert "com.example.acme.extra" not in suite["members"]["required"]
    assert "members.optional" in output
    report = run_command({"operation": "suite-doctor", "suite_root": str(root)})
    assert report["ok"] is True and report["optional"] == ["com.example.acme.extra"]
    with pytest.raises(CommandError, match="--suite"):
        call_command("skeleton_startapp", "loose", app_id="com.example.loose", publisher="p1", optional=True)


def test_startsuite_declares_optional_apps(tmp_path):
    stdout = io.StringIO()
    call_command(
        "skeleton_startsuite",
        "acme",
        "--app=acme_sales",
        "--optional-app=acme_reports",
        directory=str(tmp_path),
        stdout=stdout,
        **SUITE,
    )
    suite = json.loads((tmp_path / "acme" / "suite.json").read_text(encoding="utf-8"))
    assert suite["members"] == {
        "required": ["com.example.acme.acme-sales"],
        "optional": ["com.example.acme.acme-reports"],
    }
    assert run_command({"operation": "suite-doctor", "suite_root": str(tmp_path / "acme")})["ok"] is True


def test_startapp_refuses_to_join_a_suite_without_writing(tmp_path, subtests):
    startsuite(tmp_path)
    root = tmp_path / "acme"
    suite_before = (root / "suite.json").read_bytes()
    before = generated(root)
    cases = {
        "member already": {"app_id": "com.example.acme.acme-sales"},
        "label already": {"label": "acme_sales", "package_name": "acme_sales_two"},
        "existing directory": {"label": "acme_stock_x", "package_name": "acme_stock"},
        "suite id": {"app_id": "com.example.acme"},
        "other publisher": {"publisher": "other-publisher"},
        "with standalone": {"standalone": True},
        "with directory": {"directory": str(tmp_path)},
    }
    for name, options in cases.items():
        with subtests.test(name), pytest.raises(CommandError):
            startapp(root, **options)
        assert (root / "suite.json").read_bytes() == suite_before
        assert generated(root) == before
    manifest = root / "acme_stock" / "manifest.json"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"0.1.0"', '"0.2.0"', 1), encoding="utf-8")
    with pytest.raises(CommandError, match="other than the suite"):
        startapp(root)
    assert not (root / "acme_extra").exists()
    with pytest.raises(CommandError):
        startapp(tmp_path / "missing")
