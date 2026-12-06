"""Markdown into a paginated PDF with letterhead, without network or disk access (#1184)."""

from __future__ import annotations

import re

import pytest

from skeleton.documents import rendering
from skeleton.documents.rendering import Asset, PageSpec, RenderError, render_pdf
from tests.documents_support import font_names, link_targets, make_png, page_images, page_text, read_pdf

pytestmark = pytest.mark.needs_pdf_engine

FIXED = {"organizacao": "Acme Ltda.", "titulo": "Declaração", "numero": "DOC-7", "data": "06/12/2026"}
LONG_BODY = "\n\n".join(f"Parágrafo {index}. " + "texto de exemplo " * 40 for index in range(40))
SIZES_PT = {"A4": (595.3, 841.9), "A5": (419.5, 595.3), "letter": (612.0, 792.0), "legal": (612.0, 1008.0)}


DEFAULT_SPEC = PageSpec()


def render(spec=DEFAULT_SPEC, *, body="Corpo.", header="", footer="", values=None, assets=None, **limits):
    return render_pdf(
        spec,
        title="Declaração",
        body_markdown=body,
        header_markdown=header,
        footer_markdown=footer,
        values={**FIXED, **(values or {})},
        assets=assets,
        **limits,
    )


@pytest.mark.parametrize("size", sorted(SIZES_PT))
@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
def test_paper_and_orientation(size, orientation):
    reader = read_pdf(render(PageSpec(page_size=size, orientation=orientation)).content)
    width, height = SIZES_PT[size]
    if orientation == "landscape":
        width, height = height, width
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(width, abs=1)
    assert float(box.height) == pytest.approx(height, abs=1)


def test_header_footer_and_page_numbers_on_every_page():
    result = render(body=LONG_BODY, header="**{organizacao}**", footer="{titulo} nº {numero}")
    reader = read_pdf(result.content)
    assert result.page_count == len(reader.pages) >= 3
    total = result.page_count
    for index in range(total):
        text = page_text(reader, index)
        assert "Acme Ltda." in text
        assert "Declaração nº DOC-7" in text
        assert f"Página {index + 1} de {total}" in text


def test_page_counters_in_the_footer_text_and_no_number_box():
    spec = PageSpec(page_numbers="none")
    reader = read_pdf(render(spec, body=LONG_BODY, footer="Folha {pagina}/{paginas}").content)
    assert "Folha 2/" in page_text(reader, 1)
    assert "Página" not in page_text(reader, 1)


def test_wider_margins_take_more_pages():
    narrow = render(PageSpec(margin_left_mm=10, margin_right_mm=10), body=LONG_BODY).page_count
    wide = render(PageSpec(margin_left_mm=60, margin_right_mm=60, margin_top_mm=60), body=LONG_BODY).page_count
    assert wide > narrow


@pytest.mark.parametrize(("pages", "expected"), [("all", [2, 2, 2]), ("first", [2, 1, 1])])
def test_letterhead_on_every_page_or_only_the_first(pages, expected):
    assets = {"logo": Asset(make_png(), "image/png"), "letterhead": Asset(make_png(color=(240, 240, 255)), "image/png")}
    reader = read_pdf(render(PageSpec(letterhead_pages=pages), body=LONG_BODY, assets=assets).content)
    assert [page_images(reader, index) for index in range(3)] == expected


def test_markdown_is_formatted():
    body = (
        "# Título\n\n## Seção\n\n### Item\n\n**negrito** *itálico* ++sublinhado++ ~~tachado~~ `código`\n\n"
        "- um\n- dois\n\n1. primeiro\n\n> citação\n\n[site](https://exemplo.test/caminho)"
    )
    reader = read_pdf(render(body=body).content)
    text = page_text(reader, 0)
    for word in ("Título", "Seção", "Item", "negrito", "itálico", "sublinhado", "tachado", "código", "citação"):
        assert word in text
    fonts = " ".join(font_names(reader))
    assert "Bold" in fonts and "Italic" in fonts and "Mono" in fonts
    assert "https://exemplo.test/caminho" in link_targets(reader)


def test_values_are_escaped_text():
    body = "Cliente: {cliente}"
    value = "<b>x</b> **y** [z](https://mal.test)"
    reader = read_pdf(render(body=body, values={"cliente": value}).content)
    assert "<b>x</b> **y** [z](https://mal.test)" in page_text(reader, 0)
    assert link_targets(reader) == []


def test_raw_html_and_foreign_addresses_stay_text(monkeypatch):
    calls = []
    original = rendering._AssetFetcher.__call__

    def spy(self, url):
        calls.append(url)
        return original(self, url)

    monkeypatch.setattr(rendering._AssetFetcher, "__call__", spy)
    body = '<script>alert(1)</script> <img src="file:///etc/passwd"> <link href="http://mal.test/x.css">'
    reader = read_pdf(render(body=body, assets={"logo": Asset(make_png(), "image/png")}).content)
    assert "<script>alert(1)</script>" in page_text(reader, 0)
    assert calls == ["skeleton-asset:logo"]


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://169.254.169.254/",
        "https://exemplo.test/a.png",
        "data:image/png;base64,AA==",
        "skeleton-asset:outro",
    ],
)
def test_the_fetcher_refuses_everything_but_the_assets(url):
    fetcher = rendering._AssetFetcher({"logo": Asset(make_png(), "image/png")})
    with pytest.raises(ValueError):
        fetcher(url)
    assert fetcher.refused == [url]
    response = fetcher("skeleton-asset:logo")
    assert response.headers["Content-Type"] == "image/png"


def test_generated_html_only_points_to_assets():
    spec = PageSpec()
    html = rendering._document_html(
        spec, title="<t>", body="<p>x</p>", header="h", footer="f", has_logo=True, has_letterhead=True
    )
    css = rendering._css(spec, has_letterhead=True)
    addresses = re.findall(r'(?:src|href)="([^"]*)"', html) + re.findall(r"url\(([^)]*)\)", css)
    assert addresses and all(address.startswith("skeleton-asset:") for address in addresses)
    assert "<title>&lt;t&gt;</title>" in html


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"body": "{desconhecido}"}, "unknown_placeholder"),
        ({"header": "{cliente}", "values": {"cliente": "x"}}, "unknown_placeholder"),
        ({"body": "{pagina}"}, "unknown_placeholder"),
        ({"body": "chave { solta"}, "invalid_placeholder"),
        ({"body": "x" * 100_001}, "too_long"),
        ({"body": LONG_BODY, "max_pages": 1}, "too_many_pages"),
        ({"body": "curto", "max_bytes": 100}, "too_large"),
    ],
)
def test_failures_have_a_code(kwargs, code):
    with pytest.raises(RenderError) as caught:
        render(**kwargs)
    assert caught.value.code == code


def test_invalid_spec_and_assets_are_refused():
    with pytest.raises(RenderError) as caught:
        render(PageSpec(page_size="A3"))
    assert caught.value.code == "invalid_spec"
    with pytest.raises(RenderError) as caught:
        render(assets={"logo": Asset(b"<svg/>", "image/svg+xml")})
    assert caught.value.code == "invalid_spec"
