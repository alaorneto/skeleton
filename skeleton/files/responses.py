"""Responses that stream only after the tenant transaction has committed.

The tenant middleware refuses streaming responses inside its database context. A download view
authorizes inside the context and returns a ``DetachedFileResponse`` holding only ready values
(object key, file name, type); the middleware turns it into the real response after the context
ended (it looks only at ``detached`` and ``materialize()``), so streaming the bytes never holds
the transaction. Moved here from ``skeleton.common.responses`` (#927): it reads the storage.
"""

from __future__ import annotations

from django.conf import settings
from django.http import FileResponse, HttpResponse, HttpResponseRedirect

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
