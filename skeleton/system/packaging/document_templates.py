"""The document templates an app ships (#1189), checked by package build, package doctor and the core.

Each entry of ``runtime.document_templates`` names a directory of the app with:

- ``document-template.json``: ``name`` (required), ``description``, the page fields of
  ``skeleton.documents.rendering.PageSpec`` and ``header_markdown``, ``footer_markdown`` and
  ``body_markdown``; any other key is refused, never ignored;
- optionally ``logo.png`` or ``logo.jpg`` and ``letterhead.png`` or ``letterhead.jpg``, proven by
  their content;
- optionally ``images/`` (#1393): up to 16 PNG, JPEG or WebP images for the texts, named
  ``<name>.<extension>`` with ``<name>`` in ``[a-z0-9][a-z0-9-]{0,39}``, proven by their content,
  without metadata, at most 2 MB each and 8 MB in all. The texts cite them as
  ``![alt](model-image:<name>)``; citing an image that is not there is an error, an image no text
  cites is a warning. A template with ``images/`` needs a core floor of at least
  ``DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM``, because older cores refuse the directory.

Nothing else may be in the directory: a template is data, never code, CSS, HTML or a path. This
module reads it without Django settings, so it runs where ``package build`` runs. The placeholders
are checked here by their grammar only; the core checks them again with its own rules when it
loads the templates (check E064) and on every issue.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TEMPLATE_FILE = "document-template.json"
IMAGE_FILES = {
    "logo": ("logo.png", "logo.jpg", "logo.jpeg"),
    "letterhead": ("letterhead.png", "letterhead.jpg", "letterhead.jpeg"),
}
MAX_JSON_BYTES = 256 * 1024
IMAGE_MAX_BYTES = 2 * 1024 * 1024
NAME_MAX = 120
DESCRIPTION_MAX = 500
TEXT_LIMITS = {"header_markdown": 2_000, "footer_markdown": 2_000, "body_markdown": 100_000}
# The fixed placeholders and the page counters (skeleton.documents.fields), repeated here so this
# module needs no Django; a unit test keeps both lists equal.
BODY_FIXED = ("organizacao", "titulo", "numero", "data")
PAGE = ("pagina", "paginas")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
# The images of the texts (#1393); the floor is the core that reads them.
DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM = "0.33.0"
IMAGES_DIR = "images"
TEXT_IMAGE_MAX = 16
TEXT_IMAGES_MAX_BYTES = 8 * 1024 * 1024
TEXT_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
IMAGE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
MODEL_IMAGE_SCHEME = "model-image:"
# An image of the Markdown dialect whose source uses the scheme: ![alt](model-image:<anything>).
_MODEL_CITATION = re.compile(r"!\[[^\]\n]*\]\(\s*model-image:([^)\s]*)")
ERROR_CODES = (
    "archive",
    "missing_file",
    "unexpected_file",
    "invalid_json",
    "unknown_key",
    "invalid_value",
    "invalid_placeholder",
    "invalid_image",
    "too_large",
    "image_metadata",
    "unknown_image",
    "core_minimum",
)


class DocumentTemplateError(Exception):
    """A template directory the core refuses; ``code`` is one of ``ERROR_CODES``."""

    def __init__(self, code: str, message: str, path: str = ""):
        super().__init__(message)
        self.code = code
        self.path = path


@dataclass(frozen=True)
class DocumentTemplatePackage:
    """What a template directory declares; images keep their type and size, never their bytes here."""

    name: str
    description: str
    page: dict[str, Any]
    header_markdown: str
    footer_markdown: str
    body_markdown: str
    images: dict[str, tuple[str, str]] = field(default_factory=dict)  # name -> (file, content type)
    # The images of the texts (#1393): name -> (file under images/, content type, size, SHA-256).
    text_images: dict[str, tuple[str, str, int, str]] = field(default_factory=dict)
    unused_images: tuple[str, ...] = ()


def _page_rules() -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[int, int]], int, dict[str, Any]]:
    from skeleton.documents import rendering

    choices = {
        "page_size": tuple(rendering.PAGE_SIZES),
        "orientation": tuple(rendering.ORIENTATIONS),
        "font_family": tuple(rendering.FONT_STACKS),
        "page_numbers": rendering.PAGE_NUMBERS,
        "logo_position": rendering.LOGO_POSITIONS,
        "letterhead_pages": rendering.LETTERHEAD_PAGES,
    }
    ranges = {
        "margin_top_mm": rendering.MARGIN_RANGE,
        "margin_right_mm": rendering.MARGIN_RANGE,
        "margin_bottom_mm": rendering.MARGIN_RANGE,
        "margin_left_mm": rendering.MARGIN_RANGE,
        "font_size_pt": rendering.FONT_SIZE_RANGE,
        "line_height": rendering.LINE_HEIGHT_RANGE,
        "logo_height_mm": rendering.LOGO_HEIGHT_RANGE,
    }
    return choices, ranges, rendering.PAGE_NUMBER_FORMAT_MAX, rendering.PageSpec().as_dict()


def placeholder_names(text: str) -> set[str]:
    """The ``{name}`` placeholders of ``text``; ``{{`` and ``}}`` are literal braces, any other brace fails."""
    names, index = set(), 0
    while index < len(text):
        char = text[index]
        if char in "{}" and text.startswith(char * 2, index):
            index += 2
            continue
        if char == "}":
            raise ValueError("A closing brace without an opening one.")
        if char == "{":
            end = text.find("}", index)
            name = text[index + 1 : end] if end != -1 else ""
            if not _NAME.fullmatch(name):
                raise ValueError("A placeholder is {name}, with lowercase letters, digits and _.")
            names.add(name)
            index = end + 1
            continue
        index += 1
    return names


def _text(data: dict[str, Any], name: str, limit: int, *, allowed: tuple[str, ...] | None) -> str:
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > limit or _CONTROL.search(value):
        raise DocumentTemplateError(
            "invalid_value", f"{name} must be text of at most {limit} characters.", TEMPLATE_FILE
        )
    try:
        names = placeholder_names(value)
    except ValueError as error:
        raise DocumentTemplateError("invalid_placeholder", f"{name}: {error}", TEMPLATE_FILE) from None
    if allowed is not None and names - set(allowed):
        unknown = ", ".join(sorted(names - set(allowed)))
        raise DocumentTemplateError(
            "invalid_placeholder", f"{name} uses unknown placeholders: {unknown}.", TEMPLATE_FILE
        )
    return value.replace("\r\n", "\n")


def _page(data: dict[str, Any]) -> dict[str, Any]:
    choices, ranges, number_format_max, defaults = _page_rules()
    page = dict(defaults)
    for name, allowed in choices.items():
        if name in data:
            if data[name] not in allowed:
                raise DocumentTemplateError(
                    "invalid_value", f"{name} must be one of {', '.join(allowed)}.", TEMPLATE_FILE
                )
            page[name] = data[name]
    for name, (low, high) in ranges.items():
        if name in data:
            if type(data[name]) is not int or not low <= data[name] <= high:
                raise DocumentTemplateError(
                    "invalid_value", f"{name} must be an integer from {low} to {high}.", TEMPLATE_FILE
                )
            page[name] = data[name]
    if "page_number_format" in data:
        value = data["page_number_format"]
        if not isinstance(value, str) or "\n" in value:
            raise DocumentTemplateError("invalid_value", "page_number_format must be one line of text.", TEMPLATE_FILE)
        page["page_number_format"] = _text(data, "page_number_format", number_format_max, allowed=PAGE)
    return page


def _image(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise DocumentTemplateError("unexpected_file", "Images must be regular files.", path.name)
    size = path.stat().st_size
    if not 0 < size <= IMAGE_MAX_BYTES:
        raise DocumentTemplateError("too_large", "Images must have at most 2 MB.", path.name)
    with path.open("rb") as stream:
        head = stream.read(8)
    if head.startswith(PNG) and path.suffix == ".png":
        return "image/png"
    if head.startswith(JPEG) and path.suffix in (".jpg", ".jpeg"):
        return "image/jpeg"
    raise DocumentTemplateError("invalid_image", "Images must be PNG or JPEG, as their extension says.", path.name)


def model_image_citations(text: str) -> list[str]:
    """The names a text cites as ``model-image:<name>``, in order (the name as written, maybe invalid)."""
    return [match.group(1) for match in _MODEL_CITATION.finditer(text or "")]


def _text_image(path: Path) -> tuple[str, str, int, str]:
    from skeleton.files.image_metadata import ImageRejected, strip_metadata

    relative = f"{IMAGES_DIR}/{path.name}"
    if path.is_symlink() or not path.is_file():
        raise DocumentTemplateError("unexpected_file", "Images must be regular files.", relative)
    kind = TEXT_IMAGE_TYPES.get(path.suffix)
    if kind is None or not IMAGE_NAME.fullmatch(path.stem):
        raise DocumentTemplateError(
            "unexpected_file",
            "Images are named <name>.png, .jpg or .webp, the name with lowercase letters, digits and -.",
            relative,
        )
    size = path.stat().st_size
    if not 0 < size <= IMAGE_MAX_BYTES:
        raise DocumentTemplateError("too_large", "Images must have at most 2 MB.", relative)
    content = path.read_bytes()
    try:
        stripped, info = strip_metadata(content)
    except ImageRejected:
        info = None
    if info is None or info.content_type != kind:
        raise DocumentTemplateError(
            "invalid_image", "Images must be PNG, JPEG or WebP, as their extension says.", relative
        )
    if stripped != content:
        raise DocumentTemplateError(
            "image_metadata", "Remove the metadata of the image (EXIF, XMP, comments, text chunks).", relative
        )
    return relative, kind, size, hashlib.sha256(content).hexdigest()


def _text_images(directory: Path) -> dict[str, tuple[str, str, int, str]]:
    folder = directory / IMAGES_DIR
    if not folder.exists() and not folder.is_symlink():
        return {}
    if folder.is_symlink() or not folder.is_dir():
        raise DocumentTemplateError("unexpected_file", "images must be a directory.", IMAGES_DIR)
    entries = sorted(folder.iterdir())
    if len(entries) > TEXT_IMAGE_MAX:
        raise DocumentTemplateError("too_large", f"Use at most {TEXT_IMAGE_MAX} images.", IMAGES_DIR)
    images: dict[str, tuple[str, str, int, str]] = {}
    for entry in entries:
        found = _text_image(entry)
        if entry.stem in images:
            raise DocumentTemplateError("unexpected_file", f"Only one image named {entry.stem}.", found[0])
        images[entry.stem] = found
    if sum(item[2] for item in images.values()) > TEXT_IMAGES_MAX_BYTES:
        raise DocumentTemplateError("too_large", "The images must have at most 8 MB in all.", IMAGES_DIR)
    return images


def _citations(texts: tuple[str, ...], images: dict[str, Any]) -> tuple[str, ...]:
    """Check every ``model-image:`` citation and return the images no text cites."""
    cited = set()
    for text in texts:
        for name in model_image_citations(text):
            if not IMAGE_NAME.fullmatch(name) or name not in images:
                raise DocumentTemplateError(
                    "unknown_image", f"The texts cite model-image:{name}, which is not in images/.", TEMPLATE_FILE
                )
            cited.add(name)
    return tuple(sorted(set(images) - cited))


def read_template_directory(directory: Path | str) -> DocumentTemplatePackage:
    """The template of ``directory``, or ``DocumentTemplateError`` with the first problem found."""
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise DocumentTemplateError("missing_file", "The template directory does not exist.")
    allowed_files = {TEMPLATE_FILE, IMAGES_DIR, *(name for names in IMAGE_FILES.values() for name in names)}
    entries = sorted(directory.iterdir())
    for entry in entries:
        if entry.name not in allowed_files:
            raise DocumentTemplateError(
                "unexpected_file",
                "Only document-template.json, logo and letterhead images and images/ are allowed.",
                entry.name,
            )
    source = directory / TEMPLATE_FILE
    if source.is_symlink() or not source.is_file():
        raise DocumentTemplateError("missing_file", f"{TEMPLATE_FILE} is missing.", TEMPLATE_FILE)
    if source.stat().st_size > MAX_JSON_BYTES:
        raise DocumentTemplateError("too_large", f"{TEMPLATE_FILE} is larger than 256 KB.", TEMPLATE_FILE)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DocumentTemplateError(
            "invalid_json", f"{TEMPLATE_FILE} is not valid JSON: {error}", TEMPLATE_FILE
        ) from None
    if not isinstance(data, dict):
        raise DocumentTemplateError("invalid_json", f"{TEMPLATE_FILE} must be an object.", TEMPLATE_FILE)
    choices, ranges, _max, _defaults = _page_rules()
    known = {"name", "description", "page_number_format", *choices, *ranges, *TEXT_LIMITS}
    unknown = sorted(set(data) - known)
    if unknown:
        raise DocumentTemplateError("unknown_key", f"Unknown keys: {', '.join(unknown)}.", TEMPLATE_FILE)
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > NAME_MAX:
        raise DocumentTemplateError(
            "invalid_value", f"name is required, with at most {NAME_MAX} characters.", TEMPLATE_FILE
        )
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > DESCRIPTION_MAX:
        raise DocumentTemplateError(
            "invalid_value", f"description must be text of at most {DESCRIPTION_MAX} characters.", TEMPLATE_FILE
        )
    margins = (*BODY_FIXED, *PAGE)
    images = {}
    for image, names in IMAGE_FILES.items():
        present = [entry for entry in entries if entry.name in names]
        if len(present) > 1:
            raise DocumentTemplateError("unexpected_file", f"Only one {image} image is allowed.", present[1].name)
        if present:
            images[image] = (present[0].name, _image(present[0]))
    header = _text(data, "header_markdown", TEXT_LIMITS["header_markdown"], allowed=margins)
    footer = _text(data, "footer_markdown", TEXT_LIMITS["footer_markdown"], allowed=margins)
    # The body's own fields come from the tables' policies: only the grammar is checked here.
    body = _text(data, "body_markdown", TEXT_LIMITS["body_markdown"], allowed=None)
    text_images = _text_images(directory)
    unused = _citations((header, footer, body), text_images)
    return DocumentTemplatePackage(
        name=" ".join(name.split()),
        description=" ".join(description.split()),
        page=_page(data),
        header_markdown=header,
        footer_markdown=footer,
        body_markdown=body,
        images=images,
        text_images=text_images,
        unused_images=unused,
    )


def _templates(root: Path | str, manifest: dict[str, Any]):
    root = Path(root).resolve()
    for entry in manifest["runtime"].get("document_templates", ()):
        slug, directory = entry["slug"], (root / entry["path"]).resolve()
        if not directory.is_relative_to(root):
            yield (
                slug,
                None,
                DocumentTemplateError("archive", "The template directory escapes the application root.", entry["path"]),
            )
            continue
        try:
            yield slug, read_template_directory(directory), None
        except DocumentTemplateError as error:
            yield slug, None, error


def document_template_problems(root: Path | str, manifest: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """``[(slug, code, message, path)]`` of every declared template; ``[]`` when all are valid."""
    from skeleton_protocol.primitives import _core_floor_at_least

    problems = []
    floor_ok = _core_floor_at_least(manifest["compatibility"]["skeleton"], DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM)
    for slug, package, error in _templates(root, manifest):
        if error is not None:
            problems.append((slug, error.code, str(error), error.path))
        elif package.text_images and not floor_ok:
            problems.append(
                (
                    slug,
                    "core_minimum",
                    "Images in the texts require a core minimum of " + DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM + ".",
                    IMAGES_DIR,
                )
            )
    return problems


def document_template_warnings(root: Path | str, manifest: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """``[(slug, code, message, path)]`` of what does not fail: an image of ``images/`` no text cites."""
    warnings = []
    for slug, package, _error in _templates(root, manifest):
        for name in package.unused_images if package is not None else ():
            warnings.append((slug, "unused_image", f"No text cites model-image:{name}.", package.text_images[name][0]))
    return warnings
