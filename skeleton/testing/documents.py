"""A test double for the PDF engine of printable documents (#1397): documents render without WeasyPrint.

The core renders documents with WeasyPrint, the optional extra ``django-skeleton[pdf]`` with Pango
and HarfBuzz from the system (``skeleton.documents.engine``). Without it, the render job fails the
document with ``renderer_unavailable``, and an app that reads or derives the PDF of a document
(``DocumentService.content`` and ``derive``) has nothing to test with.

``pdf_engine_double()`` puts a fake engine in the place of WeasyPrint for the duration of the
block. Only the engine changes: the Markdown, the HTML the core writes, the limits of pages and
bytes, the storage, the quota and the seal run as in production. The fake engine writes
``minimal_pdf()``, a small valid PDF with one line of text on each page, and keeps the HTML of each
rendering::

    from skeleton.testing.documents import pdf_engine_double

    with pdf_engine_double(pages=2) as engine:
        info = DocumentService().issue(actor=actor, table_key=TABLE, record_id=record.pk, template="laudo")
        run_pending_jobs()
    assert "Laudo" in engine.rendered[0]

The engine that was there before (WeasyPrint, or none) comes back at the end of the block, also
after an exception. Tests only.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace
from typing import Any, BinaryIO

__all__ = ["DEFAULT_TEXT", "PdfEngineDouble", "minimal_pdf", "pdf_engine_double"]

DEFAULT_TEXT = "Skeleton test document"


def _literal(text: str) -> bytes:
    if not text.isascii() or not text.isprintable():
        raise ValueError("The text of the minimal PDF is printable ASCII.")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("ascii")


def minimal_pdf(pages: int = 1, text: str = DEFAULT_TEXT) -> bytes:
    """A small valid PDF 1.7: ``pages`` A4 pages, each with ``text`` and its page number in Helvetica.

    The file has a cross-reference table with the offset of every object, a trailer with ``/Root``,
    ``/Size`` and an ``/ID`` derived from the arguments, and ends in ``%%EOF``, so a PDF library can
    read it and append an incremental update to it. The same arguments give the same bytes.
    """
    if pages < 1:
        raise ValueError("A PDF has at least one page.")
    line = _literal(text)
    first_page = 4
    kids = " ".join(f"{first_page + 2 * index} 0 R" for index in range(pages)).encode("ascii")
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(pages).encode("ascii") + b" >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index in range(pages):
        content = b"BT /F1 12 Tf 72 770 Td (" + line + b") Tj 0 -18 Td (" + str(index + 1).encode("ascii") + b") Tj ET"
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
            b"/Contents " + str(first_page + 2 * index + 1).encode("ascii") + b" 0 R >>"
        )
        objects.append(b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"\nendstream")
    buffer = io.BytesIO()
    buffer.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(buffer.tell())
        buffer.write(str(number).encode("ascii") + b" 0 obj\n" + body + b"\nendobj\n")
    start = buffer.tell()
    size = len(objects) + 1
    buffer.write(b"xref\n0 " + str(size).encode("ascii") + b"\n0000000000 65535 f \n")
    for offset in offsets:
        buffer.write(b"%010d 00000 n \n" % offset)
    identifier = hashlib.sha256(f"{pages}:{text}".encode()).hexdigest()[:32].encode("ascii")
    buffer.write(
        b"trailer\n<< /Size "
        + str(size).encode("ascii")
        + b" /Root 1 0 R /ID [<"
        + identifier
        + b"> <"
        + identifier
        + b">] >>\n"
    )
    buffer.write(b"startxref\n" + str(start).encode("ascii") + b"\n%%EOF\n")
    return buffer.getvalue()


@dataclass
class PdfEngineDouble:
    """The fake engine of one block: change ``pages`` or ``text`` between renderings if needed."""

    pages: int = 1
    text: str = DEFAULT_TEXT
    rendered: list[str] = field(default_factory=list)  # The HTML of each rendering, in order.

    def module(self) -> ModuleType:
        """The stand-in of the ``weasyprint`` module: the part of it that ``render_pdf`` uses."""
        double = self

        class _Document:
            def __init__(self) -> None:
                self.pages = [object() for _ in range(double.pages)]

            def write_pdf(self, target: BinaryIO) -> None:
                target.write(minimal_pdf(len(self.pages), double.text))

        class HTML:
            def __init__(self, *, string: str, base_url: Any = None, url_fetcher: Any = None, **_: Any) -> None:
                self.string = string

            def render(self) -> _Document:
                double.rendered.append(self.string)
                return _Document()

        def _response(*, url: str, body: bytes, headers: Any = None) -> SimpleNamespace:
            return SimpleNamespace(url=url, body=body, headers=headers or {})

        module = ModuleType("skeleton.testing.documents.weasyprint")
        module.HTML = HTML  # type: ignore[attr-defined]
        module.urls = SimpleNamespace(URLFetcherResponse=_response)  # type: ignore[attr-defined]
        return module


@contextmanager
def pdf_engine_double(*, pages: int = 1, text: str = DEFAULT_TEXT) -> Iterator[PdfEngineDouble]:
    """Render documents with the fake engine inside the block; the engine before it comes back at the end."""
    from skeleton.documents import engine

    if pages < 1:
        raise ValueError("A PDF has at least one page.")
    _literal(text)
    double = PdfEngineDouble(pages=pages, text=text)
    previous = engine._loaded
    engine._loaded = double.module()
    try:
        yield double
    finally:
        engine._loaded = previous
