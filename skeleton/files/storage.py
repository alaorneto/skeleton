"""Private object storage for attachments: local filesystem or S3, never public.

Keys are ``org/<organization>/<attachment>`` (and its ``branding/``, ``transfers/`` and ``documents/``):
two UUIDs and nothing chosen by the user, so a file name can never traverse paths, collide
or leak in a URL. The only other form is ``platform/branding/<uuid>``, the images of the
instance brand (#596), written only by ``skeleton.appearance.images``.
"""

from __future__ import annotations

import re
from typing import IO, Any
from uuid import UUID

from django.core.files.base import File
from django.core.files.storage import storages

ALIAS = "skeleton_files"
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
KEY = re.compile(rf"^(?:org/{_UUID}/(?:branding/|transfers/|documents/)?|platform/branding/){_UUID}$")
CHUNK = 64 * 1024


class StorageError(Exception):
    pass


class ObjectTooLarge(StorageError):
    pass


class _LimitedReader:
    """File-like handed to the storage: counts and limits in read(), which every backend uses (#225).

    ``FileSystemStorage`` reads through ``File.chunks()`` and ``S3Storage`` through ``read()``;
    both end here. ``closed`` and ``seekable()`` answer what ``FileProxyMixin`` asks when the
    S3 backend checks whether to rewind; ``seekable() is False`` keeps it from seeking.
    """

    closed = False

    def __init__(self, stream: IO[bytes], max_bytes: int):
        self._stream = stream
        self._max_bytes = max_bytes
        self.size = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def read(self, amount: int | None = -1) -> bytes:
        chunk = self._stream.read(CHUNK if amount is None or amount < 0 else amount)
        self.size += len(chunk)
        if self.size > self._max_bytes:
            raise ObjectTooLarge("Object too large.")
        return chunk

    def close(self) -> None:
        self.closed = True


def private_storage():
    """The instance's own storage: ``platform/`` keys, the setup and organizations without a location."""
    return storages[ALIAS]


ORGANIZATION_KEY = re.compile(rf"^org/({_UUID})/")


def storage_for_organization(organization_id: UUID | str) -> Any:
    """The storage of the organization's files: its assigned location (#705) or the instance's."""
    from .locations import location_for, storage_of

    location = location_for(UUID(str(organization_id)))
    return private_storage() if location is None else storage_of(location)


def storage_for_key(key: str) -> Any:
    """The storage that holds ``key``: ``org/<uuid>/...`` by its organization, ``platform/...`` the instance's."""
    match = ORGANIZATION_KEY.match(key)
    return storage_for_organization(match.group(1)) if match else private_storage()


def object_key(organization_id: UUID | str, attachment_id: UUID | str) -> str:
    return f"org/{UUID(str(organization_id))}/{UUID(str(attachment_id))}"


def _checked(key: str) -> str:
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise StorageError("Invalid object key.")
    return key


def put_stream(key: str, stream: IO[bytes], *, max_bytes: int) -> int:
    """Store the stream under ``key`` exactly (never renamed); refuse more than ``max_bytes``."""
    key = _checked(key)
    storage = storage_for_key(key)
    if storage.exists(key):
        raise StorageError("Object already exists.")
    reader = _LimitedReader(stream, max_bytes)
    try:
        saved = storage.save(key, File(reader, name=key))
    except StorageError:
        delete(key)
        raise
    if saved != key:
        storage.delete(saved)
        raise StorageError("Storage renamed the object.")
    return reader.size


def open_object(key: str) -> IO[bytes]:
    key = _checked(key)
    return storage_for_key(key).open(key, "rb")


def delete(key: str) -> None:
    key = _checked(key)
    storage = storage_for_key(key)
    if storage.exists(key):
        storage.delete(key)


def presigned_url(key: str, *, filename: str, expires: int = 60) -> str | None:
    """A short-lived S3 URL with a forced download disposition, or None for local storage."""
    key = _checked(key)
    storage = storage_for_key(key)
    if not hasattr(storage, "bucket"):
        return None
    if expires > 60:
        raise StorageError("Presigned URLs live at most 60 seconds.")
    from urllib.parse import quote

    parameters = {
        "ResponseContentDisposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "ResponseContentType": "application/octet-stream",
    }
    return storage.url(key, parameters=parameters, expire=expires)


def iter_prefix(prefix: str):
    """Direct children only. S3 and local storage stream, other backends may buffer listdir."""
    import os

    from django.core.files.storage import FileSystemStorage

    if not re.fullmatch(r"(?:org/[0-9a-f-]{36}(?:/branding|/transfers|/documents)?|platform/branding)/?", prefix):
        raise StorageError("Invalid prefix.")
    prefix = prefix.rstrip("/")
    storage = storage_for_key(prefix + "/")
    if isinstance(storage, FileSystemStorage):
        try:
            entries = os.scandir(storage.path(prefix))
        except FileNotFoundError:
            return
        with entries:
            for entry in entries:
                if not entry.is_dir():
                    yield f"{prefix}/{entry.name}"
    elif hasattr(storage, "bucket_name") and hasattr(storage, "connection"):
        # Match S3Storage.listdir, including a location's private key prefix.
        location = storage.location.strip("/")
        path = f"{location}/{prefix}/" if location else f"{prefix}/"
        paginator = storage.connection.meta.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=storage.bucket_name, Prefix=path, Delimiter="/"):
            for item in page.get("Contents", ()):
                key = item["Key"]
                name = key.removeprefix(path)
                if key.startswith(path) and name and "/" not in name:
                    yield f"{prefix}/{name}"
    else:
        try:
            _, files = storage.listdir(prefix)
        except FileNotFoundError:
            return
        for name in files:
            yield f"{prefix}/{name}"


def list_prefix(prefix: str) -> list[str]:
    """Compatibility for callers that want the entire sorted list."""
    return sorted(iter_prefix(prefix))


def storage_problems(config: dict[str, Any] | None, *, static_root: Any) -> list[str]:
    """Why a STORAGES["skeleton_files"] entry is not private enough for production."""
    from pathlib import Path

    if not config:
        return ["STORAGES['skeleton_files'] is missing."]
    backend = config.get("BACKEND", "")
    options = config.get("OPTIONS", {}) or {}
    problems = []
    if backend.endswith("FileSystemStorage"):
        location = options.get("location")
        if not location:
            problems.append("Local private storage needs an explicit location.")
        else:
            root = Path(location).resolve()
            if static_root and (root == Path(static_root).resolve() or Path(static_root).resolve() in root.parents):
                problems.append("Private storage must not live inside STATIC_ROOT.")
        if options.get("base_url"):
            problems.append("Private storage must not have a public base_url.")
    elif "s3" in backend.lower():
        if options.get("default_acl") not in (None, "private"):
            problems.append("S3 private storage must not use a public ACL.")
        if options.get("querystring_auth") is False:
            problems.append("S3 private storage must sign URLs (querystring_auth).")
        if options.get("custom_domain"):
            problems.append("S3 private storage must not use a public custom domain.")
    else:
        problems.append(f"Unsupported private storage backend: {backend}.")
    return problems
