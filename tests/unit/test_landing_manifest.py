"""Landing pages in the manifest of an app (#1471): declaration, core floor, doctor and build."""

import json
import os
import subprocess
import sys

import pytest

from skeleton.system.packages import PackageError, canonical_json, doctor, manifest_template, validate_manifest
from tests.landing_support import files, write_directory
from tests.landing_support import manifest as landing_manifest

APP_ID = "org.test.demo"
RANGE = {"skeleton": ">=0.40.0"}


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
    value["compatibility"]["skeleton"] = ">=0.40.0,<1.0.0"
    return value


def pages(value, entries):
    value = json.loads(canonical_json(value))
    value["runtime"]["landing_pages"] = entries
    return value


def validated(value):
    return validate_manifest(json.loads(canonical_json(value)))


def test_a_valid_declaration_and_the_refusals(manifest, subtests):
    entry = {"slug": "aurora", "path": "landings/aurora"}
    assert validated(pages(manifest, [entry]))["runtime"]["landing_pages"] == [entry]
    cases = [
        ("empty", [], "1 to 4"),
        ("five", [{"slug": f"p{i}", "path": f"landings/p{i}"} for i in range(5)], "1 to 4"),
        ("bad slug", [{"slug": "Aurora", "path": "landings/a"}], "unique slugs"),
        ("extra key", [{**entry, "x": 1}], "x|key|field"),
        ("unsafe path", [{"slug": "a", "path": "../fora"}], "Unsafe"),
        ("role directory", [{"slug": "a", "path": "static/pagina"}], "cannot live"),
        ("nested", [entry, {"slug": "b", "path": "landings/aurora/b"}], "never nested"),
    ]
    for case, entries, message in cases:
        with subtests.test(case=case), pytest.raises(PackageError, match=message):
            validated(pages(manifest, entries))
    with subtests.test(case="floor"):
        low = pages(manifest, [entry])
        low["compatibility"]["skeleton"] = ">=0.39.0,<1.0.0"
        with pytest.raises(PackageError, match="landing_pages requires a core minimum of 0.40.0"):
            validated(low)


def source(root, manifest, content=None, **changes):
    values = {"id": f"{APP_ID}.landing.aurora", "compatibility": RANGE, **changes}
    write_directory(root / "landings" / "aurora", content or files(manifest_value=landing_manifest(**values)))
    value = pages(manifest, [{"slug": "aurora", "path": "landings/aurora"}])
    (root / "manifest.json").write_bytes(canonical_json(value))
    return root


def test_the_doctor_names_each_problem(tmp_path, manifest, subtests):
    good = landing_manifest(id=f"{APP_ID}.landing.aurora", compatibility=RANGE)
    cases = {
        "valid": ({}, []),
        "inline handler": (
            {
                "content": files(
                    manifest_value=good, page=files()["index.html"].decode().replace("<h1>", '<h1 onclick="x()">')
                )
            },
            ["inline_handler"],
        ),
        "id": ({"id": "org.other.landing.aurora"}, ["landing_id"]),
        "range": ({"compatibility": {"skeleton": ">=0.50.0"}}, ["landing_compatibility"]),
    }
    for index, (case, (changes, codes)) in enumerate(cases.items()):
        with subtests.test(case=case):
            result = doctor(source(tmp_path / str(index), manifest, **changes))
            found = [item for item in result["problems"] if item["code"] == "landing_page_invalid"]
            assert [item["landing_code"] for item in found] == codes


def test_the_checks_of_the_build_need_no_django(tmp_path, manifest):
    root = source(tmp_path, manifest)
    environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    code = (
        "import json, sys; from skeleton.system.packaging.landing_pages import landing_page_problems; "
        f"m = json.load(open({str(root / 'manifest.json')!r}, encoding='utf-8')); "
        f"print(landing_page_problems({str(root)!r}, m), 'django' in sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=environment, check=True)
    assert result.stdout.strip() == "[] False"
