"""The test double of the PDF engine (#1397): a valid minimal PDF and the engine swapped only inside the block."""

from __future__ import annotations

import io
import re

import pytest

from skeleton.documents import engine
from skeleton.documents.rendering import PageSpec, RenderError, render_pdf
from skeleton.testing.documents import DEFAULT_TEXT, minimal_pdf, pdf_engine_double


def strict_reader(content: bytes):
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(content), strict=True)


@pytest.mark.parametrize("pages", [1, 3])
def test_the_minimal_pdf_is_read_by_a_strict_reader_with_its_pages_and_text(pages):
    content = minimal_pdf(pages, "Laudo (teste) \\ 1")
    reader = strict_reader(content)
    assert len(reader.pages) == pages
    for index, page in enumerate(reader.pages):
        assert page.extract_text().split("\n") == ["Laudo (teste) \\ 1", str(index + 1)]
        assert [float(value) for value in page.mediabox] == [0, 0, 595, 842]
    assert reader.trailer["/ID"][0] == reader.trailer["/ID"][1]


def test_the_cross_reference_table_points_at_every_object():
    content = minimal_pdf(2)
    assert content.startswith(b"%PDF-1.7\n") and content.endswith(b"%%EOF\n")
    start = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", content).group(1))
    assert content[start:].startswith(b"xref\n0 8\n0000000000 65535 f \n")
    entries = re.findall(rb"(\d{10}) 00000 n \n", content[start:])
    assert len(entries) == 7
    for number, offset in enumerate(entries, start=1):
        assert content[int(offset) :].startswith(b"%d 0 obj\n" % number)
    assert b"/Size 8 /Root 1 0 R" in content


def test_the_same_arguments_give_the_same_bytes():
    assert minimal_pdf(2) == minimal_pdf(2)
    assert minimal_pdf(2) != minimal_pdf(1)
    assert minimal_pdf(1, "outro") != minimal_pdf(1)


@pytest.mark.parametrize(("pages", "text"), [(0, DEFAULT_TEXT), (1, "Laudo de João"), (1, "linha\nquebrada")])
def test_the_minimal_pdf_refuses_no_page_and_text_beyond_printable_ascii(pages, text):
    with pytest.raises(ValueError):
        minimal_pdf(pages, text)
    with pytest.raises(ValueError):
        with pdf_engine_double(pages=pages, text=text):
            pass


def render(**kwargs):
    arguments = {"title": "Recibo", "body_markdown": "Recibo de **{nome}**.", "values": {"nome": "Ana"}, **kwargs}
    return render_pdf(PageSpec(), **arguments)


def test_render_pdf_inside_the_block_writes_the_minimal_pdf_and_keeps_the_html():
    with pdf_engine_double(pages=2, text="Recibo de teste") as double:
        assert engine.available()
        result = render()
        double.pages = 1
        again = render(title="Outro")
    assert (result.content, result.page_count) == (minimal_pdf(2, "Recibo de teste"), 2)
    assert again.page_count == 1
    assert len(double.rendered) == 2
    assert "<strong>Ana</strong>" in double.rendered[0] and "Recibo" in double.rendered[0]
    assert "Outro" in double.rendered[1]


def test_the_limits_of_the_core_still_hold_inside_the_block():
    with pdf_engine_double(pages=3):
        with pytest.raises(RenderError) as error:
            render(max_pages=2)
        assert error.value.code == "too_many_pages"
        with pytest.raises(RenderError) as error:
            render(max_bytes=100)
        assert error.value.code == "too_large"


def test_the_engine_before_the_block_comes_back_also_after_an_exception(monkeypatch):
    before = object()
    monkeypatch.setattr(engine, "_loaded", before)
    with pdf_engine_double() as double:
        assert engine.load() is not before
    assert engine.load() is before
    with pytest.raises(RuntimeError):
        with pdf_engine_double():
            raise RuntimeError("falhou no meio")
    assert engine.load() is before
    assert double.rendered == []
