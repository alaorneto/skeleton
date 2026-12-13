"""URL rules written once (#979): links in content and the shape of an absolute URL.

Each policy keeps its own decision (which hosts a redirect may reach, which address is an
organization's site); what lives here is only what they used to repeat:

- ``is_allowed_link``: a link in Markdown or in a page of blocks is ``https://`` with a host or a
  local path (``/…``), never ``//host``, a backslash or a control character.
- ``is_local_path``: an address on the same origin (``/…``), for what must never lead to another
  site, such as a result of the global search (#1245).
- ``absolute_url_parts``: the parts of an absolute URL with a host and no credentials, after
  refusing a backslash and control characters, the tricks that make a browser and a parser
  disagree on the host. The caller still checks the scheme and the host it accepts.
"""

from __future__ import annotations

from urllib.parse import SplitResult, urlsplit

__all__ = ["absolute_url_parts", "has_unsafe_characters", "is_allowed_link", "is_local_path"]


def has_unsafe_characters(url: str) -> bool:
    """A backslash or an ASCII control character (``\\x00``-``\\x1f`` and ``\\x7f``)."""
    return any(ord(character) < 0x20 or ord(character) == 0x7F or character == "\\" for character in url)


def is_allowed_link(url: str) -> bool:
    """``https://`` with a host, or a local path (``/…``, never ``//`` nor a backslash)."""
    if any(ord(character) < 0x20 or character == "\\" for character in url):
        return False
    if url.startswith("/"):
        return not url.startswith("//")
    if url[:8].lower() != "https://":
        return False
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:
        return False


def is_local_path(url: object) -> bool:
    """A path on the same origin: ``/…`` with no scheme, host, ``//``, backslash or control character."""
    if not isinstance(url, str) or not url.startswith("/") or url.startswith("//") or has_unsafe_characters(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return not parts.scheme and not parts.netloc


def absolute_url_parts(url: object) -> SplitResult | None:
    """The parts of ``url`` when it is an absolute URL with a host and no ``user@``; ``None`` otherwise."""
    if not isinstance(url, str) or not url or has_unsafe_characters(url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if not parts.netloc or "@" in parts.netloc:
        return None
    return parts
