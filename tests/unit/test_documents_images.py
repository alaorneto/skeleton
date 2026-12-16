"""Images of the body in the PDF of a document (#1391): listed without a database, drawn only from memory."""

from __future__ import annotations

import io
import re
import uuid

import pytest

from skeleton.documents import rendering
from skeleton.documents.fields import expand_markdown
from skeleton.documents.rendering import Asset, PageSpec, RenderError, document_images, render_pdf
from skeleton.system.registry import DocumentPolicy
from skeleton.testing.documents import pdf_engine_double
from tests.documents_support import make_png, page_images, read_pdf

FIXED = {"organizacao": "Acme", "titulo": "Laudo", "numero": "1", "data": "16/12/2026"}
ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")


def src(image=None):
    return f"/o/{ORG}/images/{image or uuid.uuid4()}/"


def render(body, *, images=None, values=None, **kwargs):
    return render_pdf(
        PageSpec(), title="Laudo", body_markdown=body, values={**FIXED, **(values or {})}, images=images, **kwargs
    )


def test_document_images_lists_each_cited_image_once_in_order():
    first, second = src(), src()
    body = (
        f"![Raio X]({first})\n\nTexto {{titulo}}.\n\n![Outra]({second}) e ![de novo]({first})"
        "\n\n![Fora](https://exemplo.test/a.png)"
    )
    assert document_images(body, FIXED) == (first, second)


def test_the_header_and_the_footer_add_the_images_of_the_template():
    template = f"/o/{ORG}/documents/images/{uuid.uuid4()}/"
    record = src()
    found = document_images(
        f"![a]({record})\n\n![b]({template})",
        FIXED,
        header_markdown=f"![c]({template}) {{pagina}}",
        footer_markdown=f"![d]({template})",
    )
    assert found == (record, template)


def test_a_value_never_adds_an_image():
    image = src()
    assert document_images("Campo: {descricao}", {**FIXED, "descricao": f"![x]({image})"}) == ()


def test_document_images_reports_a_wrong_text_with_a_code():
    with pytest.raises(RenderError) as caught:
        document_images("{desconhecido}", FIXED)
    assert caught.value.code == "unknown_placeholder"


def test_each_image_becomes_an_asset_of_memory_in_the_html():
    first, second = src(), src()
    images = {first: Asset(make_png(), "image/png"), second: Asset(make_png(), "image/jpeg")}
    with pdf_engine_double() as engine:
        render(f"![Raio <X>]({first})\n\n![Outra]({second})\n\n![Repetida]({first})", images=images)
    html = engine.rendered[0]
    assert re.findall(r'src="([^"]+)"', html) == ["skeleton-asset:image-1", "skeleton-asset:image-2"] + [
        "skeleton-asset:image-1"
    ]
    assert 'alt="Raio &lt;X&gt;"' in html
    assert "/images/" not in html
    assert "main img { max-width: 100%; height: auto; break-inside: avoid;" in html


def test_a_cited_image_without_bytes_fails_and_never_prints_without_it():
    with pdf_engine_double() as engine, pytest.raises(RenderError) as caught:
        render(f"![Raio X]({src()})", images={})
    assert caught.value.code == "image_unavailable"
    assert engine.rendered == []


@pytest.mark.parametrize("address", ["file:///etc/passwd", "https://exemplo.test/a.png", "data:image/png;base64,AA=="])
def test_an_image_outside_the_route_stays_text(address):
    with pdf_engine_double() as engine:
        render(f"![Fora]({address})", images={address: Asset(make_png(), "image/png")})
    html = engine.rendered[0]
    assert "<img" not in html.split("<main>", 1)[1]
    assert "Fora" in html


def test_images_of_other_types_are_refused():
    image = src()
    with pytest.raises(RenderError) as caught:
        render(f"![x]({image})", images={image: Asset(b"<svg/>", "image/svg+xml")})
    assert caught.value.code == "invalid_spec"


def test_webp_needs_an_engine_that_reads_it(monkeypatch):
    image = src()
    monkeypatch.setattr(rendering.engine, "reads_webp", lambda: False)
    with pdf_engine_double(), pytest.raises(RenderError) as caught:
        render(f"![x]({image})", images={image: Asset(b"RIFF", "image/webp")})
    assert caught.value.code == "renderer_unavailable"


# ----------------------------------------------------------------- formatted text fields of the policy


def test_a_markdown_field_alone_on_a_line_comes_in_as_blocks():
    text = "Laudo de {paciente}:\n{descricao}\nFim. {descricao}"
    values = {"descricao": "# Achados\n\n- **um** {x}\n- dois", "paciente": "Ana"}
    expanded = expand_markdown(text, values, ("descricao",))
    assert expanded == "Laudo de {paciente}:\n\n# Achados\n\n- **um** {{x}}\n- dois\n\nFim. {descricao}"


def test_only_a_line_that_is_exactly_the_placeholder_expands():
    values = {"descricao": "**forte**"}
    for text in (" {descricao}", "{descricao} ", "> {descricao}", "- {descricao}", "{{descricao}}"):
        assert expand_markdown(text, values, ("descricao",)) == text
    assert expand_markdown("{descricao}", values, ()) == "{descricao}"
    assert expand_markdown("a\n{descricao}\nb", {"descricao": ""}, ("descricao",)) == "a\nb"


def test_the_expanded_markdown_drops_page_marks_and_control_characters():
    from skeleton.documents.fields import PAGE_MARK

    expanded = expand_markdown("{d}", {"d": f"a{PAGE_MARK}\x07b\r\nc"}, ("d",))
    assert expanded == "\nab\nc\n"


def test_the_policy_names_markdown_fields_among_its_fields():
    policy = DocumentPolicy(fields=("descricao", "codigo"), markdown_fields=["descricao"])
    assert policy.markdown_fields == ("descricao",)
    with pytest.raises(ValueError):
        DocumentPolicy(fields=("codigo",), markdown_fields=("descricao",))
    with pytest.raises(TypeError):
        DocumentPolicy(fields=("descricao",), markdown_fields="descricao")


# ----------------------------------------------------------------- the PDF engine itself


def _image(fmt: str, size=(40, 30), **save) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, fmt, **save)
    return buffer.getvalue()


def _animated_gif() -> bytes:
    from PIL import Image

    frames = [Image.new("RGB", (20, 20), color) for color in ((255, 0, 0), (0, 0, 255))]
    buffer = io.BytesIO()
    frames[0].save(buffer, "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
    return buffer.getvalue()


def _drawn_widths(reader, index: int) -> list[float]:
    """The width in CSS pixels of each image page ``index`` draws (the scale of the ``cm`` before ``Do``).

    WeasyPrint draws the page in CSS pixels (96 per inch) under a scale of 0.75 to points.
    """
    content = reader.pages[index].get_contents().get_data().decode("latin-1")
    return [float(match) for match in re.findall(r"([\d.]+) 0 0 -?[\d.]+ -?[\d.]+ -?[\d.]+ cm\s*/\S+ Do", content)]


@pytest.mark.needs_pdf_engine
@pytest.mark.parametrize(
    ("fmt", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp"), ("GIF", "image/gif")],
)
def test_the_engine_prints_each_format(fmt, content_type):
    pytest.importorskip("PIL")
    image = src()
    data = _animated_gif() if fmt == "GIF" else _image(fmt)
    reader = read_pdf(
        render(f"Antes\n\n![Figura]({image})\n\nDepois", images={image: Asset(data, content_type)}).content
    )
    assert page_images(reader, 0) == 1


@pytest.mark.needs_pdf_engine
def test_a_jpeg_goes_into_the_pdf_byte_for_byte():
    pytest.importorskip("PIL")
    image = src()
    data = _image("JPEG", (64, 48), quality=90)
    content = render(f"![Foto]({image})", images={image: Asset(data, "image/jpeg")}).content
    assert data in content


@pytest.mark.needs_pdf_engine
def test_a_wide_image_takes_at_most_the_width_of_the_page():
    pytest.importorskip("PIL")
    image = src()
    spec = PageSpec()
    reader = read_pdf(
        render_pdf(
            spec,
            title="Laudo",
            body_markdown=f"![Panorama]({image})",
            values=FIXED,
            images={image: Asset(_image("PNG", (4000, 500)), "image/png")},
        ).content
    )
    width_mm = 210 - spec.margin_left_mm - spec.margin_right_mm
    (drawn,) = _drawn_widths(reader, 0)
    assert drawn == pytest.approx(width_mm / 25.4 * 96, rel=0.01)


@pytest.mark.needs_pdf_engine
def test_the_fetcher_only_ever_sees_the_assets_of_the_document(monkeypatch):
    pytest.importorskip("PIL")
    calls = []
    original = rendering._AssetFetcher.__call__

    def spy(self, url):
        calls.append(url)
        return original(self, url)

    monkeypatch.setattr(rendering._AssetFetcher, "__call__", spy)
    image = src()
    body = f"![a]({image})\n\n![b](file:///etc/passwd)\n\n![c](https://exemplo.test/x.png)\n\n![d](data:image/png;base64,AA==)"
    render(body, images={image: Asset(make_png(), "image/png")})
    assert calls == ["skeleton-asset:image-1"]


@pytest.mark.needs_pdf_engine
def test_a_footer_image_prints_on_every_page_at_most_as_tall_as_the_logo():
    pytest.importorskip("PIL")
    image = f"/o/{ORG}/documents/images/{uuid.uuid4()}/"
    spec = PageSpec(logo_height_mm=10)
    body = "\n\n".join(f"Parágrafo {index}. " + "texto de exemplo " * 40 for index in range(40))
    reader = read_pdf(
        render_pdf(
            spec,
            title="Laudo",
            body_markdown=body,
            footer_markdown=f"![Selo]({image})",
            values=FIXED,
            images={image: Asset(_image("PNG", (300, 600)), "image/png")},
        ).content
    )
    assert len(reader.pages) >= 3
    for index in range(len(reader.pages)):
        content = reader.pages[index].get_contents().get_data().decode("latin-1")
        heights = [
            float(value) for value in re.findall(r"[\d.]+ 0 0 -?([\d.]+) -?[\d.]+ -?[\d.]+ cm\s*/\S+ Do", content)
        ]
        assert heights and max(heights) == pytest.approx(10 / 25.4 * 96, rel=0.02)
