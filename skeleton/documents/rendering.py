"""Markdown into a paginated PDF with the letterhead of a template (#1184). No ORM, no network.

:func:`render_pdf` builds one HTML document and one style sheet, both written by the core, and
hands them to the PDF engine (``skeleton.documents.engine``):

- the body, the header and the footer are Markdown of the closed dialect
  (``skeleton.common.markdown.render_html``: no raw HTML, links only ``https://`` or local paths),
  with the placeholders of ``skeleton.documents.fields`` filled as escaped text;
- the CSS comes only from the enumerated fields of :class:`PageSpec` (paper, orientation,
  margins, font, page numbers, logo, letterhead): no person and no app writes CSS;
- the engine fetches nothing but ``skeleton-asset:<name>`` from the in-memory ``assets`` (the
  logo and the letterhead) and ``images``: any other address (``file:``, ``http:``, ``data:``...)
  is refused, so a rendering never reads the disk or the network;
- the body draws the images of the record (#1391) and the body, the header and the footer those
  of the template (#1392): the caller lists them with :func:`document_images`, reads and
  authorizes each one, and hands their bytes in ``images`` (cited source → :class:`Asset`); each
  becomes ``skeleton-asset:image-<n>``. A cited image without bytes fails the rendering with
  ``image_unavailable``, never a PDF without it.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from html import escape
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError

from skeleton.common.links import inline_image_ref, model_image_ref, template_image_ref
from skeleton.common.markdown import FEATURES, MarkdownError, MarkdownTooLong, image_sources, render_html

from . import engine
from .fields import BODY_FIXED, PAGE, PAGE_MARK, PAGES_MARK, fill, strip_marks, validate_text

__all__ = [
    "ASSET_SCHEME",
    "ASSET_TYPES",
    "BODY_FEATURES",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_PAGES",
    "FONT_STACKS",
    "IMAGE_TYPES",
    "PAGE_SIZES",
    "Asset",
    "PageSpec",
    "RenderError",
    "RenderedPdf",
    "document_images",
    "render_pdf",
]

logger = logging.getLogger("skeleton.documents")

ASSET_SCHEME = "skeleton-asset:"
ASSET_TYPES = ("image/png", "image/jpeg")
ASSET_NAMES = ("logo", "letterhead")
# The images of the body (#1391): WeasyPrint decodes them with Pillow, GIF by its first frame.
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
IMAGE_PREFIX = "image-"
# Every text of a document takes images: the body those of the record and of the template, the
# header and the footer those of the template (#1392), at most as tall as the logo.
BODY_FEATURES = (*FEATURES, "image")
DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_BYTES = 20 * 1024 * 1024
PAGE_SIZES = ("A4", "A5", "letter", "legal")
ORIENTATIONS = ("portrait", "landscape")
FONT_STACKS = {
    "serif": '"Liberation Serif", "DejaVu Serif", serif',
    "sans": '"Liberation Sans", "DejaVu Sans", sans-serif',
    "mono": '"Liberation Mono", "DejaVu Sans Mono", monospace',
}
PAGE_NUMBERS = ("none", "bottom_center", "bottom_right")
LOGO_POSITIONS = ("left", "center", "right")
LETTERHEAD_PAGES = ("all", "first")
MARGIN_RANGE = (5, 60)
FONT_SIZE_RANGE = (8, 16)
LINE_HEIGHT_RANGE = (10, 25)  # Tenths: 1.0 to 2.5.
LOGO_HEIGHT_RANGE = (5, 40)
PAGE_NUMBER_FORMAT_MAX = 60
DEFAULT_PAGE_NUMBER_FORMAT = "Página {pagina} de {paginas}"


class RenderError(Exception):
    """The document cannot be rendered; ``code`` says why, in a closed vocabulary."""

    CODES = (
        "renderer_unavailable",
        "invalid_spec",
        "invalid_placeholder",
        "unknown_placeholder",
        "too_long",
        "too_many_pages",
        "too_large",
        "image_unavailable",
        "too_many_images",
        "images_too_large",
    )

    def __init__(self, code: str, message: str = ""):
        if code not in self.CODES:
            raise ValueError(f"Unknown render error code: {code}")
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Asset:
    """An image the document shows, in memory: its bytes and its type (PNG or JPEG)."""

    content: bytes
    content_type: str


@dataclass(frozen=True)
class RenderedPdf:
    content: bytes
    page_count: int


@dataclass(frozen=True)
class PageSpec:
    """The page and the letterhead of a document: every field enumerated or bounded."""

    page_size: str = "A4"
    orientation: str = "portrait"
    margin_top_mm: int = 25
    margin_right_mm: int = 20
    margin_bottom_mm: int = 25
    margin_left_mm: int = 20
    font_family: str = "serif"
    font_size_pt: int = 11
    line_height: int = 14
    page_numbers: str = "bottom_right"
    page_number_format: str = DEFAULT_PAGE_NUMBER_FORMAT
    logo_position: str = "left"
    logo_height_mm: int = 15
    letterhead_pages: str = "all"

    def problems(self) -> list[str]:
        """The names of the fields out of their enumeration or range (empty when valid)."""
        wrong = []
        choices = {
            "page_size": PAGE_SIZES,
            "orientation": ORIENTATIONS,
            "font_family": tuple(FONT_STACKS),
            "page_numbers": PAGE_NUMBERS,
            "logo_position": LOGO_POSITIONS,
            "letterhead_pages": LETTERHEAD_PAGES,
        }
        for name, allowed in choices.items():
            if getattr(self, name) not in allowed:
                wrong.append(name)
        ranges = {
            "margin_top_mm": MARGIN_RANGE,
            "margin_right_mm": MARGIN_RANGE,
            "margin_bottom_mm": MARGIN_RANGE,
            "margin_left_mm": MARGIN_RANGE,
            "font_size_pt": FONT_SIZE_RANGE,
            "line_height": LINE_HEIGHT_RANGE,
            "logo_height_mm": LOGO_HEIGHT_RANGE,
        }
        for name, (low, high) in ranges.items():
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                wrong.append(name)
        number_format = self.page_number_format
        if not isinstance(number_format, str) or len(number_format) > PAGE_NUMBER_FORMAT_MAX or "\n" in number_format:
            wrong.append("page_number_format")
        else:
            try:
                validate_text(number_format, allowed=PAGE)
            except ValidationError:
                wrong.append("page_number_format")
        return wrong

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PageSpec:
        """The spec from a mapping (a snapshot or a template), ignoring unknown keys."""
        names = {field.name for field in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in names})


def _max_pages() -> int:
    return int(getattr(settings, "SKELETON_DOCUMENTS_MAX_PAGES", DEFAULT_MAX_PAGES))


def _max_bytes() -> int:
    return int(getattr(settings, "SKELETON_DOCUMENTS_MAX_BYTES", DEFAULT_MAX_BYTES))


def _source(text: str, values: Mapping[str, Any], *, allowed, page_counters: bool) -> str:
    try:
        text = validate_text(text, allowed=allowed)
    except ValidationError as exc:
        code = exc.code if exc.code in RenderError.CODES else "invalid_placeholder"
        raise RenderError(code, "; ".join(exc.messages)) from exc
    return fill(text, values, page_counters=page_counters)


def _drawable(src: str) -> bool:
    """An image route of an organization: of a record, of a document template or of an app's model."""
    return any(ref(src) is not None for ref in (inline_image_ref, template_image_ref, model_image_ref))


def _text_images(text: str, values: Mapping[str, Any], *, allowed, page_counters: bool) -> tuple[str, ...]:
    source = _source(text, values, allowed=allowed, page_counters=page_counters)
    try:
        found = image_sources(source, features=BODY_FEATURES)
    except MarkdownTooLong as exc:
        raise RenderError("too_long", str(exc)) from exc
    except MarkdownError as exc:
        raise RenderError("invalid_placeholder", str(exc)) from exc
    return tuple(src for src in found if _drawable(src))


def document_images(
    body_markdown: str,
    values: Mapping[str, Any] | None = None,
    *,
    header_markdown: str = "",
    footer_markdown: str = "",
) -> tuple[str, ...]:
    """The sources of the images the texts draw, in order and without repeats (no database).

    Only images at an image route of an organization are listed: of a record
    (``/o/<org>/images/<image>/``) or of a template (``/o/<org>/documents/images/<image>/``). Any
    other address stays its alternative text, as on the pages. The caller resolves each one before
    :func:`render_pdf`; the values never add an image, since they enter as escaped text.
    """
    values = dict(values or {})
    found: dict[str, None] = {}
    margin_allowed = set(BODY_FIXED) | set(PAGE)
    for text, allowed, counters in (
        (body_markdown, set(values) - set(PAGE), False),
        (header_markdown, margin_allowed, True),
        (footer_markdown, margin_allowed, True),
    ):
        if text:
            found.update(dict.fromkeys(_text_images(text, values, allowed=allowed, page_counters=counters)))
    return tuple(found)


def _markdown(
    text: str, values: Mapping[str, Any], *, allowed, page_counters: bool, features=None, image_src=None
) -> str:
    source = _source(text, values, allowed=allowed, page_counters=page_counters)
    try:
        html = render_html(source, features=features, image_src=image_src)
    except MarkdownTooLong as exc:
        raise RenderError("too_long", str(exc)) from exc
    except MarkdownError as exc:
        raise RenderError("invalid_placeholder", str(exc)) from exc
    return html.replace(PAGE_MARK, '<span class="sk-page"></span>').replace(
        PAGES_MARK, '<span class="sk-pages"></span>'
    )


def _page_number_html(number_format: str) -> str:
    from skeleton.notifications.texts import parse

    parts = []
    for segment in parse(strip_marks(number_format)):
        if segment.name == "pagina":
            parts.append('<span class="sk-page"></span>')
        elif segment.name == "paginas":
            parts.append('<span class="sk-pages"></span>')
        else:
            parts.append(escape(segment.text))
    return "".join(parts)


def _css(spec: PageSpec, *, has_letterhead: bool) -> str:
    size = f"{spec.page_size} {spec.orientation}"
    margins = f"{spec.margin_top_mm}mm {spec.margin_right_mm}mm {spec.margin_bottom_mm}mm {spec.margin_left_mm}mm"
    line_height = spec.line_height / 10
    logo_direction = {"left": "row", "right": "row-reverse", "center": "column"}[spec.logo_position]
    rules = [
        "@page {"
        f" size: {size}; margin: {margins};"
        " @top-center { content: element(sk-header); width: 100%; vertical-align: bottom; }"
        " @bottom-center { content: element(sk-footer); width: 100%; vertical-align: top; }"
        " }",
        f"html {{ font-family: {FONT_STACKS[spec.font_family]}; font-size: {spec.font_size_pt}pt;"
        f" line-height: {line_height}; color: #000; }}",
        "body { margin: 0; }",
        "h1 { font-size: 1.6em; margin: 0 0 0.6em; } h2 { font-size: 1.3em; margin: 1em 0 0.5em; }"
        " h3 { font-size: 1.1em; margin: 1em 0 0.4em; }",
        "p { margin: 0 0 0.7em; orphans: 2; widows: 2; } ul, ol { margin: 0 0 0.7em; padding-left: 1.6em; }",
        "blockquote { margin: 0 0 0.7em; padding-left: 1em; border-left: 0.6mm solid #888; color: #333; }",
        f"code {{ font-family: {FONT_STACKS['mono']}; font-size: 0.92em; }}",
        "a { color: inherit; } h1, h2, h3 { break-after: avoid; }",
        "main img { max-width: 100%; height: auto; break-inside: avoid; page-break-inside: avoid; }",
        f".sk-header-text img, .sk-footer-text img {{ max-height: {spec.logo_height_mm}mm; max-width: 100%;"
        " width: auto; vertical-align: middle; }",
        ".sk-header { position: running(sk-header); display: flex; align-items: center; gap: 4mm;"
        f" flex-direction: {logo_direction}; font-size: 0.85em; line-height: 1.25; padding-bottom: 3mm; }}",
        f".sk-logo {{ height: {spec.logo_height_mm}mm; width: auto; }}",
        ".sk-header-text { flex: 1 1 auto; } .sk-header-text > :last-child, .sk-footer-text > :last-child"
        " { margin-bottom: 0; }",
        ".sk-footer { position: running(sk-footer); font-size: 0.8em; line-height: 1.25; padding-top: 3mm;"
        " display: flex; gap: 4mm; }",
        ".sk-footer-text { flex: 1 1 auto; }",
        ".sk-page::after { content: counter(page); } .sk-pages::after { content: counter(pages); }",
    ]
    if spec.page_numbers == "bottom_center":
        rules.append(".sk-footer { flex-direction: column; align-items: center; text-align: center; }")
    elif spec.page_numbers == "bottom_right":
        rules.append(".sk-page-number { flex: 0 0 auto; text-align: right; white-space: nowrap; }")
    if has_letterhead:
        selector = "@page :first" if spec.letterhead_pages == "first" else "@page"
        rules.append(
            f"{selector} {{ background: url({ASSET_SCHEME}letterhead) no-repeat center top; background-size: cover; }}"
        )
    return "\n".join(rules)


def _document_html(
    spec: PageSpec, *, title: str, body: str, header: str, footer: str, has_logo: bool, has_letterhead: bool
) -> str:
    logo = f'<img class="sk-logo" src="{ASSET_SCHEME}logo" alt="">' if has_logo else ""
    header_block = ""
    if logo or header:
        header_block = f'<header class="sk-header">{logo}<div class="sk-header-text">{header}</div></header>'
    number = ""
    if spec.page_numbers != "none":
        number = f'<div class="sk-page-number">{_page_number_html(spec.page_number_format)}</div>'
    footer_block = ""
    if footer or number:
        footer_block = f'<footer class="sk-footer"><div class="sk-footer-text">{footer}</div>{number}</footer>'
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title><style>{_css(spec, has_letterhead=has_letterhead)}</style></head>"
        f"<body>{header_block}{footer_block}<main>{body}</main></body></html>"
    )


class _AssetFetcher:
    """The only fetcher of a rendering: ``skeleton-asset:<name>`` from memory, nothing else."""

    def __init__(self, assets: Mapping[str, Asset]):
        self.assets = dict(assets)
        self.refused: list[str] = []

    def __call__(self, url: str):
        weasyprint = engine.load()
        name = url[len(ASSET_SCHEME) :] if url.startswith(ASSET_SCHEME) else None
        asset = self.assets.get(name) if name is not None else None
        if asset is None:
            self.refused.append(url[:200])
            logger.warning("documents.asset_refused", extra={"reason_code": "asset_refused"})
            raise ValueError("Only the assets of the document can be loaded.")
        return weasyprint.urls.URLFetcherResponse(
            url=url, body=asset.content, headers={"Content-Type": asset.content_type}
        )


def render_pdf(
    spec: PageSpec,
    *,
    title: str,
    body_markdown: str,
    header_markdown: str = "",
    footer_markdown: str = "",
    values: Mapping[str, Any] | None = None,
    assets: Mapping[str, Asset] | None = None,
    images: Mapping[str, Asset] | None = None,
    max_pages: int | None = None,
    max_bytes: int | None = None,
) -> RenderedPdf:
    """Render the document, or raise :class:`RenderError` with its ``code``.

    ``values`` holds the already formatted text of each placeholder: the fixed ones
    (``organizacao``, ``titulo``, ``numero``, ``data``) and those of the body. Every placeholder
    of the body must have a key in ``values``; the header and the footer accept only the fixed
    placeholders and the page counters.

    ``images`` holds the bytes of each image of the body, by the source it cites
    (:func:`document_images`); an image of the texts missing from it raises ``image_unavailable``.
    """
    values = dict(values or {})
    assets = dict(assets or {})
    images = dict(images or {})
    if spec.problems():
        raise RenderError("invalid_spec", ", ".join(spec.problems()))
    for name, asset in assets.items():
        if name not in ASSET_NAMES or not isinstance(asset, Asset) or asset.content_type not in ASSET_TYPES:
            raise RenderError("invalid_spec", f"asset {name}")
    for asset in images.values():
        if not isinstance(asset, Asset) or asset.content_type not in IMAGE_TYPES:
            raise RenderError("invalid_spec", "image")
    if any(asset.content_type == "image/webp" for asset in images.values()) and not engine.reads_webp():
        raise RenderError("renderer_unavailable", "The PDF engine here does not read WebP.")
    drawn: dict[str, str] = {}
    missing: list[str] = []

    def image_src(src: str) -> str | None:
        if not _drawable(src):
            return None
        if src not in images:
            missing.append(src)
            return None
        name = drawn.setdefault(src, f"{IMAGE_PREFIX}{len(drawn) + 1}")
        return f"{ASSET_SCHEME}{name}"

    body_allowed = set(values) - set(PAGE)
    margin_allowed = set(BODY_FIXED) | set(PAGE)
    text = {"features": BODY_FEATURES, "image_src": image_src}
    body = _markdown(body_markdown, values, allowed=body_allowed, page_counters=False, **text)
    header = _markdown(header_markdown, values, allowed=margin_allowed, page_counters=True, **text)
    footer = _markdown(footer_markdown, values, allowed=margin_allowed, page_counters=True, **text)
    if missing:
        raise RenderError("image_unavailable", f"{len(missing)} image(s) without content")
    assets.update({name: images[src] for src, name in drawn.items()})
    html = _document_html(
        spec,
        title=str(title),
        body=body,
        header=header if header_markdown.strip() else "",
        footer=footer if footer_markdown.strip() else "",
        has_logo="logo" in assets,
        has_letterhead="letterhead" in assets,
    )
    try:
        weasyprint = engine.load()
    except engine.EngineUnavailable as exc:
        raise RenderError("renderer_unavailable", str(exc)) from exc
    fetcher = _AssetFetcher(assets)
    document = weasyprint.HTML(string=html, base_url=None, url_fetcher=fetcher).render()
    pages = len(document.pages)
    if pages > (max_pages if max_pages is not None else _max_pages()):
        raise RenderError("too_many_pages", f"{pages} pages")
    buffer = io.BytesIO()
    document.write_pdf(buffer)
    content = buffer.getvalue()
    if len(content) > (max_bytes if max_bytes is not None else _max_bytes()):
        raise RenderError("too_large", f"{len(content)} bytes")
    return RenderedPdf(content=content, page_count=pages)
