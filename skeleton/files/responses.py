"""Responses that stream only after the tenant transaction has committed.

The tenant middleware refuses streaming responses inside its database context. A download view
authorizes inside the context and returns a ``DetachedFileResponse`` holding only ready values
(object key, file name, type); the middleware turns it into the real response after the context
ended (it looks only at ``detached`` and ``materialize()``), so streaming the bytes never holds
the transaction. Moved here from ``skeleton.common.responses`` (#927): it reads the storage.
"""

from __future__ import annotations

from django.conf import settings
from django.http import FileResponse, HttpResponse, HttpResponseNotModified, HttpResponseRedirect

from skeleton.common.responses import SAFE_TYPES, protect


class DetachedFileResponse(HttpResponse):
    """A placeholder carrying ready values; ``materialize()`` runs after the tenant context.

    It touches no tenant data: the only lookup is ``storage_for_key``, which may read the global
    (cached) storage location of the key's organization (#705, #903).
    """

    detached = True

    def __init__(self, *, storage_key: str, filename: str, content_type: str):
        super().__init__(status=200)
        self.storage_key = storage_key
        self.filename = filename
        self.file_type = content_type if content_type in SAFE_TYPES else "application/octet-stream"

    def materialize(self) -> HttpResponse:
        from skeleton.files import storage

        accel = getattr(settings, "SKELETON_FILES_ACCEL", "")
        if accel and storage.storage_for_key(self.storage_key) is not storage.private_storage():
            accel = ""  # The web server reaches only the instance's local storage (#705).
        if accel == "nginx":
            response = HttpResponse(content_type=self.file_type)
            prefix = getattr(settings, "SKELETON_FILES_ACCEL_PREFIX", "/_protected/")
            response["X-Accel-Redirect"] = prefix.rstrip("/") + "/" + self.storage_key
        elif accel == "sendfile":
            response = HttpResponse(content_type=self.file_type)
            response["X-Sendfile"] = storage.private_storage().path(self.storage_key)
        else:
            url = storage.presigned_url(self.storage_key, filename=self.filename, expires=60)
            if url is not None:
                response = HttpResponseRedirect(url)
            else:
                response = FileResponse(storage.open_object(self.storage_key), content_type=self.file_type)
        for name, value in self.items():
            if name.lower() not in {"content-type", "content-length"} and name not in response:
                response[name] = value
        return protect(response, filename=self.filename)


# Raster images revalidated by their content (#1372): the only types ever served inline.
INLINE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})


class DetachedInlineImage(HttpResponse):
    """An image of formatted text (#1372), shown in the page: inline, but never executable.

    The view authorized the reader in its tenant context; this placeholder carries only the key,
    the type and the ``ETag`` (the SHA-256 of the bytes). The browser keeps a private copy and
    asks again on every use (``no-cache``): a ``304`` comes only after the same authorization, so a
    revoked reader stops seeing the image on the next request. The bytes always come through the
    application (never a redirect to the bucket), so the page's ``img-src 'self'`` is enough.
    """

    detached = True

    def __init__(self, *, storage_key: str, content_type: str, sha256: str, not_modified: bool = False):
        super().__init__(status=200)
        if content_type not in INLINE_IMAGE_TYPES:
            raise ValueError("Only raster images revalidated by content are served inline.")
        self.storage_key = storage_key
        self.file_type = content_type
        self.etag = f'"{sha256}"'
        self.not_modified = not_modified

    def materialize(self) -> HttpResponse:
        from skeleton.files import storage

        if self.not_modified:
            response = HttpResponseNotModified()
        else:
            response = FileResponse(storage.open_object(self.storage_key), content_type=self.file_type)
            response["Content-Disposition"] = "inline"
        _inline_headers(response, self.etag)
        if "X-Request-ID" in self:
            response["X-Request-ID"] = self["X-Request-ID"]
        return response


def _inline_headers(response: HttpResponse, etag: str) -> HttpResponse:
    response["ETag"] = etag
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    response["Cache-Control"] = "private, no-cache"
    response["Referrer-Policy"] = "no-referrer"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


class DetachedInlineBytes(HttpResponse):
    """An image already in memory (a model's image in an app's package, #1393), served as above.

    Detached like :class:`DetachedInlineImage`, so the response keeps ``private, no-cache``.
    """

    detached = True

    def __init__(self, content: bytes, *, content_type: str, sha256: str, not_modified: bool = False):
        super().__init__(status=200)
        if content_type not in INLINE_IMAGE_TYPES:
            raise ValueError("Only raster images revalidated by content are served inline.")
        self.image = content
        self.file_type = content_type
        self.etag = f'"{sha256}"'
        self.not_modified = not_modified

    def materialize(self) -> HttpResponse:
        if self.not_modified:
            response = HttpResponseNotModified()
        else:
            response = HttpResponse(self.image, content_type=self.file_type)
            response["Content-Disposition"] = "inline"
        _inline_headers(response, self.etag)
        if "X-Request-ID" in self:
            response["X-Request-ID"] = self["X-Request-ID"]
        return response
