"""Type, size and metadata of a raster image, in pure Python (#1372). Free of Django.

The images of formatted text are served inline, so the core proves each one by its content and
keeps only what draws it. Nothing here decodes pixels: it walks the container (JPEG segments,
PNG chunks, the RIFF chunks of WebP, the header of GIF), reads the width and the height and, for
JPEG, PNG and WebP, writes the same image back without the metadata a camera or an editor
leaves in it (EXIF with GPS, XMP, comments, text chunks), never re-encoding it. The orientation
of a JPEG photo is the one EXIF value kept, alone, so the photo is not shown lying down.

Anything malformed, truncated, unknown or SVG raises :class:`ImageRejected`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

__all__ = ["IMAGE_TYPES", "ImageInfo", "ImageRejected", "inspect", "strip_metadata"]

IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Chunks that draw the image (and APNG's animation); text, EXIF, time and private ones go.
_PNG_KEPT = frozenset(
    {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"pHYs", b"bKGD"}
    | {b"acTL", b"fcTL", b"fdAT"}
)
# Start of frame markers that carry the size (not DHT 0xC4, JPG 0xC8 nor DAC 0xCC).
_JPEG_SOF = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
_WEBP_KEPT = frozenset({b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"})
_ORIENTATION_TAG = 0x0112


class ImageRejected(ValueError):
    """The bytes are not an image the core accepts (unknown, malformed or truncated)."""


@dataclass(frozen=True)
class ImageInfo:
    """What the container says: the proven type and the size as shown (after the orientation)."""

    content_type: str
    width: int
    height: int
    orientation: int = 1

    @property
    def pixels(self) -> int:
        return self.width * self.height


def sniff(data: bytes) -> str | None:
    """The image type proven by the first bytes, or ``None`` (SVG and every text format included)."""
    if data.startswith(_PNG_SIGNATURE):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def inspect(data: bytes) -> ImageInfo:
    """Type and size of ``data``; raises :class:`ImageRejected` if it is not a well-formed image."""
    kind = sniff(data)
    if kind == "image/png":
        _, info = _png(data)
    elif kind == "image/jpeg":
        _, info = _jpeg(data)
    elif kind == "image/webp":
        _, info = _webp(data)
    elif kind == "image/gif":
        info = _gif(data)
    else:
        raise ImageRejected("Not an accepted image.")
    if info.width <= 0 or info.height <= 0:
        raise ImageRejected("The image has no size.")
    return info


def strip_metadata(data: bytes) -> tuple[bytes, ImageInfo]:
    """The same image without metadata (GIF stays as it is) and its :class:`ImageInfo`."""
    kind = sniff(data)
    if kind == "image/png":
        return _png(data)
    if kind == "image/jpeg":
        return _jpeg(data)
    if kind == "image/webp":
        return _webp(data)
    return data, inspect(data)


# ------------------------------------------------------------------------------- PNG


def _png(data: bytes) -> tuple[bytes, ImageInfo]:
    pos = len(_PNG_SIGNATURE)
    out = bytearray(_PNG_SIGNATURE)
    width = height = None
    ended = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ImageRejected("Truncated PNG chunk.")
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data) or not kind.isalpha():
            raise ImageRejected("Malformed PNG chunk.")
        if width is None:
            if kind != b"IHDR" or length != 13:
                raise ImageRejected("PNG without a header.")
            width, height = struct.unpack(">II", data[pos + 8 : pos + 16])
        if kind in _PNG_KEPT:
            out += data[pos:end]
        elif kind[:1].isupper():
            raise ImageRejected("Unknown critical PNG chunk.")
        pos = end
        if kind == b"IEND":
            ended = True
            break  # Whatever follows the end is not part of the image.
    if not ended or width is None or height is None:
        raise ImageRejected("Truncated PNG.")
    return bytes(out), ImageInfo("image/png", width, height)


# ------------------------------------------------------------------------------- JPEG


def _jpeg(data: bytes) -> tuple[bytes, ImageInfo]:
    if not data.startswith(b"\xff\xd8"):
        raise ImageRejected("Not a JPEG.")
    out = bytearray(b"\xff\xd8")
    pos = 2
    width = height = None
    orientation = 1
    scanned = ended = False
    while pos < len(data):
        if data[pos] != 0xFF:
            raise ImageRejected("Malformed JPEG marker.")
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            out += b"\xff\xd9"
            ended = True
            break  # Data after the end (a second image, a trailer) never leaves.
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            out += bytes((0xFF, marker))
            continue
        if pos + 2 > len(data):
            raise ImageRejected("Truncated JPEG segment.")
        (length,) = struct.unpack(">H", data[pos : pos + 2])
        end = pos + length
        if length < 2 or end > len(data):
            raise ImageRejected("Malformed JPEG segment.")
        segment = data[pos + 2 : end]
        keep = True
        if marker in _JPEG_SOF:
            if len(segment) < 5:
                raise ImageRejected("Malformed JPEG frame.")
            height, width = struct.unpack(">HH", segment[1:5])
        elif marker == 0xE1:
            if segment.startswith(b"Exif\x00\x00"):
                orientation = _exif_orientation(segment[6:])
            keep = False  # EXIF (GPS, camera, thumbnail) and XMP.
        elif marker == 0xE0:
            keep = segment.startswith(b"JFIF\x00")
        elif marker == 0xE2:
            keep = segment.startswith(b"ICC_PROFILE\x00")  # The color profile draws the image.
        elif marker == 0xEE:
            keep = segment.startswith(b"Adobe")  # Color transform of CMYK and YCCK images.
        elif 0xE3 <= marker <= 0xEF or marker == 0xFE:
            keep = False  # Other application segments and comments.
        if keep:
            out += bytes((0xFF, marker)) + data[pos:end]
        pos = end
        if marker == 0xDA:
            scanned = True
            scan_end = _entropy_end(data, pos)
            out += data[pos:scan_end]
            pos = scan_end
    if not (scanned and ended) or width is None or height is None:
        raise ImageRejected("Truncated JPEG.")
    if orientation != 1:
        out[2:2] = _exif_with_orientation(orientation)
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    return bytes(out), ImageInfo("image/jpeg", width, height, orientation)


def _entropy_end(data: bytes, pos: int) -> int:
    """Where the coded data of a scan ends: the next marker other than a stuffed byte or a restart."""
    while True:
        found = data.find(b"\xff", pos)
        if found < 0 or found + 1 >= len(data):
            raise ImageRejected("Truncated JPEG scan.")
        following = data[found + 1]
        if following == 0x00 or 0xD0 <= following <= 0xD7 or following == 0xFF:
            pos = found + 1 if following == 0xFF else found + 2
            continue
        return found


def _exif_orientation(tiff: bytes) -> int:
    """The orientation of an EXIF block (1 to 8), 1 when absent or unreadable."""
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        return 1
    order = "<" if tiff[:2] == b"II" else ">"
    try:
        (offset,) = struct.unpack(order + "I", tiff[4:8])
        (count,) = struct.unpack(order + "H", tiff[offset : offset + 2])
        for index in range(count):
            start = offset + 2 + index * 12
            tag, kind, _items = struct.unpack(order + "HHI", tiff[start : start + 8])
            if tag == _ORIENTATION_TAG and kind == 3:
                (value,) = struct.unpack(order + "H", tiff[start + 8 : start + 10])
                return value if 1 <= value <= 8 else 1
    except struct.error:
        return 1
    return 1


def _exif_with_orientation(orientation: int) -> bytes:
    """An APP1 EXIF segment with only the orientation: one entry of IFD0, no other tag."""
    tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + struct.pack(">H", 1)
    tiff += struct.pack(">HHIHH", _ORIENTATION_TAG, 3, 1, orientation, 0) + struct.pack(">I", 0)
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


# ------------------------------------------------------------------------------- WebP


def _webp(data: bytes) -> tuple[bytes, ImageInfo]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ImageRejected("Not a WebP.")
    (riff_size,) = struct.unpack("<I", data[4:8])
    limit = 8 + riff_size
    if limit > len(data) or riff_size < 4:
        raise ImageRejected("Truncated WebP.")
    pos = 12
    chunks = []
    width = height = None
    while pos < limit:
        if pos + 8 > limit:
            raise ImageRejected("Truncated WebP chunk.")
        kind = data[pos : pos + 4]
        (size,) = struct.unpack("<I", data[pos + 4 : pos + 8])
        end = pos + 8 + size + (size & 1)
        if pos + 8 + size > limit:
            raise ImageRejected("Malformed WebP chunk.")
        payload = data[pos + 8 : pos + 8 + size]
        if width is None:
            width, height = _webp_size(kind, payload)
        if kind in _WEBP_KEPT:
            if kind == b"VP8X":
                payload = bytes((payload[0] & ~0x0C,)) + payload[1:]  # No EXIF (0x08) nor XMP (0x04).
            chunks.append(kind + struct.pack("<I", size) + payload + (b"\x00" if size & 1 else b""))
        pos = min(end, limit)
    if width is None or height is None:
        raise ImageRejected("WebP without an image.")
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body, ImageInfo("image/webp", width, height)


def _webp_size(kind: bytes, payload: bytes) -> tuple[int, int]:
    if kind == b"VP8X" and len(payload) >= 10:
        return 1 + int.from_bytes(payload[4:7], "little"), 1 + int.from_bytes(payload[7:10], "little")
    if kind == b"VP8 " and len(payload) >= 10 and payload[3:6] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", payload[6:10])
        return width & 0x3FFF, height & 0x3FFF
    if kind == b"VP8L" and len(payload) >= 5 and payload[0] == 0x2F:
        (bits,) = struct.unpack("<I", payload[1:5])
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise ImageRejected("WebP without a known first chunk.")


# ------------------------------------------------------------------------------- GIF


def _gif(data: bytes) -> ImageInfo:
    if len(data) < 13 or not data.endswith(b"\x3b"):
        raise ImageRejected("Truncated GIF.")
    width, height = struct.unpack("<HH", data[6:10])
    return ImageInfo("image/gif", width, height)
