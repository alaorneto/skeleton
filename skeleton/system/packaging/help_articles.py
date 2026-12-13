"""The help articles an app ships (#1278), checked by package build, package doctor and the core.

``runtime.help`` names one directory of the app (``{"root": "help"}``) with:

- ``index.json``: ``categories`` (``id``, ``label``, ``order``) and ``articles`` (``slug``,
  ``title``, ``category``, ``file``, ``summary``, ``keywords``, ``audience``, ``routes``,
  ``order``); any other key is refused, never ignored;
- one Markdown file per article, in the closed dialect of the core
  (:mod:`skeleton.common.markdown`): no HTML, no images, links only ``https://`` or local paths.

The directory holds only ``index.json`` and the ``.md`` files it names: an article is data, never
code, CSS, HTML, an image or a path out of the directory. This module reads it without Django
settings, so it runs where ``package build`` runs; the core reads it again with the same rules
when it builds the catalog (check E071).

A category is shared by every app that declares the same ``id``: the help center shows one
"Primeiros passos" with the articles of each app in it. ``routes`` are route names
(``url_name``, such as ``example_notes:note``) whose page the article explains: the help center
uses them to show the articles about the page the person came from, and never an address.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# runtime.help (docs/extending.md, #1278): help articles of the app, shown by the help center of the instance.
HELP_CORE_MINIMUM = "0.25.0"
INDEX_FILE = "index.json"
MAX_INDEX_BYTES = 256 * 1024
MAX_CATEGORIES = 50
MAX_ARTICLES = 200
MAX_KEYWORDS = 20
MAX_ROUTES = 20
TITLE_MAX = 120
LABEL_MAX = 80
SUMMARY_MAX = 300
KEYWORD_MAX = 40
ORDER_MAX = 10_000
AUDIENCES = ("member", "organization_admin", "platform")
# Directories with a role in the build (skeleton_protocol.limits.INSTANCE_THEME_RESERVED_DIRECTORIES).
RESERVED_DIRECTORIES = ("migrations", "templates", "static", "docs", "wheels")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,59}\Z")
FILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\.md\Z")
ROUTE_KEY = re.compile(r"[a-z][a-z0-9_]{0,63}(?::[a-z0-9][a-z0-9_-]{0,63}){1,3}\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
INDEX_FIELDS = ("categories", "articles")
CATEGORY_FIELDS = ("id", "label", "order")
ARTICLE_FIELDS = ("slug", "title", "category", "file", "summary", "keywords", "audience", "routes", "order")
ARTICLE_REQUIRED = ("slug", "title", "category", "file")
ERROR_CODES = (
    "archive",
    "missing_file",
    "unexpected_file",
    "invalid_json",
    "unknown_key",
    "invalid_value",
    "invalid_markdown",
    "too_large",
)


class HelpPackageError(Exception):
    """A help directory the core refuses; ``code`` is one of ``ERROR_CODES``."""

    def __init__(self, code: str, message: str, path: str = ""):
        super().__init__(message)
        self.code = code
        self.path = path


@dataclass(frozen=True)
class HelpCategoryEntry:
    id: str
    label: str
    order: int


@dataclass(frozen=True)
class HelpArticleEntry:
    slug: str
    title: str
    category: str
    file: str
    summary: str
    keywords: tuple[str, ...]
    audience: str
    routes: tuple[str, ...]
    order: int
    body: str  # Markdown of the dialect; rendered only by skeleton.common.markdown.render_html.


@dataclass(frozen=True)
class HelpPackage:
    categories: tuple[HelpCategoryEntry, ...]
    articles: tuple[HelpArticleEntry, ...]


def validate_runtime_help(value: Any) -> str:
    """The relative directory of ``runtime.help``; raises ``ValueError`` with the reason when invalid."""
    if not isinstance(value, dict) or set(value) != {"root"}:
        raise ValueError("runtime.help requires exactly the key root.")
    root = value["root"]
    if (
        not isinstance(root, str)
        or not root
        or root.startswith("/")
        or "\\" in root
        or any(part in ("", ".", "..") for part in root.split("/"))
    ):
        raise ValueError("runtime.help root must be a relative path inside the application.")
    if root.split("/")[0] in RESERVED_DIRECTORIES:
        raise ValueError("runtime.help root cannot live in migrations, templates, static, docs or wheels.")
    return root


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or len(value) > limit or (required and not value.strip()):
        raise HelpPackageError("invalid_value", f"{name} must be text of 1 to {limit} characters.", INDEX_FILE)
    return " ".join(value.split())


def _order(value: Any, name: str) -> int:
    if type(value) is not int or not 0 <= value <= ORDER_MAX:
        raise HelpPackageError("invalid_value", f"{name} must be an integer from 0 to {ORDER_MAX}.", INDEX_FILE)
    return value


def _object(value: Any, fields: tuple[str, ...], name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HelpPackageError("invalid_value", f"{name} must be an object.", INDEX_FILE)
    unknown = sorted(set(value) - set(fields))
    if unknown:
        raise HelpPackageError("unknown_key", f"{name} has unknown keys: {', '.join(unknown)}.", INDEX_FILE)
    return value


def _categories(values: Any) -> tuple[HelpCategoryEntry, ...]:
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_CATEGORIES:
        raise HelpPackageError("invalid_value", f"categories requires 1 to {MAX_CATEGORIES} entries.", INDEX_FILE)
    result, seen = [], set()
    for value in values:
        entry = _object(value, CATEGORY_FIELDS, "category")
        identifier = entry.get("id")
        if not isinstance(identifier, str) or not SLUG.fullmatch(identifier) or identifier in seen:
            raise HelpPackageError(
                "invalid_value", "category id must be unique, of lowercase letters, digits and hyphens.", INDEX_FILE
            )
        seen.add(identifier)
        result.append(
            HelpCategoryEntry(
                identifier,
                _text(entry.get("label"), "category label", LABEL_MAX),
                _order(entry.get("order", 100), "order"),
            )
        )
    return tuple(result)


def _strings(value: Any, name: str, limit: int, pattern: re.Pattern[str] | None, length: int) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > limit:
        raise HelpPackageError("invalid_value", f"{name} must be a list of at most {limit} entries.", INDEX_FILE)
    result: list[str] = []
    for item in value:
        if pattern is not None:
            if not isinstance(item, str) or not pattern.fullmatch(item):
                raise HelpPackageError("invalid_value", f"{name} has an invalid entry.", INDEX_FILE)
            text = item
        else:
            text = _text(item, name, length)
        if text in result:
            raise HelpPackageError("invalid_value", f"{name} repeats an entry.", INDEX_FILE)
        result.append(text)
    return tuple(result)


def _body(directory: Path, name: str) -> str:
    from skeleton.common.markdown import MAX_SOURCE_LENGTH, MarkdownError, headings

    path = directory / name
    if not path.is_file() or path.is_symlink():
        raise HelpPackageError("missing_file", f"The article file {name} does not exist.", name)
    if path.stat().st_size > MAX_SOURCE_LENGTH * 4:
        raise HelpPackageError("too_large", f"The article file {name} is too large.", name)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise HelpPackageError("invalid_markdown", f"The article file {name} is not UTF-8.", name) from error
    if _CONTROL.search(text) or "\r" in text:
        raise HelpPackageError("invalid_markdown", f"The article file {name} has control characters.", name)
    try:
        headings(text)  # Parses with the dialect: refuses only what the dialect refuses (the length).
    except MarkdownError as error:
        raise HelpPackageError("invalid_markdown", f"The article file {name}: {error}", name) from error
    return text


def _articles(values: Any, categories: set[str], directory: Path) -> tuple[HelpArticleEntry, ...]:
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_ARTICLES:
        raise HelpPackageError("invalid_value", f"articles requires 1 to {MAX_ARTICLES} entries.", INDEX_FILE)
    result, slugs, files = [], set(), set()
    for value in values:
        entry = _object(value, ARTICLE_FIELDS, "article")
        missing = [name for name in ARTICLE_REQUIRED if name not in entry]
        if missing:
            raise HelpPackageError("invalid_value", f"article requires {', '.join(missing)}.", INDEX_FILE)
        slug = entry["slug"]
        if not isinstance(slug, str) or not SLUG.fullmatch(slug) or slug in slugs:
            raise HelpPackageError(
                "invalid_value", "article slug must be unique, of lowercase letters, digits and hyphens.", INDEX_FILE
            )
        slugs.add(slug)
        if entry["category"] not in categories:
            raise HelpPackageError("invalid_value", f"article {slug} names an undeclared category.", INDEX_FILE)
        file = entry["file"]
        if not isinstance(file, str) or not FILE_NAME.fullmatch(file) or file in files:
            raise HelpPackageError(
                "invalid_value", f"article {slug} needs its own .md file directly in the directory.", INDEX_FILE
            )
        files.add(file)
        audience = entry.get("audience", "member")
        if audience not in AUDIENCES:
            raise HelpPackageError("invalid_value", f"article {slug} audience must be one of {AUDIENCES}.", INDEX_FILE)
        result.append(
            HelpArticleEntry(
                slug=slug,
                title=_text(entry["title"], "title", TITLE_MAX),
                category=entry["category"],
                file=file,
                summary=_text(entry.get("summary", ""), "summary", SUMMARY_MAX, required=False),
                keywords=_strings(entry.get("keywords", []), "keywords", MAX_KEYWORDS, None, KEYWORD_MAX),
                audience=audience,
                routes=_strings(entry.get("routes", []), "routes", MAX_ROUTES, ROUTE_KEY, 0),
                order=_order(entry.get("order", 100), "order"),
                body=_body(directory, file),
            )
        )
    return tuple(result)


def read_help_directory(directory: Path | str) -> HelpPackage:
    """The categories and articles of a help directory; raises :class:`HelpPackageError` when invalid."""
    directory = Path(directory)
    if not directory.is_dir() or directory.is_symlink():
        raise HelpPackageError("missing_file", "The help directory does not exist.")
    index = directory / INDEX_FILE
    if not index.is_file() or index.is_symlink():
        raise HelpPackageError("missing_file", f"The help directory has no {INDEX_FILE}.", INDEX_FILE)
    if index.stat().st_size > MAX_INDEX_BYTES:
        raise HelpPackageError("too_large", f"{INDEX_FILE} is too large.", INDEX_FILE)
    try:
        data = json.loads(index.read_bytes().decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise HelpPackageError("invalid_json", f"{INDEX_FILE} is not valid JSON.", INDEX_FILE) from error
    data = _object(data, INDEX_FIELDS, INDEX_FILE)
    categories = _categories(data.get("categories"))
    articles = _articles(data.get("articles"), {category.id for category in categories}, directory)
    declared = {INDEX_FILE, *(article.file for article in articles)}
    for entry in sorted(directory.iterdir()):
        if entry.name not in declared:
            raise HelpPackageError("unexpected_file", f"{entry.name} is not declared in {INDEX_FILE}.", entry.name)
    return HelpPackage(categories, articles)


def help_problems(root: Path | str, manifest: dict[str, Any]) -> list[tuple[str, str, str]]:
    """``[(code, message, path)]`` of the declared help directory; ``[]`` when valid or not declared."""
    value = manifest["runtime"].get("help")
    if value is None:
        return []
    root = Path(root).resolve()
    directory = (root / value["root"]).resolve()
    if not directory.is_relative_to(root):
        return [("archive", "The help directory escapes the application root.", value["root"])]
    try:
        read_help_directory(directory)
    except HelpPackageError as error:
        return [(error.code, str(error), error.path)]
    return []
