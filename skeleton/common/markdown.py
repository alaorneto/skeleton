"""The closed Markdown dialect of formatted text fields (#824). Free of Django.

A formatted field stores Markdown, never HTML: the browser editor (``frontend/src/markdown-editor``)
and this module read it with the same parser family (``markdown-it`` there, ``markdown-it-py``
here) and the same rules, so what the editor shows is what every read-only page renders.

The dialect is CommonMark restricted to named features. Raw HTML, tables, code blocks, setext
headings, autolinks and link references never exist: whatever looks like them stays text, and
every ``<`` or ``&`` typed by a person leaves escaped. A link opens only ``https://`` or a local
path; any other target keeps its label as plain text. The output of :func:`render_html` is
therefore safe to place in a page as is.

Images (#1371) are the one optional feature: :data:`FEATURES` (the default) never has them, so a
field accepts ``![alt](src)`` only when it declares ``"image"``. Even then the source is only the
fixed path of an image of the organization (``/o/<organization>/images/<image>/``, see
:func:`skeleton.common.links.inline_image_ref`), and the caller decides, with ``image_src``,
which of them it draws and at which address; every other image keeps its alternative text as
plain text. A link never points at that path: the image route is cited only as an image.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Literal

from markdown_it import MarkdownIt
from markdown_it.rules_inline.state_inline import Delimiter, StateInline
from markdown_it.token import Token

from .links import inline_image_ref, is_allowed_link, is_local_path, model_image_ref, template_image_ref

__all__ = [
    "ALL_FEATURES",
    "FEATURES",
    "MAX_SOURCE_LENGTH",
    "OPTIONAL_FEATURES",
    "Heading",
    "ImageSource",
    "context_images",
    "MarkdownError",
    "MarkdownTooLong",
    "headings",
    "image_sources",
    "organization_images",
    "render_html",
    "to_plain_text",
    "validate_features",
]

# The order is the order of the editor's toolbar. ``FEATURES`` is the default set (``None``);
# an optional feature exists only where a field names it (#1371).
FEATURES = ("emphasis", "underline", "strike", "code", "heading", "lists", "quote", "link")
OPTIONAL_FEATURES = ("image",)
ALL_FEATURES = FEATURES + OPTIONAL_FEATURES
MAX_SOURCE_LENGTH = 100_000
# Given the stored source of an image, the address to draw, or ``None`` to show its text.
ImageSource = Callable[[str], "str | None"]
MAX_HEADING_LEVEL = 3
LINK_REL = "nofollow noopener noreferrer"
_MAX_NESTING = 20
_FEATURE_RULES = {
    "emphasis": ("emphasis",),
    "underline": ("underline",),
    "strike": ("strikethrough",),
    "code": ("backticks",),
    "heading": ("heading",),
    "lists": ("list",),
    "quote": ("blockquote",),
    "link": ("link",),
    "image": ("image",),
}
IMAGE_ATTRIBUTES = (("loading", "lazy"), ("decoding", "async"))
_ASSET = re.compile(r"^skeleton-asset:[a-z0-9-]{1,64}$")
# Always on: paragraphs, text, line breaks, backslash escapes and entities.
_BASE_RULES = ("paragraph", "text", "newline", "escape", "entity")
_PLUS = 0x2B
# Anchors of headings (#1278): ``secao-`` + an ASCII slug, so they never collide with the ids of a page.
ANCHOR_PREFIX = "secao-"
_ANCHOR_MAX = 60
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Heading:
    """A heading of a text: its level (1 to 3, after clamping), plain text and anchor."""

    level: int
    text: str
    anchor: str


class MarkdownError(ValueError):
    """The text or the requested features are not accepted by the dialect."""


class MarkdownTooLong(MarkdownError):
    """The text is longer than :data:`MAX_SOURCE_LENGTH`."""


def validate_features(features=None) -> tuple[str, ...]:
    """Return the canonical tuple of features (in :data:`ALL_FEATURES` order).

    ``None`` means :data:`FEATURES`, every feature except the optional ones (``image``).
    """
    if features is None:
        return FEATURES
    if isinstance(features, str):
        raise MarkdownError("Markdown features must be a sequence of names, not a string.")
    names = tuple(features)
    unknown = sorted(set(names) - set(ALL_FEATURES))
    if unknown:
        raise MarkdownError("Unknown Markdown feature: " + ", ".join(unknown) + ".")
    if len(set(names)) != len(names):
        raise MarkdownError("Repeated Markdown feature.")
    return tuple(name for name in ALL_FEATURES if name in names)


def organization_images(organization_id) -> ImageSource:
    """The images of one organization, drawn at their own path; any other source is refused.

    The path ``/o/<organization>/images/<image>/`` also answers on the organization's own host
    (``skeleton.tenancy.routing``), and the route authorizes each read: drawing it gives nothing.
    """
    organization = uuid.UUID(str(organization_id))

    def source(src: str) -> str | None:
        # An image of a record, of a document template (#1392) or of an app's model (#1393).
        ref = inline_image_ref(src) or template_image_ref(src) or model_image_ref(src)
        return src if ref is not None and ref[0] == organization else None

    return source


def context_images() -> ImageSource | None:
    """The images of the organization of the current context, for a page of a member; else ``None``.

    Outside an organization (the platform, a job without one), in the portal of external people
    and in a system context, no image is drawn: there the route would answer 404 anyway.
    """
    from .context import current_context

    context = current_context()
    if context.organization_id is None or context.external or context.system:
        return None
    return organization_images(context.organization_id)


def image_sources(text: str, *, features=None) -> tuple[str, ...]:
    """The sources of the images of ``text``, in order and without repeats; empty without ``image``.

    Only sources that the dialect would draw as an image are listed (``![alt](src)`` with an
    accepted target); the caller still checks each one (``inline_image_ref``).
    """
    canonical = validate_features(features)
    if "image" not in canonical:
        return ()
    found: dict[str, None] = {}
    for token in _parser(canonical).parse(_source(text)):
        for child in token.children or ():
            if child.type == "image":
                found.setdefault(str(child.attrGet("src") or ""), None)
    return tuple(found)


def render_html(text: str, *, features=None, anchors: bool = False, image_src: ImageSource | None = None) -> str:
    """Render ``text`` as escaped HTML with only the given features (default: :data:`FEATURES`).

    With ``anchors``, each heading gets the ``id`` that :func:`headings` gives it, for a table of
    contents and links to a topic of the text. The anchor is derived from the heading's own text:
    nothing else of the dialect changes.

    With the ``image`` feature, ``image_src`` decides each image: it receives the stored source
    and gives the address to draw (``<img loading="lazy" decoding="async">``) or ``None``, and
    then only the alternative text is shown. Without ``image_src`` no image is drawn.
    """
    md = _parser(validate_features(features))
    env: dict = {"skeleton_image_src": image_src}
    tokens = md.parse(_source(text), env)
    if anchors:
        for token, heading in _heading_tokens(tokens):
            token.attrSet("id", heading.anchor)
    return md.renderer.render(tokens, md.options, env)


def headings(text: str, *, features=None) -> tuple[Heading, ...]:
    """The headings of ``text`` in order, with unique anchors; empty without the ``heading`` feature."""
    md = _parser(validate_features(features))
    return tuple(heading for _token, heading in _heading_tokens(md.parse(_source(text))))


def _heading_tokens(tokens: list[Token]) -> list[tuple[Token, Heading]]:
    found = []
    used: set[str] = set()
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        inline = tokens[index + 1] if index + 1 < len(tokens) else None
        label = " ".join(_inline_text(inline).split()) if inline is not None else ""
        slug = _slug(label)
        anchor, count = ANCHOR_PREFIX + slug, 1
        while anchor in used:  # The same title twice (or a title that looks like a numbered one).
            count += 1
            anchor = f"{ANCHOR_PREFIX}{slug}-{count}"
        used.add(anchor)
        found.append((token, Heading(int(token.tag[1:]), label, anchor)))
    return found


def _inline_text(token: Token) -> str:
    return "".join(
        child.content for child in token.children or () if child.type in ("text", "code_inline", "softbreak")
    )


def _alt_text(image: Token) -> str:
    """The alternative text of an image without markers, as the renderer writes it in ``alt``."""
    parts = []
    for child in image.children or ():
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type == "image":
            parts.append(_alt_text(child))
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)


def _slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    slug = _NOT_SLUG.sub("-", ascii_text).strip("-")[:_ANCHOR_MAX].strip("-")
    return slug or "topico"


def to_plain_text(text: str, *, features=None) -> str:
    """Return the text without Markdown markers: one line per block, for lists and summaries."""
    md = _parser(validate_features(features))
    lines = []
    for token in md.parse(_source(text)):
        if token.type != "inline":
            continue
        parts = []
        for child in token.children or ():
            if child.type in ("text", "code_inline"):
                parts.append(child.content)
            elif child.type == "image":  # An image is its alternative text.
                parts.append(_alt_text(child))
            elif child.type in ("softbreak", "hardbreak"):
                parts.append(" ")
        line = "".join(parts).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _source(text) -> str:
    if not isinstance(text, str):
        raise MarkdownError("Markdown text must be a string.")
    if len(text) > MAX_SOURCE_LENGTH:
        raise MarkdownTooLong(f"Markdown text is limited to {MAX_SOURCE_LENGTH} characters.")
    return text


class _DialectMarkdown(MarkdownIt):
    def validateLink(self, url: str) -> bool:  # noqa: N802 - markdown-it's name
        return is_allowed_link(url)


@cache
def _parser(features: tuple[str, ...]) -> MarkdownIt:
    md = _DialectMarkdown("zero", {"html": False, "xhtmlOut": False, "breaks": True, "linkify": False})
    md.options["maxNesting"] = _MAX_NESTING
    md.inline.ruler.before("emphasis", "underline", _underline_tokenize)
    md.inline.ruler2.before("emphasis", "underline", _underline_post_process)
    md.core.ruler.push("skeleton_dialect", _dialect_core_rule)
    rules = list(_BASE_RULES)
    for name in features:
        rules.extend(_FEATURE_RULES[name])
    md.disable("underline")  # A rule added to a chain starts enabled; only the features turn it on.
    md.enable(rules)
    return md


def _dialect_core_rule(state) -> None:
    """Clamp heading levels, drop the markup of refused links and decide each image (#1371).

    Images are decided only when rendering (``render_html`` puts ``skeleton_image_src`` in the
    environment); :func:`image_sources` reads them as they were written.
    """
    rendering = "skeleton_image_src" in state.env
    image_src = state.env.get("skeleton_image_src")
    for token in state.tokens:
        if token.type in ("heading_open", "heading_close") and int(token.tag[1:]) > MAX_HEADING_LEVEL:
            token.tag = f"h{MAX_HEADING_LEVEL}"
        if token.type == "inline" and token.children:
            token.children = _filter_links(token.children)
            if rendering:
                token.children = [_decide_image(child, image_src) for child in token.children]


def _allowed_link_target(url: str) -> bool:
    """A link target of the dialect: never the image route, which is cited only as an image."""
    return (
        is_allowed_link(url)
        and inline_image_ref(url) is None
        and template_image_ref(url) is None
        and model_image_ref(url) is None
    )


def _filter_links(children: list[Token]) -> list[Token]:
    kept = []
    refused = []
    for child in children:
        if child.type == "link_open":
            allowed = _allowed_link_target(str(child.attrGet("href") or ""))
            refused.append(not allowed)
            if not allowed:
                continue
            child.attrSet("rel", LINK_REL)
        elif child.type == "link_close":
            if refused.pop():
                continue
        kept.append(child)
    return kept


def _decide_image(child: Token, image_src: ImageSource | None) -> Token:
    if child.type != "image":
        return child
    drawn = image_src(str(child.attrGet("src") or "")) if image_src is not None else None
    # Drawn only at an address of the same origin or a PDF asset in memory, never outside.
    if not isinstance(drawn, str) or not (is_local_path(drawn) or _ASSET.match(drawn)):
        text = Token("text", "", 0)
        text.content = _alt_text(child)
        return text
    child.attrs = {"src": drawn, "alt": ""}
    for name, value in IMAGE_ATTRIBUTES:
        child.attrSet(name, value)
    return child


# ++underline++: the delimiter rules of CommonMark emphasis, as in markdown-it-ins, but
# rendered as <u> (the same rule is written in frontend/src/markdown-editor/dialect.js).
def _underline_tokenize(state: StateInline, silent: bool) -> bool:
    start = state.pos
    if silent or state.src[start] != "+":
        return False
    scanned = state.scanDelims(start, True)
    length = scanned.length
    if length < 2:
        return False
    if length % 2:
        token = state.push("text", "", 0)
        token.content = "+"
        length -= 1
    for _ in range(0, length, 2):
        token = state.push("text", "", 0)
        token.content = "++"
        state.delimiters.append(
            Delimiter(
                marker=_PLUS,
                length=0,
                token=len(state.tokens) - 1,
                end=-1,
                open=scanned.can_open,
                close=scanned.can_close,
            )
        )
    state.pos += scanned.length
    return True


def _underline_token(token: Token, kind: str, nesting: Literal[1, -1]) -> None:
    token.type = kind
    token.tag = "u"
    token.nesting = nesting
    token.markup = "++"
    token.content = ""


def _underline_pairs(state: StateInline, delimiters: list[Delimiter]) -> None:
    lone_markers = []
    for start in delimiters:
        if start.marker != _PLUS or start.end == -1:
            continue
        end = delimiters[start.end]
        _underline_token(state.tokens[start.token], "u_open", 1)
        _underline_token(state.tokens[end.token], "u_close", -1)
        previous = state.tokens[end.token - 1]
        if previous.type == "text" and previous.content == "+":
            lone_markers.append(end.token - 1)
    # An odd run splits as "+" + "++" + "++": move the lone marker after the closing tags.
    while lone_markers:
        index = lone_markers.pop()
        target = index + 1
        while target < len(state.tokens) and state.tokens[target].type == "u_close":
            target += 1
        target -= 1
        if index != target:
            state.tokens[index], state.tokens[target] = state.tokens[target], state.tokens[index]


def _underline_post_process(state: StateInline) -> None:
    _underline_pairs(state, state.delimiters)
    for meta in state.tokens_meta:
        if meta and "delimiters" in meta:
            _underline_pairs(state, meta["delimiters"])
