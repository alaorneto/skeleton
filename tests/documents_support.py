"""Helpers of the documents tests (#1184): images made in memory and the reading of a PDF."""

from __future__ import annotations

import io
import re
import struct
import zlib

_DRAW = re.compile(rb"/[\w.-]+ Do(?![\w])")


def make_png(width: int = 40, height: int = 20, color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    """A solid RGB PNG, written without Pillow."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    row = b"\x00" + bytes(color) * width
    raw = row * height
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def read_pdf(content: bytes):
    """A ``pypdf`` reader of the PDF bytes (only in tests)."""
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(content))


def page_text(reader, index: int) -> str:
    return reader.pages[index].extract_text()


def page_images(reader, index: int) -> int:
    """How many images and forms page ``index`` draws (``Do`` operators of its own content).

    The resources of a PDF may be shared by every page, so they do not say what a page shows; the
    content stream does. A background image is drawn through a form of its own on each page.
    """
    return len(_DRAW.findall(reader.pages[index].get_contents().get_data()))


def font_names(reader) -> set[str]:
    names = set()
    for page in reader.pages:
        resources = page.get("/Resources") or {}
        fonts = resources.get("/Font") or {}
        for font in fonts.values():
            names.add(str(font.get_object().get("/BaseFont", "")))
    return names


def link_targets(reader) -> list[str]:
    targets = []
    for page in reader.pages:
        for annotation in page.get("/Annots") or ():
            action = annotation.get_object().get("/A") or {}
            if "/URI" in action:
                targets.append(str(action["/URI"]))
    return targets
