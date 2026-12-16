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
- ``inline_image_ref``: the organization and the image of the only address an image of formatted
  text may cite (#1371), ``/o/<organization>/images/<image>/``: a fixed path of the route that
  authorizes every read (``skeleton.files``), never an external address or ``data:``. It is only
  text here (R1): ``skeleton.common`` never imports ``skeleton.files``.
"""

from __future__ import annotations

import re
import uuid
from urllib.parse import SplitResult, urlsplit

__all__ = [
    "INLINE_IMAGE_PATH",
    "MODEL_IMAGE_PATH",
    "TEMPLATE_IMAGE_PATH",
    "absolute_url_parts",
    "has_unsafe_characters",
    "inline_image_path",
    "inline_image_ref",
    "is_allowed_link",
    "is_local_path",
    "model_image_path",
    "model_image_ref",
    "template_image_path",
    "template_image_ref",
]

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# The same pattern is written in frontend/src/markdown-editor/dialect.js (INLINE_IMAGE_PATH).
INLINE_IMAGE_PATH = re.compile(rf"^/o/(?P<organization>{_UUID})/images/(?P<image>{_UUID})/$")
# An image of the text of a document template (#1392): material of the template, not of a record.
# Also written in frontend/src/markdown-editor/dialect.js (TEMPLATE_IMAGE_PATH).
TEMPLATE_IMAGE_PATH = re.compile(rf"^/o/(?P<organization>{_UUID})/documents/images/(?P<image>{_UUID})/$")
# An image of a document model an app ships (#1393), shown in one organization: the model's id
# (``<app_id>.<slug>``) and the image's name in the package. Also in dialect.js (MODEL_IMAGE_PATH).
MODEL_IMAGE_PATH = re.compile(
    rf"^/o/(?P<organization>{_UUID})/documents/models/(?P<model>[a-z0-9][a-z0-9._-]{{0,119}})"
    r"/images/(?P<image>[a-z0-9][a-z0-9-]{0,39})/$"
)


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


def inline_image_ref(url: object) -> tuple[uuid.UUID, uuid.UUID] | None:
    """``(organization, image)`` when ``url`` is exactly ``/o/<uuid>/images/<uuid>/`` (lowercase); else ``None``."""
    if not isinstance(url, str):
        return None
    match = INLINE_IMAGE_PATH.match(url)
    if match is None:
        return None
    return uuid.UUID(match["organization"]), uuid.UUID(match["image"])


def inline_image_path(organization_id: object, image_id: object) -> str:
    """The canonical address of an image of formatted text, the one the Markdown stores."""
    return f"/o/{uuid.UUID(str(organization_id))}/images/{uuid.UUID(str(image_id))}/"


def template_image_ref(url: object) -> tuple[uuid.UUID, uuid.UUID] | None:
    """``(organization, image)`` when ``url`` is exactly ``/o/<uuid>/documents/images/<uuid>/``; else ``None``."""
    if not isinstance(url, str):
        return None
    match = TEMPLATE_IMAGE_PATH.match(url)
    if match is None:
        return None
    return uuid.UUID(match["organization"]), uuid.UUID(match["image"])


def template_image_path(organization_id: object, image_id: object) -> str:
    """The address the text of a document template stores for one of its images (#1392)."""
    return f"/o/{uuid.UUID(str(organization_id))}/documents/images/{uuid.UUID(str(image_id))}/"


def model_image_ref(url: object) -> tuple[uuid.UUID, str, str] | None:
    """``(organization, model, image)`` when ``url`` is exactly the route of a model's image (#1393)."""
    if not isinstance(url, str):
        return None
    match = MODEL_IMAGE_PATH.match(url)
    if match is None:
        return None
    return uuid.UUID(match["organization"]), match["model"], match["image"]


def model_image_path(organization_id: object, model_id: str, name: str) -> str:
    """The address an issue in one organization uses for the image ``name`` of the model ``model_id``."""
    path = f"/o/{uuid.UUID(str(organization_id))}/documents/models/{model_id}/images/{name}/"
    if not MODEL_IMAGE_PATH.match(path):
        raise ValueError("Not a model image.")
    return path
