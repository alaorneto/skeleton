"""Help articles shipped by apps (#1278): the package format, the manifest field, doctor and build."""

import json
import os
import subprocess
import sys

import pytest

from skeleton.system.packages import PackageError, canonical_json, doctor, manifest_template, validate_manifest
from skeleton.system.packaging.help_articles import HELP_CORE_MINIMUM, HelpPackageError, read_help_directory

APP_ID = "org.test.demo"
INDEX = {
    "categories": [{"id": "primeiros-passos", "label": "Primeiros passos", "order": 10}],
    "articles": [
        {
            "slug": "visao-geral",
            "title": "Visão geral",
            "category": "primeiros-passos",
            "file": "visao-geral.md",
            "summary": "O que a app faz.",
            "keywords": ["início", "tour"],
            "audience": "member",
            "routes": ["project_demo:home"],
            "order": 1,
        }
    ],
}
BODY = "# Visão geral\n\nTexto com **ênfase** e [um link](https://example.test/).\n\n## Detalhes\n\nMais.\n"


def write(directory, index=None, files=None):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "index.json").write_text(json.dumps(INDEX if index is None else index), encoding="utf-8")
    for name, text in ({"visao-geral.md": BODY} if files is None else files).items():
        (directory / name).write_text(text, encoding="utf-8")
    return directory


def article(**changes):
    return {**INDEX["articles"][0], **changes}


def test_a_valid_directory_reads_categories_and_articles(tmp_path):
    package = read_help_directory(write(tmp_path / "help"))
    assert [category.id for category in package.categories] == ["primeiros-passos"]
    entry = package.articles[0]
    assert (entry.slug, entry.title, entry.audience, entry.routes) == (
        "visao-geral",
        "Visão geral",
        "member",
        ("project_demo:home",),
    )
    assert entry.keywords == ("início", "tour") and entry.body == BODY


def test_refusals(tmp_path, subtests):
    cases = [
        ("no index", None, {}, "missing_file"),
        ("unknown key", {**INDEX, "html": "<b>"}, None, "unknown_key"),
        ("article key", {**INDEX, "articles": [article(script="x")]}, None, "unknown_key"),
        ("category", {**INDEX, "articles": [article(category="outra")]}, None, "invalid_value"),
        ("slug", {**INDEX, "articles": [article(slug="Visão")]}, None, "invalid_value"),
        ("audience", {**INDEX, "articles": [article(audience="everyone")]}, None, "invalid_value"),
        ("route is an address", {**INDEX, "articles": [article(routes=["https://evil.test/"])]}, None, "invalid_value"),
        ("file outside", {**INDEX, "articles": [article(file="../fora.md")]}, None, "invalid_value"),
        ("missing file", None, {"outro.md": BODY}, "missing_file"),
        ("extra file", None, {"visao-geral.md": BODY, "script.js": "x"}, "unexpected_file"),
        ("control", None, {"visao-geral.md": "a\x00b"}, "invalid_markdown"),
        ("too long", None, {"visao-geral.md": "a" * 100_001}, "invalid_markdown"),
    ]
    for case, index, files, code in cases:
        with subtests.test(case=case):
            directory = tmp_path / case.replace(" ", "-")
            if case == "no index":
                directory.mkdir()
            else:
                write(directory, index, files)
            with pytest.raises(HelpPackageError) as raised:
                read_help_directory(directory)
            assert raised.value.code == code


def test_the_reader_needs_no_django_settings(tmp_path):
    directory = write(tmp_path / "help")
    code = (
        "import sys; from skeleton.system.packaging.help_articles import read_help_directory;"
        "print(read_help_directory(sys.argv[1]).articles[0].title)"
    )
    environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    result = subprocess.run(
        [sys.executable, "-c", code, str(directory)], capture_output=True, text=True, env=environment, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Visão geral"


@pytest.fixture
def manifest():
    value = manifest_template(
        app_id=APP_ID,
        app_label="project_demo",
        package_name="package_demo",
        publisher="test-publisher",
        app_config_class="DemoConfig",
        service_classes=["DemoService"],
    )
    value["compatibility"]["skeleton"] = f">={HELP_CORE_MINIMUM},<1.0.0"
    return value


def declared(value, help_value):
    value = json.loads(canonical_json(value))
    value["runtime"]["help"] = help_value
    return value


def validated(value):
    return validate_manifest(json.loads(canonical_json(value)))


def test_manifest_declaration_and_refusals(manifest, subtests):
    assert validated(declared(manifest, {"root": "help"}))["runtime"]["help"] == {"root": "help"}
    cases = [
        ("not an object", "help", "exactly the key root"),
        ("extra key", {"root": "help", "files": []}, "exactly the key root"),
        ("absolute", {"root": "/etc"}, "relative path"),
        ("parent", {"root": "../fora"}, "relative path"),
        ("role directory", {"root": "docs/help"}, "cannot live"),
    ]
    for case, value, message in cases:
        with subtests.test(case=case):
            with pytest.raises(PackageError, match=message):
                validated(declared(manifest, value))
    with subtests.test(case="floor"):
        low = declared(manifest, {"root": "help"})
        low["compatibility"]["skeleton"] = ">=0.24.0,<1.0.0"
        with pytest.raises(PackageError, match=f"runtime.help requires a core minimum of {HELP_CORE_MINIMUM}"):
            validated(low)


def test_a_first_party_app_has_the_help_of_its_core():
    """A bundled app ships at the core's own version (#1284): the floor guards only separate apps."""
    from pathlib import Path

    import skeleton

    path = Path(skeleton.__file__).parent / "contrib/helpcenter/manifest.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    assert value["kind"] == "bundled_app" and value["runtime"]["help"] == {"root": "help"}
    assert validated(value)["runtime"]["help"] == {"root": "help"}


def source(tmp_path, manifest, index=None, files=None):
    root = tmp_path / "source"
    (root / "docs").mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "apps.py").write_text(
        "from django.apps import AppConfig\nclass DemoConfig(AppConfig):\n"
        '    name = __package__\n    label = "project_demo"\n'
    )
    (root / "service_api.py").write_text("class DemoService:\n    pass\n")
    (root / "docs/spec.md").write_text("## Contract\nX.\n## Acceptance\nX.\n")
    (root / "docs/adr.md").write_text("## Context\nX.\n## Decision\nX.\n## Consequences\nX.\n")
    (root / "docs/service-api.md").write_text(
        "## Serviços\nX.\n## DTOs\nX.\n## Histórico de versões\nX.\n", encoding="utf-8"
    )
    write(root / "help", index, files)
    (root / "manifest.json").write_bytes(canonical_json(declared(manifest, {"root": "help"})))
    return root


def help_codes(result):
    return [problem["help_code"] for problem in result["problems"] if problem["code"] == "help_invalid"]


def test_doctor_reports_the_help_problem(tmp_path, manifest, subtests):
    with subtests.test(case="valid"):
        assert help_codes(doctor(source(tmp_path / "ok", manifest))) == []
    with subtests.test(case="unknown key"):
        assert help_codes(doctor(source(tmp_path / "key", manifest, {**INDEX, "x": 1}))) == ["unknown_key"]


@pytest.mark.posix
def test_build_refuses_invalid_help_and_packs_a_valid_one(tmp_path, manifest):
    from skeleton.system.packages import build_package, initialize_keys, validate_package

    private, public = initialize_keys(tmp_path / "private.pem", tmp_path / "public.pem")
    root = source(tmp_path / "good", manifest)
    package = build_package(root, root / "manifest.json", tmp_path / "good.skapp", private)
    members = validate_package(package, {"test-publisher": public}).manifest["files"]
    assert any(item["path"].endswith("help/visao-geral.md") for item in members)
    bad = source(tmp_path / "bad", manifest, files={"visao-geral.md": BODY, "x.html": "<b>"})
    with pytest.raises(PackageError, match="Help articles are invalid"):
        build_package(bad, bad / "manifest.json", tmp_path / "bad.skapp", private)
