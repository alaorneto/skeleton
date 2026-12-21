"""The landing page package, format 1 (#1471): ``landing.json``, ``index.html``, CSS, JavaScript, images, fonts.

``read_landing_archive(data)`` and ``read_landing_directory(path)`` return an immutable
``LandingSource`` with everything validated, or raise ``LandingError(code, path, line, item)``.
Nothing is written here and no file name becomes a disk path.

The page is real HTML with its own CSS and JavaScript. What keeps it away from the session is how
it is served (``skeleton.web.landing``: a sandboxed, opaque origin), not this module. Here the page
is checked for what would break under that policy (inline scripts, ``on*`` handlers, other sites'
files) or let a value become code (a text at the start of an address), and every reference to a
file of the package is rewritten to its public address, versioned by the digest of the content.

This module never imports Django: it also runs inside ``package build``/``package doctor``.
``docs/landing-pages.md`` documents the format; ``ERROR_CODES`` lists every code a surface translates.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any, NoReturn

from skeleton.appearance.package_format import (
    FONT_MAX_BYTES,
    ThemePackageError,
    _allowed_path,
    _strict_object,
    _valid_woff2,
    archive_files,
    directory_files,
)
from skeleton.appearance.svg_validation import MAX_BYTES as SVG_MAX_BYTES
from skeleton.appearance.svg_validation import svg_problem
from skeleton.common.landing_template import Marker, Node, TemplateProblem, compile_template
from skeleton.common.links import is_allowed_link
from skeleton.files.sniffing import HEAD_BYTES, detect
from skeleton.system.packaging.limits import STABLE_ID
from skeleton.versioning import normalize_version, validate_specifier, version_satisfies

__all__ = [
    "ERROR_CODES",
    "FIELD_KINDS",
    "FORMAT",
    "MAX_ARCHIVE_BYTES",
    "SCOPES",
    "LandingError",
    "LandingField",
    "LandingFile",
    "LandingSource",
    "assets_base",
    "check_landing_core",
    "clean_value",
    "compile_page",
    "fields_from",
    "landing_from_files",
    "landing_schema",
    "read_landing_archive",
    "read_landing_directory",
]

FORMAT = 1
MANIFEST = "landing.json"
PAGE = "index.html"
MAX_ARCHIVE_BYTES = 12 * 1024 * 1024
MAX_UNPACKED_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 120
MAX_MANIFEST_BYTES = 32 * 1024
MAX_HTML_BYTES = 128 * 1024
MAX_CODE_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_FIELDS = 40
SCOPES = ("platform", "organization")
FIELD_KINDS = ("line", "text", "url", "email", "phone", "bool", "package")
KIND_LENGTH = {"line": 300, "text": 2000, "url": 500, "email": 254, "phone": 40, "package": 64}
RASTER = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
CODE = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}
CODE[".mjs"] = CODE[".js"]
ERROR_CODES = (
    "archive",
    "too_large",
    "too_many_files",
    "unexpected_file",
    "missing_manifest",
    "manifest_json",
    "manifest_field",
    "unknown_field",
    "format",
    "id",
    "version",
    "text_field",
    "publisher",
    "compatibility",
    "scopes",
    "fields",
    "field_name",
    "field_kind",
    "field_default",
    "missing_page",
    "not_text",
    "file_size",
    "file_type",
    "svg",
    "font_file",
    "structure",
    "html",
    "forbidden_tag",
    "forbidden_attribute",
    "inline_script",
    "inline_handler",
    "reference",
    "external_reference",
    "link",
    "marker_place",
    "marker_syntax",
    "marker_unknown",
    "marker_kind",
    "marker_unclosed",
    "marker_limit",
    "css_reference",
    "css_import",
    "incompatible_core",
)
FIELDS = ("format", "id", "version", "name", "description", "publisher", "compatibility", "scopes", "fields")
REQUIRED = ("format", "id", "version", "name", "compatibility", "scopes")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTROL_MULTILINE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"[0-9+().\- ]*")
_SLUG = re.compile(r"[A-Za-z0-9_-]*")

# ----------------------------------------------------------------------------- the names a page may use

PACKAGE_NAMES: Mapping[str, Marker] = {
    "code": Marker("text"),
    "name": Marker("text"),
    "description": Marker("text"),
    "price": Marker("text"),
    "price_symbol": Marker("text"),
    "price_amount": Marker("text"),
    "free": Marker("flag"),
    "members": Marker("text"),
    "storage": Marker("text"),
    "is_default": Marker("flag"),
    "signup_url": Marker("url"),
    "apps": Marker("section", {"app_name": Marker("text")}),
}
CORE_NAMES: Mapping[str, Marker] = {
    "product_name": Marker("text"),
    "organization_name": Marker("text"),
    "site_name": Marker("text"),
    "year": Marker("text"),
    "site_url": Marker("url"),
    "login_url": Marker("url"),
    "logo_url": Marker("url"),
    "logo_dark_url": Marker("url"),
    # The self-service signup (#1474): false and empty while it is off or on an organization's page.
    "signup": Marker("flag"),
    "signup_url": Marker("url"),
    "packages": Marker("section", PACKAGE_NAMES),
    "addons": Marker("section", PACKAGE_NAMES),
}


class LandingError(ValueError):
    """A package that cannot be used: ``code`` is one of ``ERROR_CODES``.

    ``path`` is the file inside the package, ``line`` 1-based, ``item`` the field, tag, attribute
    or reference. ``detail`` is technical text for the author console only.
    """

    def __init__(self, code: str, *, path: str = "", line: int = 0, item: str = "", detail: str = ""):
        super().__init__(f"{code} {path}:{line} {item}".strip())
        self.code = code
        self.path = path
        self.line = line
        self.item = item[:120]
        self.detail = detail


@dataclass(frozen=True, slots=True)
class LandingField:
    """A value the administrator fills without code: its name is the marker of the page."""

    name: str
    kind: str
    label: str
    help_text: str = ""
    max_length: int = 0
    default: Any = ""


@dataclass(frozen=True, slots=True)
class LandingFile:
    path: str
    mime: str
    sha256: str
    size: int
    content: bytes = b""


@dataclass(frozen=True, slots=True)
class LandingSource:
    id: str
    version: str
    name: str
    description: str
    publisher: str
    compatibility: str
    scopes: tuple[str, ...]
    fields: tuple[LandingField, ...]
    html: str
    files: tuple[LandingFile, ...]
    manifest: dict[str, Any] = field(hash=False, compare=False)
    digest: str = ""


def _fail(code: str, **kwargs: Any) -> NoReturn:
    raise LandingError(code, **kwargs)


def assets_base(digest: str) -> str:
    """Where the files of this exact content are served: another content is another address."""
    return f"/brand/landing/{digest[:16]}/"


# ----------------------------------------------------------------------------- the manifest


def _manifest(files: Mapping[str, bytes]) -> dict[str, Any]:
    raw = files.get(MANIFEST)
    if raw is None:
        _fail("missing_manifest")
    if len(raw) > MAX_MANIFEST_BYTES:
        _fail("manifest_json", path=MANIFEST)
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_strict_object)
    except (UnicodeDecodeError, ValueError) as error:
        raise LandingError("manifest_json", path=MANIFEST, detail=str(error)) from error
    if not isinstance(value, dict):
        _fail("manifest_json", path=MANIFEST)
    return value


def _known(value: Any, allowed: tuple[str, ...], name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail("manifest_field", path=MANIFEST, item=name)
    unknown = sorted(set(value) - set(allowed), key=str)
    if unknown:
        _fail("unknown_field", path=MANIFEST, item=f"{name}.{unknown[0]}" if name else str(unknown[0]))
    return value


def _line(value: Any, limit: int, item: str, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or _CONTROL.search(value):
        _fail("text_field", path=MANIFEST, item=item)
    text = value.strip()
    if len(text) > limit or (required and not text):
        _fail("text_field", path=MANIFEST, item=item)
    return text


def clean_value(spec: LandingField, value: Any) -> tuple[Any, str]:
    """``(normalized value, "")``, or ``(default, problem)`` when ``value`` does not fit the field.

    Problems: ``type``, ``control``, ``length``, ``url``, ``email``, ``phone`` and ``package``. An
    empty value always fits: the page hides what depends on it.
    """
    if spec.kind == "bool":
        return (value, "") if isinstance(value, bool) else (bool(spec.default), "type")
    if not isinstance(value, str):
        return spec.default, "type"
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if (_CONTROL_MULTILINE if spec.kind == "text" else _CONTROL).search(text):
        return spec.default, "control"
    if len(text) > (spec.max_length or KIND_LENGTH[spec.kind]):
        return spec.default, "length"
    if text:
        if spec.kind == "url" and (not is_allowed_link(text) or any(char.isspace() for char in text)):
            return spec.default, "url"
        if spec.kind == "email" and not _EMAIL.fullmatch(text):
            return spec.default, "email"
        if spec.kind == "phone" and not _PHONE.fullmatch(text):
            return spec.default, "phone"
        if spec.kind == "package" and not _SLUG.fullmatch(text):
            return spec.default, "package"
    return text, ""


def _derived(name: str, kind: str) -> tuple[str, ...]:
    """The extra names a field brings: the digits of a phone, the code of a package."""
    return {"phone": (f"{name}_digits",), "package": (f"{name}_code",)}.get(kind, ())


def fields_from(entries: Any) -> tuple[LandingField, ...]:
    """The declared fields of a manifest, validated (also when reading a stored manifest again)."""
    if not isinstance(entries, list) or len(entries) > MAX_FIELDS:
        _fail("fields", path=MANIFEST)
    taken = set(CORE_NAMES)
    found = []
    for entry in entries:
        entry = _known(entry, ("name", "kind", "label", "help", "max_length", "default"), "fields[]")
        name, kind = entry.get("name"), entry.get("kind")
        if not isinstance(kind, str) or kind not in FIELD_KINDS:
            _fail("field_kind", path=MANIFEST, item=str(name))
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            _fail("field_name", path=MANIFEST, item=str(name))
        names = {name, *_derived(name, kind)}
        if names & taken:
            _fail("field_name", path=MANIFEST, item=name)
        taken |= names
        ceiling = KIND_LENGTH.get(kind, 0)
        length = entry.get("max_length", ceiling)
        if type(length) is not int or not (0 if kind == "bool" else 1) <= length <= ceiling:
            _fail("field_kind", path=MANIFEST, item=f"{name}.max_length")
        empty: Any = False if kind == "bool" else ""
        label = _line(entry.get("label"), 80, f"{name}.label", required=True)
        help_text = _line(entry.get("help"), 200, f"{name}.help")
        spec = LandingField(name, kind, label, help_text, length, empty)
        default, problem = clean_value(spec, entry.get("default", empty))
        if problem:
            _fail("field_default", path=MANIFEST, item=name)
        found.append(LandingField(name, kind, label, help_text, length, default))
    return tuple(found)


def landing_schema(fields: tuple[LandingField, ...]) -> dict[str, Marker]:
    """Every name the page may use: the core's and the declared fields'."""
    schema = dict(CORE_NAMES)
    kinds = {"bool": Marker("flag"), "url": Marker("url"), "package": Marker("section", PACKAGE_NAMES)}
    for spec in fields:
        schema[spec.name] = kinds.get(spec.kind, Marker("text"))
        for name in _derived(spec.name, spec.kind):
            schema[name] = Marker("text")
    return schema


def _header(manifest: dict[str, Any]) -> dict[str, Any]:
    _known(manifest, FIELDS, "")
    missing = [name for name in REQUIRED if name not in manifest]
    if missing:
        _fail("manifest_field", path=MANIFEST, item=missing[0])
    if type(manifest["format"]) is not int or manifest["format"] != FORMAT:
        _fail("format", path=MANIFEST)
    identity, publisher = manifest["id"], manifest.get("publisher")
    if not isinstance(identity, str) or not STABLE_ID.fullmatch(identity):
        _fail("id", path=MANIFEST)
    if publisher is not None and (not isinstance(publisher, str) or not STABLE_ID.fullmatch(publisher)):
        _fail("publisher", path=MANIFEST)
    try:
        normalize_version(manifest["version"])
    except (TypeError, ValueError) as error:
        raise LandingError("version", path=MANIFEST) from error
    compatibility = _known(manifest["compatibility"], ("skeleton",), "compatibility")
    try:
        specifier = validate_specifier(compatibility.get("skeleton"))
    except (TypeError, ValueError) as error:
        raise LandingError("compatibility", path=MANIFEST) from error
    scopes = manifest["scopes"]
    if (
        not isinstance(scopes, list)
        or not scopes
        or any(not isinstance(scope, str) or scope not in SCOPES for scope in scopes)
        or len(set(scopes)) != len(scopes)
    ):
        _fail("scopes", path=MANIFEST)
    return {
        "format": FORMAT,
        "id": identity,
        "version": manifest["version"],
        "name": _line(manifest["name"], 80, "name", required=True),
        "description": _line(manifest.get("description"), 300, "description"),
        "publisher": publisher or "",
        "compatibility": {"skeleton": specifier},
        "scopes": [scope for scope in SCOPES if scope in scopes],
    }


# ----------------------------------------------------------------------------- the page

FORBIDDEN_TAGS = frozenset({"iframe", "frame", "frameset", "object", "embed", "applet", "base", "form", "portal"})
FORBIDDEN_ATTRIBUTES = frozenset({"srcdoc", "formaction", "action", "ping", "manifest", "background", "http-equiv"})
FILE_ATTRIBUTES = frozenset({"src", "poster", "data-src"})
LINK_FILES = frozenset({"stylesheet", "icon", "apple-touch-icon", "preload", "modulepreload", "mask-icon"})
LINK_ADDRESSES = frozenset({"canonical", "alternate", "author", "license"})
SOCIAL_IMAGES = frozenset({"og:image", "og:image:url", "og:image:secure_url", "twitter:image"})
_ATTRIBUTE = re.compile(r"""([^\s"'<>/=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+))?""")
_FIXED_ADDRESS = re.compile(r"(?:mailto:|tel:|sms:|https://[A-Za-z0-9.-]+/|#|/(?![/\\]))")
_MARKER = re.compile(r"\{\{")
_ONE_MARKER = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)"']*))\s*\)""", re.IGNORECASE)


class _Page(HTMLParser):
    """Walks the page once: refuses what the policy blocks, rewrites the references to files."""

    def __init__(self, source: str, files: Collection[str], base: str):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.names = files
        self.base = base
        self.starts = [0]
        for index, char in enumerate(source):
            if char == "\n":
                self.starts.append(index + 1)
        self.edits: list[tuple[int, int, str]] = []
        self.seen: dict[str, int] = {}
        self.doctype = False
        self.language = False
        self.raw_tag = ""

    # -- helpers

    @property
    def line(self) -> int:
        return self.getpos()[0]

    def refuse(self, code: str, item: str = "") -> NoReturn:
        _fail(code, path=PAGE, line=self.line, item=item)

    def file(self, value: str) -> str:
        """The public address of a file of the package cited by the page."""
        path, sign, rest = _split(value)
        if _is_external(value):
            self.refuse("external_reference", value)
        name = posixpath.normpath(path) if path else ""
        if not path or name.startswith("..") or name not in self.names:
            self.refuse("reference", value)
        return f"{self.base}{name}{sign}{rest}"

    def address(self, value: str) -> str:
        """A link: a fixed start, or a marker of kind ``url`` (checked when the page is compiled)."""
        text = value.strip()
        marker = _ONE_MARKER.match(text)
        if marker is not None:
            return "{{&" + marker.group(1) + "}}" + text[marker.end() :]
        if _MARKER.search(text) and not _FIXED_ADDRESS.match(text):
            self.refuse("marker_place", text)
        if text and not _FIXED_ADDRESS.match(text) and not is_allowed_link(text):
            self.refuse("link", text)
        if "\\" in text or _CONTROL.search(text):
            self.refuse("link", text)
        return text

    def image(self, value: str) -> str:
        text = value.strip()
        if text.startswith("data:image/") and not _MARKER.search(text):
            return text
        if _ONE_MARKER.fullmatch(text):
            return self.address(text)
        if _MARKER.search(text):
            self.refuse("marker_place", text)
        return self.file(text)

    def candidates(self, value: str) -> str:
        found = []
        for candidate in value.split(","):
            parts = candidate.split()
            if not parts or len(parts) > 2:
                self.refuse("reference", value)
            found.append(" ".join([self.image(parts[0]), *parts[1:]]))
        return ", ".join(found)

    # -- attributes

    def rewritten(self, tag: str, name: str, value: str, values: Mapping[str, str]) -> str:
        if name in ("srcset", "imagesrcset"):
            return self.candidates(value)
        if name in FILE_ATTRIBUTES:
            return self.image(value) if tag != "script" else self.file(value.strip())
        if name in ("href", "xlink:href"):
            if tag in ("a", "area"):
                return self.address(value)
            if tag == "link":
                rel = set(values.get("rel", "").lower().split())
                if rel & LINK_FILES and rel <= LINK_FILES | {"shortcut"}:
                    return self.image(value) if rel & {"icon", "apple-touch-icon"} else self.file(value.strip())
                if rel and rel <= LINK_ADDRESSES:
                    return self.address(value)
                self.refuse("forbidden_attribute", f"link rel={values.get('rel', '')}")
            if value.strip().startswith("#") and not _MARKER.search(value):
                return value
            return self.image(value)
        if tag == "meta" and name == "content":
            subject = (values.get("property") or values.get("name") or "").lower()
            if subject in SOCIAL_IMAGES and not value.startswith("https://"):
                return "{{&site_url}}" + self.file(value.strip())
        if name == "style":
            if _MARKER.search(value):
                self.refuse("marker_place", "style")
            _css_references(value, None, PAGE, self.line)
        return value

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raw = self.get_starttag_text() or ""
        line, column = self.getpos()
        start = self.starts[line - 1] + column
        if "{{" in tag or "{" in tag:
            self.refuse("marker_place", tag)
        if tag in FORBIDDEN_TAGS:
            self.refuse("forbidden_tag", tag)
        self.seen[tag] = self.seen.get(tag, 0) + 1
        offset = 1 + len(tag)
        found = []
        for match in _ATTRIBUTE.finditer(raw, offset, len(raw) - 1):
            quoted = match.group(2)
            value = "" if quoted is None else unescape(quoted[1:-1] if quoted[0] in "\"'" else quoted)
            if "{" in match.group(1) or "}" in match.group(1) or (quoted and quoted[0] not in "\"'" and "{{" in quoted):
                self.refuse("marker_place", match.group(1))
            found.append((match, match.group(1).lower(), value))
        if [name for _, name, _ in found] != [name for name, _ in attrs]:
            self.refuse("html", tag)
        values = {name: value for _, name, value in found}
        self.element(tag, values)
        for match, name, value in found:
            if name.startswith("on"):
                self.refuse("inline_handler", f"{tag} {name}")
            if name in FORBIDDEN_ATTRIBUTES:
                self.refuse("forbidden_attribute", f"{tag} {name}")
            new = self.rewritten(tag, name, value, values)
            if new != value and match.group(2) is not None:
                begin, end = match.span(2)
                # The internal marker keeps its sign; everything else stays escaped as it was.
                self.edits.append((start + begin, start + end, f'"{escape(new).replace("{{&amp;", "{{&")}"'))
        if tag == "body":
            self.edits.append((start + len(raw), start + len(raw), "{{@preview}}"))
        self.raw_tag = tag if tag in ("script", "style") else ""

    def element(self, tag: str, values: Mapping[str, str]) -> None:
        if tag == "script" and not values.get("src"):
            self.refuse("inline_script", tag)
        if tag == "input" and values.get("type", "").strip().lower() == "password":
            self.refuse("forbidden_tag", "input type=password")
        if tag == "html" and values.get("lang"):
            self.language = True

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.raw_tag = ""

    def handle_endtag(self, tag: str) -> None:
        if "{" in tag:
            self.refuse("marker_place", tag)
        self.raw_tag = ""

    def handle_data(self, data: str) -> None:
        if self.raw_tag == "script" and data.strip():
            self.refuse("inline_script", "script")
        if self.raw_tag == "style":
            if "{{" in data:
                self.refuse("marker_place", "style")
            _css_references(data, None, PAGE, self.line)

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower() == "doctype html":
            self.doctype = True

    # -- result

    def result(self) -> str:
        self.feed(self.source)
        self.close()
        missing = [name for name in ("html", "head", "title", "body") if self.seen.get(name) != 1]
        if self.seen.get("title", 0) > 1 and "svg" in self.seen:  # An inline SVG has titles of its own.
            missing = [name for name in missing if name != "title"]
        if missing or not self.doctype or not self.language:
            _fail("structure", path=PAGE, item=missing[0] if missing else "lang" if self.doctype else "doctype")
        out, position = [], 0
        for begin, end, text in self.edits:
            out += [self.source[position:begin], text]
            position = end
        return "".join([*out, self.source[position:]])


def _split(value: str) -> tuple[str, str, str]:
    """``(path, "?" or "#" or "", rest)`` of a reference."""
    match = re.search(r"[?#]", value)
    return (value, "", "") if match is None else (value[: match.start()], match.group(0), value[match.end() :])


def _is_external(value: str) -> bool:
    return value.startswith(("/", "\\")) or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", value) is not None


def _css_references(text: str, files: Collection[str] | None, path: str, first_line: int = 1) -> None:
    """Every ``url()`` names a file of the package (relative to the CSS), a fragment or a ``data:`` image.

    ``files`` is ``None`` for CSS written in the page: its addresses are relative to the site, so
    only fragments and ``data:`` work there.
    """
    blanked = _CSS_COMMENT.sub(lambda match: "\n" * match.group(0).count("\n"), text)

    def line(index: int) -> int:
        return first_line + blanked.count("\n", 0, index)

    found = re.search(r"@import", blanked, re.IGNORECASE)
    if found is not None:
        _fail("css_import", path=path, line=line(found.start()), item="@import")
    for match in _CSS_URL.finditer(blanked):
        value = next((group for group in match.groups() if group is not None), "").strip()
        if value.startswith("#") or value.lower().startswith("data:image/"):
            continue
        name = posixpath.normpath(posixpath.join(posixpath.dirname(path), _split(value)[0]))
        if files is None or _is_external(value) or name.startswith("..") or name not in files:
            _fail("css_reference", path=path, line=line(match.start()), item=value)


def compile_page(html: str, files: Collection[str], fields: tuple[LandingField, ...], base: str) -> tuple[Node, ...]:
    """The nodes of the page, with every file at ``base``; ``LandingError`` otherwise."""
    schema = landing_schema(fields)
    try:
        compile_template(html, schema)  # The author's own markers, before the internal ones exist.
        return compile_template(_Page(html, files, base).result(), schema, internal=True)
    except TemplateProblem as problem:
        raise LandingError(problem.code, path=PAGE, line=problem.line, item=problem.item) from None


# ----------------------------------------------------------------------------- the files


def _text(content: bytes, path: str) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise LandingError("not_text", path=path) from error


def _checked_file(path: str, content: bytes, names: Collection[str]) -> LandingFile:
    suffix = PurePosixPath(path).suffix
    limit = {".svg": SVG_MAX_BYTES, ".woff2": FONT_MAX_BYTES}.get(
        suffix, MAX_CODE_BYTES if suffix in CODE else MAX_IMAGE_BYTES
    )
    if len(content) > limit:
        _fail("file_size", path=path, item=str(limit // 1024))
    if suffix in CODE:
        text = _text(content, path)
        if suffix == ".css":
            _css_references(text, names, path)
        mime = CODE[suffix]
    elif suffix == ".svg":
        problem = svg_problem(content)
        if problem is not None:
            _fail("svg", path=path, item=problem.code)
        mime = "image/svg+xml"
    elif suffix == ".woff2":
        if not _valid_woff2(content):
            _fail("font_file", path=path)
        mime = "font/woff2"
    else:
        mime = RASTER.get(suffix, "")
        if not mime or detect(content[:HEAD_BYTES], path) != mime:
            _fail("file_type", path=path)
    return LandingFile(path, mime, hashlib.sha256(content).hexdigest(), len(content), content)


def _note(path: str) -> bool:
    """A file for people, never served: the README and the licences."""
    return path == "README.md" or path.startswith("LICENSES/")


def landing_from_files(files: Mapping[str, bytes]) -> LandingSource:
    """The package made of ``files`` (path → bytes), validated."""
    manifest = _manifest(files)
    for path in files:
        if not _allowed_path(path):
            _fail("unexpected_file", path=path[:200])
    header = _header(manifest)
    fields = fields_from(manifest.get("fields", []))
    if PAGE not in files:
        _fail("missing_page")
    if len(files[PAGE]) > MAX_HTML_BYTES:
        _fail("file_size", path=PAGE, item=str(MAX_HTML_BYTES // 1024))
    html = _text(files[PAGE], PAGE).replace("\r\n", "\n")
    served = sorted(path for path in files if path not in (MANIFEST, PAGE) and not _note(path))
    checked = tuple(_checked_file(path, files[path], served) for path in served)
    canonical = {**header, "fields": [_field_entry(spec) for spec in fields]}
    hasher = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    hasher.update(f"{PAGE}\0{hashlib.sha256(html.encode()).hexdigest()}\n".encode())
    for item in checked:
        hasher.update(f"{item.path}\0{item.sha256}\n".encode())
    digest = hasher.hexdigest()
    compile_page(html, served, fields, assets_base(digest))
    return LandingSource(
        id=header["id"],
        version=header["version"],
        name=header["name"],
        description=header["description"],
        publisher=header["publisher"],
        compatibility=header["compatibility"]["skeleton"],
        scopes=tuple(header["scopes"]),
        fields=fields,
        html=html,
        files=checked,
        manifest=canonical,
        digest=digest,
    )


def _field_entry(spec: LandingField) -> dict[str, Any]:
    entry = {"name": spec.name, "kind": spec.kind, "label": spec.label, "help": spec.help_text}
    return {**entry, "max_length": spec.max_length, "default": spec.default}


def _as_landing_error(error: ThemePackageError) -> LandingError:
    return LandingError(error.code, path=error.path, line=error.line, item=error.item, detail=error.detail)


def read_landing_archive(data: bytes) -> LandingSource:
    """The package in the bytes of a zip, validated; ``LandingError`` otherwise."""
    try:
        files = archive_files(
            data, max_bytes=MAX_ARCHIVE_BYTES, max_unpacked=MAX_UNPACKED_BYTES, max_members=MAX_MEMBERS
        )
    except ThemePackageError as error:
        raise _as_landing_error(error) from error
    return landing_from_files(files)


def read_landing_directory(path: str | os.PathLike[str]) -> LandingSource:
    """The package in a directory (a page an app ships, or a source tree), with the same rules."""
    try:
        files = directory_files(path, max_unpacked=MAX_UNPACKED_BYTES, max_members=MAX_MEMBERS)
    except ThemePackageError as error:
        raise _as_landing_error(error) from error
    return landing_from_files(files)


def check_landing_core(source: LandingSource, version: str | None) -> None:
    """``incompatible_core`` when the installed core is outside the range of the package."""
    if not version or not version_satisfies(version, source.compatibility):
        _fail("incompatible_core", path=MANIFEST)
