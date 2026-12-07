"""Document templates shipped by apps (#1189): the package format, the manifest field and the doctor."""

import json
import os
import subprocess
import sys

import pytest

from skeleton.system.packages import PackageError, canonical_json, doctor, manifest_template, validate_manifest
from skeleton.system.packaging.document_templates import (
    BODY_FIXED,
    PAGE,
    DocumentTemplateError,
    placeholder_names,
    read_template_directory,
)

APP_ID = "org.test.demo"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
VALID = {
    "name": "Recibo",
    "description": "Recibo simples",
    "page_size": "A5",
    "orientation": "landscape",
    "margin_top_mm": 15,
    "page_number_format": "{pagina}/{paginas}",
    "header_markdown": "**{organizacao}** {{ marca }}",
    "footer_markdown": "Página {pagina}",
    "body_markdown": "Recebemos de {cliente} o valor de {valor}.",
}


def write(directory, data=None, **extra):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "document-template.json").write_text(
        json.dumps(VALID if data is None else data, ensure_ascii=False), encoding="utf-8"
    )
    for name, content in extra.items():
        (directory / name.replace("_", ".", 1)).write_bytes(content)
    return directory


def test_the_fixed_placeholders_are_the_core_ones():
    from skeleton.documents import fields

    assert (BODY_FIXED, PAGE) == (fields.BODY_FIXED, fields.PAGE)


def test_a_valid_directory_reads_page_texts_and_images(tmp_path):
    package = read_template_directory(write(tmp_path / "recibo", logo_png=PNG, letterhead_jpg=JPEG))
    assert package.name == "Recibo" and package.page["page_size"] == "A5" and package.page["margin_top_mm"] == 15
    assert package.page["margin_left_mm"] == 20  # The default of PageSpec for what is left out.
    assert package.images == {"logo": ("logo.png", "image/png"), "letterhead": ("letterhead.jpg", "image/jpeg")}
    assert package.body_markdown.startswith("Recebemos")


def test_placeholder_grammar():
    assert placeholder_names("{a} {{x}} {b_1}") == {"a", "b_1"}
    for text in ("{ a }", "{A}", "{a", "a}", "{a.b}", "{a!r}"):
        with pytest.raises(ValueError):
            placeholder_names(text)


def test_refusals(tmp_path, subtests):
    cases = [
        ("unknown key", {**VALID, "css": "body{}"}, {}, "unknown_key"),
        ("no name", {**VALID, "name": " "}, {}, "invalid_value"),
        ("paper", {**VALID, "page_size": "A3"}, {}, "invalid_value"),
        ("margin", {**VALID, "margin_top_mm": 99}, {}, "invalid_value"),
        ("margin as text", {**VALID, "margin_top_mm": "15"}, {}, "invalid_value"),
        ("header field", {**VALID, "header_markdown": "{cliente}"}, {}, "invalid_placeholder"),
        ("page format", {**VALID, "page_number_format": "{titulo}"}, {}, "invalid_placeholder"),
        ("body grammar", {**VALID, "body_markdown": "Oi { nome }"}, {}, "invalid_placeholder"),
        ("control", {**VALID, "body_markdown": "a\x00b"}, {}, "invalid_value"),
        ("extra file", VALID, {"script_py": b"print(1)"}, "unexpected_file"),
        ("svg logo", VALID, {"logo_svg": b"<svg/>"}, "unexpected_file"),
        ("disguised", VALID, {"logo_png": JPEG}, "invalid_image"),
        ("two logos", VALID, {"logo_png": PNG, "logo_jpg": JPEG}, "unexpected_file"),
        ("array", [1], {}, "invalid_json"),
    ]
    for index, (case, data, extra, code) in enumerate(cases):
        with subtests.test(case=case):
            with pytest.raises(DocumentTemplateError) as error:
                read_template_directory(write(tmp_path / str(index), data, **extra))
            assert error.value.code == code
    with subtests.test(case="invalid json"):
        directory = tmp_path / "json"
        directory.mkdir()
        (directory / "document-template.json").write_text("{", encoding="utf-8")
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(directory)
        assert error.value.code == "invalid_json"
    with subtests.test(case="missing"):
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(tmp_path / "nothing")
        assert error.value.code == "missing_file"


def test_the_reader_needs_no_django_settings(tmp_path):
    directory = write(tmp_path / "recibo", logo_png=PNG)
    code = (
        "import sys; from skeleton.system.packaging.document_templates import read_template_directory;"
        "print(read_template_directory(sys.argv[1]).name)"
    )
    environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    result = subprocess.run(
        [sys.executable, "-c", code, str(directory)], capture_output=True, text=True, env=environment, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Recibo"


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
    value["compatibility"]["skeleton"] = ">=0.22.0,<1.0.0"
    return value


def declared(value, entries):
    value = json.loads(canonical_json(value))
    value["runtime"]["document_templates"] = entries
    return value


def validated(value):
    return validate_manifest(json.loads(canonical_json(value)))


def test_manifest_declaration_and_refusals(manifest, subtests):
    value = declared(manifest, [{"slug": "recibo", "path": "document_templates/recibo"}])
    assert validated(value)["runtime"]["document_templates"] == [
        {"slug": "recibo", "path": "document_templates/recibo"}
    ]
    cases = [
        ("empty", [], "1 to 8"),
        ("nine", [{"slug": f"t{i}", "path": f"d/t{i}"} for i in range(9)], "1 to 8"),
        ("bad slug", [{"slug": "Recibo", "path": "d/a"}], "unique slugs"),
        ("repeated", [{"slug": "a", "path": "d/a"}, {"slug": "a", "path": "d/b"}], "unique slugs"),
        ("unsafe", [{"slug": "a", "path": "../fora"}], "Unsafe"),
        ("role directory", [{"slug": "a", "path": "templates/a"}], "cannot live"),
        ("nested", [{"slug": "a", "path": "d/a"}, {"slug": "b", "path": "d/a/b"}], "never nested"),
    ]
    for case, entries, message in cases:
        with subtests.test(case=case):
            with pytest.raises(PackageError, match=message):
                validated(declared(manifest, entries))
    with subtests.test(case="floor"):
        low = declared(manifest, [{"slug": "a", "path": "d/a"}])
        low["compatibility"]["skeleton"] = ">=0.21.0,<1.0.0"
        with pytest.raises(PackageError, match="document_templates requires a core minimum of 0.22.0"):
            validated(low)


def source(tmp_path, manifest, data=None, **images):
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
    write(root / "document_templates" / "recibo", data, **images)
    value = declared(manifest, [{"slug": "recibo", "path": "document_templates/recibo"}])
    (root / "manifest.json").write_bytes(canonical_json(value))
    return root


def template_codes(result):
    return [
        (problem["template"], problem["template_code"])
        for problem in result["problems"]
        if problem["code"] == "document_template_invalid"
    ]


def test_doctor_reports_each_template_problem(tmp_path, manifest, subtests):
    with subtests.test(case="valid"):
        assert template_codes(doctor(source(tmp_path / "ok", manifest, logo_png=PNG))) == []
    with subtests.test(case="unknown key"):
        root = source(tmp_path / "key", manifest, {**VALID, "html": "<b>"})
        assert template_codes(doctor(root)) == [("recibo", "unknown_key")]
    with subtests.test(case="disguised image"):
        root = source(tmp_path / "img", manifest, logo_png=b"GIF89a")
        assert template_codes(doctor(root)) == [("recibo", "invalid_image")]


@pytest.mark.posix
def test_build_refuses_an_invalid_template_and_packs_a_valid_one(tmp_path, manifest):
    from skeleton.system.packages import build_package, initialize_keys, validate_package

    private, public = initialize_keys(tmp_path / "private.pem", tmp_path / "public.pem")
    root = source(tmp_path / "good", manifest, logo_png=PNG)
    package = build_package(root, root / "manifest.json", tmp_path / "good.skapp", private)
    members = validate_package(package, {"test-publisher": public}).manifest["files"]
    assert any(item["path"].endswith("document_templates/recibo/document-template.json") for item in members)
    bad = source(tmp_path / "bad", manifest, {**VALID, "page_size": "A0"})
    with pytest.raises(PackageError, match="Document template recibo is invalid"):
        build_package(bad, bad / "manifest.json", tmp_path / "bad.skapp", private)
