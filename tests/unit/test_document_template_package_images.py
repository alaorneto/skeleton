"""Images in the texts of document templates shipped by apps (#1393): format, citations, floor, build, doctor."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest

from skeleton.system.packages import PackageError, canonical_json, doctor
from skeleton.system.packaging.document_templates import (
    DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM,
    DocumentTemplateError,
    model_image_citations,
    read_template_directory,
)
from tests.unit.test_document_template_package import VALID, declared, manifest, source  # noqa: F401

pytest.importorskip("PIL")


def image(fmt="PNG", size=(30, 10), **save):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, format=fmt, **save)
    return buffer.getvalue()


CITED = {**VALID, "footer_markdown": "![Selo](model-image:selo) Página {pagina}"}


def model(directory, data=CITED, images=None, **extra):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "document-template.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    folder = directory / "images"
    folder.mkdir()
    for name, content in (images if images is not None else {"selo.png": image()}).items():
        (folder / name).write_bytes(content)
    for name, content in extra.items():
        (directory / name).write_bytes(content)
    return directory


def test_a_model_with_cited_images_reads_their_names_types_and_digests(tmp_path):
    import hashlib

    jpeg, webp = image("JPEG"), image("WEBP", lossless=True)
    data = {**CITED, "body_markdown": "![a](model-image:assinatura)\n\n![b](model-image:marca-2)"}
    package = read_template_directory(
        model(tmp_path / "laudo", data, {"selo.png": image(), "assinatura.jpg": jpeg, "marca-2.webp": webp})
    )
    assert package.text_images["assinatura"] == (
        "images/assinatura.jpg",
        "image/jpeg",
        len(jpeg),
        hashlib.sha256(jpeg).hexdigest(),
    )
    assert package.text_images["marca-2"][1] == "image/webp"
    assert sorted(package.text_images) == ["assinatura", "marca-2", "selo"]
    assert package.unused_images == ()
    assert model_image_citations(data["body_markdown"]) == ["assinatura", "marca-2"]


def test_refusals(tmp_path, subtests):
    big = image("PNG", (1800, 1800), compress_level=0)
    assert len(big) > 2 * 1024 * 1024
    cases = [
        ("unknown citation", {**CITED, "body_markdown": "![x](model-image:outra)"}, None, "unknown_image"),
        ("bad name in citation", {**CITED, "body_markdown": "![x](model-image:../selo)"}, None, "unknown_image"),
        ("svg", CITED, {"selo.png": image(), "x.svg": b"<svg/>"}, "unexpected_file"),
        ("gif", CITED, {"selo.png": image(), "x.gif": image("GIF")}, "unexpected_file"),
        ("disguised", CITED, {"selo.png": image("JPEG")}, "invalid_image"),
        ("name", CITED, {"selo.png": image(), "Selo_2.png": image()}, "unexpected_file"),
        ("too large", CITED, {"selo.png": big}, "too_large"),
        ("too many", CITED, {f"i{n}.png": image(size=(n + 1, 1)) for n in range(17)}, "too_large"),
        ("metadata", CITED, {"selo.png": image(), "foto.jpg": image("JPEG", exif=_exif())}, "image_metadata"),
        ("same name", CITED, {"selo.png": image(), "selo.jpg": image("JPEG")}, "unexpected_file"),
    ]
    for index, (case, data, images, code) in enumerate(cases):
        with subtests.test(case=case):
            with pytest.raises(DocumentTemplateError) as error:
                read_template_directory(model(tmp_path / str(index), data, images))
            assert error.value.code == code
    with subtests.test(case="eight megabytes in all"):
        noisy = [_noise(1_900_000, seed) for seed in range(5)]
        directory = model(
            tmp_path / "total", CITED, {"selo.png": noisy[0], **{f"n{i}.png": noisy[i] for i in range(1, 5)}}
        )
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(directory)
        assert error.value.code == "too_large" and error.value.path == "images"
    with subtests.test(case="subdirectory"):
        directory = model(tmp_path / "sub", CITED)
        (directory / "images" / "mais").mkdir()
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(directory)
        assert error.value.code == "unexpected_file"


@pytest.mark.posix
def test_symbolic_links_are_refused(tmp_path, subtests):
    outside = tmp_path / "fora.png"
    outside.write_bytes(image())
    with subtests.test(case="image"):
        directory = model(tmp_path / "a", CITED, {})
        (directory / "images" / "selo.png").symlink_to(outside)
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(directory)
        assert error.value.code == "unexpected_file"
    with subtests.test(case="directory"):
        target = tmp_path / "pasta"
        target.mkdir()
        (target / "selo.png").write_bytes(image())
        directory = tmp_path / "b"
        directory.mkdir()
        (directory / "document-template.json").write_text(json.dumps(CITED), encoding="utf-8")
        (directory / "images").symlink_to(target, target_is_directory=True)
        with pytest.raises(DocumentTemplateError) as error:
            read_template_directory(directory)
        assert error.value.code == "unexpected_file"


def test_the_reader_needs_no_django_settings(tmp_path):
    directory = model(tmp_path / "laudo")
    code = (
        "import sys; from skeleton.system.packaging.document_templates import read_template_directory;"
        "print(sorted(read_template_directory(sys.argv[1]).text_images))"
    )
    environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
    result = subprocess.run(
        [sys.executable, "-c", code, str(directory)], capture_output=True, text=True, env=environment, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['selo']"


def _source(tmp_path, base, data=CITED, images=None, floor=f">={DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM},<1.0.0"):
    value = json.loads(canonical_json(base))
    value["compatibility"]["skeleton"] = floor
    root = source(tmp_path, value, data)
    folder = root / "document_templates" / "recibo" / "images"
    folder.mkdir()
    for name, content in (images if images is not None else {"selo.png": image()}).items():
        (folder / name).write_bytes(content)
    return root


def codes(result, kind="document_template_invalid"):
    return [
        (problem["template_code"], problem.get("path"), problem.get("severity", "error"))
        for problem in result["problems"]
        if problem["code"] == kind
    ]


def test_doctor_reports_errors_the_floor_and_unused_images(tmp_path, manifest):  # noqa: F811
    assert codes(doctor(_source(tmp_path / "ok", manifest))) == []
    low = _source(tmp_path / "low", manifest, floor=">=0.22.0,<1.0.0")
    assert codes(doctor(low)) == [("core_minimum", "images", "error")]
    missing = _source(tmp_path / "missing", manifest, {**CITED, "body_markdown": "![x](model-image:outra)"})
    assert codes(doctor(missing)) == [("unknown_image", "document-template.json", "error")]
    unused = doctor(_source(tmp_path / "unused", manifest, images={"selo.png": image(), "sobra.png": image()}))
    assert codes(unused) == []
    assert codes(unused, "document_template_warning") == [("unused_image", "images/sobra.png", "warning")]
    assert unused["ok"] is True


@pytest.mark.posix
def test_build_packs_the_images_and_refuses_a_low_floor(tmp_path, manifest):  # noqa: F811
    from skeleton.system.packages import build_package, initialize_keys, validate_package

    private, public = initialize_keys(tmp_path / "private.pem", tmp_path / "public.pem")
    root = _source(tmp_path / "good", manifest)
    package = build_package(root, root / "manifest.json", tmp_path / "good.skapp", private)
    members = validate_package(package, {"test-publisher": public}).manifest["files"]
    assert any(item["path"].endswith("document_templates/recibo/images/selo.png") for item in members)
    low = _source(tmp_path / "low", manifest, floor=">=0.22.0,<1.0.0")
    with pytest.raises(PackageError, match="core_minimum"):
        build_package(low, low / "manifest.json", tmp_path / "low.skapp", private)
    svg = _source(tmp_path / "svg", manifest, images={"selo.png": image(), "selo.svg": b"<svg/>"})
    with pytest.raises(PackageError, match=r"unexpected_file: images/selo.svg"):
        build_package(svg, svg / "manifest.json", tmp_path / "svg.skapp", private)


def _exif():
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = "Camera"  # Make
    return exif.tobytes()


def _noise(size, seed):
    """A PNG of about ``size`` bytes that does not compress (random pixels)."""
    import random

    from PIL import Image

    side = int((size / 3) ** 0.5)
    generator = random.Random(seed)
    data = bytes(generator.getrandbits(8) for _ in range(side * side * 3))
    buffer = io.BytesIO()
    Image.frombytes("RGB", (side, side), data).save(buffer, format="PNG", compress_level=0)
    return buffer.getvalue()
