"""Installing, updating and removing uploaded landing pages (#1471): only the platform administrator.

The same contract as the theme packages (``packages``): nothing is written before the whole package
is valid, the same content writes nothing, a higher version updates the same row, the same version
with other content and a lower version are refused. The bytes go to private storage before the
row; if the row fails the new objects are deleted at once, and the objects of a replaced or removed
package become orphans that ``appearance.orphans`` deletes after the grace period.

An organization never uploads one: the page runs JavaScript on an address of the instance, so who
writes it is who answers for the instance. Organizations choose among the pages offered to them.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate

from .landing_format import MAX_ARCHIVE_BYTES, LandingError, LandingSource, check_landing_core, read_landing_archive
from .landing_messages import describe_landing, landing_error_message
from .landings import PACKAGE, reset_landings_cache
from .services import _check_revision, _require_platform

__all__ = ["MAX_PACKAGES", "LandingInstall", "install_landing", "landing_in_use", "remove_landing", "stored_keys"]

MAX_PACKAGES = 30


@dataclass(frozen=True, slots=True)
class LandingInstall:
    record: Any
    outcome: str  # "installed" | "updated" | "unchanged"
    previous_version: str = ""


def refused(code: str, **values: Any) -> ValidationError:
    return ValidationError({"package": [ValidationError(landing_error_message(code, **values), code=code)]})


def _read(data: Any) -> LandingSource:
    from skeleton.system.app_registry import all_apps
    from skeleton.versioning import core_version

    if not isinstance(data, (bytes, bytearray)):
        raise refused("archive")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise refused("too_large")
    try:
        source = read_landing_archive(bytes(data))
        check_landing_core(source, core_version()["version"])
    except LandingError as error:
        raise ValidationError({"package": [ValidationError(describe_landing(error), code=error.code)]}) from None
    for manifest in all_apps():  # A zip never takes the id of a page an installed app ships.
        if manifest.landing_pages and source.id.startswith(f"{manifest.app_id or manifest.app_label}.landing."):
            raise refused("id_belongs_to_app", item=manifest.label)
    return source


def _store(source: LandingSource) -> list[dict[str, Any]]:
    from skeleton.files.storage import StorageError, delete, put_stream

    from .images import image_key

    stored: list[dict[str, Any]] = []
    try:
        for item in source.files:
            key = image_key()
            put_stream(key, io.BytesIO(item.content), max_bytes=max(item.size, 1))
            stored.append({"path": item.path, "mime": item.mime, "sha256": item.sha256, "size": item.size, "key": key})
    except (StorageError, OSError):
        for entry in stored:
            delete(entry["key"])
        raise refused("archive") from None
    return stored


def stored_keys(record: Any) -> list[str]:
    """Every storage key of an uploaded page (``appearance.orphans``)."""
    return [entry["key"] for entry in record.files or [] if isinstance(entry, dict) and entry.get("key")]


def _save(record: Any, stored: list[dict[str, Any]], **kwargs: Any) -> None:
    from skeleton.files.storage import delete

    try:
        with transaction.atomic():
            record.save(**kwargs)
    except BaseException as error:
        for entry in stored:
            delete(entry["key"])
        if isinstance(error, IntegrityError):
            raise ConcurrentUpdate("Landing package installed concurrently.") from None
        raise


def install_landing(*, actor: Any, data: bytes) -> LandingInstall:
    """Install, update or recognize a package; installing never publishes it anywhere."""
    from .models import LandingPackage
    from .packages import _version

    _require_platform(actor)
    source = _read(data)
    with transaction.atomic():
        existing = LandingPackage.objects.select_for_update().filter(package_id=source.id).first()
        if existing is not None:
            if existing.package_digest == source.digest:
                return LandingInstall(existing, "unchanged", existing.package_version)
            new, old = _version(source.version), _version(existing.package_version)
            if new == old:
                raise refused("same_version_changed")
            if new < old:
                raise refused("downgrade")
        elif LandingPackage.objects.count() >= MAX_PACKAGES:
            raise refused("too_many_packages")
        stored = _store(source)
        values = {
            "package_id": source.id,
            "package_version": source.version,
            "package_digest": source.digest,
            "name": source.name,
            "manifest": source.manifest,
            "html": source.html,
            "files": stored,
        }
        if existing is None:
            record = LandingPackage(**values)
            _save(record, stored)
            result = LandingInstall(record, "installed")
        else:
            previous = existing.package_version
            changed = {name for name, value in values.items() if getattr(existing, name) != value}
            for name in changed:
                setattr(existing, name, values[name])
            _save(existing, stored, update_fields=changed)
            result = LandingInstall(existing, "updated", previous)
        transaction.on_commit(reset_landings_cache)
    return result


def landing_in_use(key: str) -> bool:
    """Whether the public home of the instance or a published page of an organization shows ``key``."""
    from skeleton.tenancy.models import OrganizationSitePage

    from .models import InstancePage

    return (
        InstancePage.objects.filter(document__landing__key=key).exists()
        or OrganizationSitePage.objects.filter(enabled=True, document__landing__key=key).exists()
    )


def remove_landing(*, actor: Any, record_id: Any, expected_revision: int) -> Any:
    """Soft delete (CAS); refused while a page uses it. A draft that names it falls back to its blocks."""
    from .models import LandingPackage

    _require_platform(actor)
    _check_revision(expected_revision)
    with transaction.atomic():
        record = LandingPackage.objects.select_for_update().filter(pk=record_id).first()
        if record is None:
            raise ValidationError({"package": gettext("Landing page inexistente.")})
        if record.revision != expected_revision:
            raise ConcurrentUpdate("Landing package changed.")
        if landing_in_use(PACKAGE + record.package_id):
            raise ValidationError(
                {"package": gettext("Uma página em uso mostra esta landing page. Troque o modelo dela antes.")}
            )
        record.delete()
        transaction.on_commit(reset_landings_cache)
    return record
