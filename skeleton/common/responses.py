"""Headers of private downloads: safe types, ``Content-Disposition`` and the protective headers.

The detached download itself (``DetachedFileResponse``) lives with the storage it reads, in
``skeleton.files.responses`` (#927).
"""

from __future__ import annotations

from urllib.parse import quote

from django.http import HttpResponse

SAFE_TYPES = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "text/plain",
        "text/csv",
        "application/zip",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
)


def content_disposition(filename: str) -> str:
    fallback = "".join(
        char if char.isascii() and char.isprintable() and char not in '"\\;' else "_" for char in filename
    )
    return f"attachment; filename=\"{fallback or 'download'}\"; filename*=UTF-8''{quote(filename)}"


def protect(response: HttpResponse, *, filename: str) -> HttpResponse:
    """Headers that keep any file from executing in the browser; always a download, never inline."""
    response["Content-Disposition"] = content_disposition(filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response
