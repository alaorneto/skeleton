"""Detect a file type from its first bytes and require the extension to agree.

A small signature table in code instead of a dependency: only the types an
``AttachmentPolicy`` can allow are recognized, and anything else is refused.
"""

from __future__ import annotations

from pathlib import PurePath

HEAD_BYTES = 512
EXTENSIONS = {
    "application/pdf": {".pdf"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
    "text/plain": {".txt"},
    "text/csv": {".csv"},
    "application/zip": {".zip"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {".xlsx"},
    # Audio and video (#1463): the voice note and the short video a person sends by a messenger.
    "audio/ogg": {".ogg", ".oga", ".opus"},
    "audio/mpeg": {".mp3"},
    "audio/aac": {".aac"},
    "audio/amr": {".amr"},
    "audio/mp4": {".m4a"},
    "video/mp4": {".mp4"},
    "video/3gpp": {".3gp"},
    # What the browser's MediaRecorder writes in Chrome and Edge (#1467).
    "audio/webm": {".webm", ".weba"},
}
# The ISO base media files (``ftyp`` box) by extension: the brand says little, the extension decides.
MP4_FAMILY = {".m4a": "audio/mp4", ".mp4": "video/mp4", ".3gp": "video/3gpp"}
ZIP_FAMILY = {
    ".zip": "application/zip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
KNOWN_TYPES = frozenset(EXTENSIONS)


def _text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as error:
        # A multi-byte character cut at the end of the sample is still text.
        return error.start >= len(head) - 3
    return True


def detect(head: bytes, filename: str) -> str | None:
    """The MIME type proven by the content and the extension, or None."""
    extension = PurePath(filename).suffix.lower()
    if head.startswith(b"%PDF-"):
        kind = "application/pdf"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "image/png"
    elif head.startswith(b"\xff\xd8\xff"):
        kind = "image/jpeg"
    elif head.startswith((b"GIF87a", b"GIF89a")):
        kind = "image/gif"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        kind = "image/webp"
    elif head.startswith(b"OggS"):
        kind = "audio/ogg"
    elif head.startswith(b"\x1a\x45\xdf\xa3"):
        kind = "audio/webm"  # EBML header: a WebM (Matroska) file.
    elif head.startswith(b"#!AMR\n"):
        kind = "audio/amr"
    elif head[4:8] == b"ftyp":
        kind = MP4_FAMILY.get(extension, "video/mp4")
    elif len(head) > 1 and head[0] == 0xFF and head[1] & 0xF6 == 0xF0:
        kind = "audio/aac"  # ADTS frame: sync, MPEG-4 or MPEG-2, layer 0.
    elif head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x06):
        kind = "audio/mpeg"
    elif head.startswith(b"PK\x03\x04"):
        kind = ZIP_FAMILY.get(extension, "application/zip")
    elif _text(head) and extension in {".txt", ".csv"}:
        kind = "text/csv" if extension == ".csv" else "text/plain"
    else:
        return None
    return kind if extension in EXTENSIONS[kind] else None
