"""The landing pages an instance may show (#1471, #1472): the ones apps ship and the ones uploaded.

An app declares directories in ``runtime.landing_pages`` of its manifest; those pages exist exactly
while the code of the app is installed, like its themes. The platform administrator uploads the
others (``landing_packages``). A page document chooses one by key, ``app:<label>:<slug>`` or
``package:<id>``, and keeps the values of its declared fields; what a site shows never depends on
anything a visitor sends.

``get_landing(key, scope)`` answers ``None`` when the page is gone (the app was uninstalled) or was
not made for that kind of site: whoever draws the page falls back to its blocks. ``apply_landing``
is the rule every write of a page document goes through.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.common.landing_template import Node
from skeleton.common.process_cache import ProcessCache

from .landing_format import (
    LandingError,
    LandingField,
    assets_base,
    check_landing_core,
    clean_value,
    compile_page,
    fields_from,
    read_landing_directory,
)

__all__ = [
    "Landing",
    "LandingAsset",
    "apply_landing",
    "check_declared_landing",
    "clean_values",
    "declared_landing_problems",
    "effective_values",
    "get_landing",
    "landing_asset",
    "landings",
    "open_landing_asset",
    "reset_landings_cache",
]

logger = logging.getLogger("skeleton.appearance")

TTL_S = 5.0
STALE_S = 300.0
APP = "app:"
PACKAGE = "package:"


@dataclass(frozen=True, slots=True)
class LandingAsset:
    path: str
    mime: str
    sha256: str
    size: int
    locator: str  # "storage:<key>" or "app:<label>:<slug>"; never shown, logged or put in a URL.


@dataclass(frozen=True, slots=True)
class Landing:
    """One landing page ready to draw; the metadata and the compiled page, never the bytes of files."""

    key: str
    name: str
    version: str
    description: str
    scopes: tuple[str, ...]
    fields: tuple[LandingField, ...]
    digest: str
    nodes: tuple[Node, ...] = field(repr=False)
    assets: Mapping[str, LandingAsset] = field(repr=False)
    app_label: str = ""
    app_name: str = ""
    package_id: str = ""

    @property
    def tag(self) -> str:
        """The part of the public address that names this exact content."""
        return self.digest[:16]


# ----------------------------------------------------------------------------- the pages of apps

_APPS: dict[str, dict[str, Landing] | None] = {"landings": None}
_DIRECTORIES: dict[str, str] = {}
_COMPILED: dict[str, tuple[Node, ...]] = {}


def expected_landing_id(manifest: Any, slug: str) -> str:
    from skeleton.system.packaging.landing_pages import landing_id

    return landing_id(manifest.app_id or manifest.app_label, slug)


def check_declared_landing(manifest: Any, declaration: Any) -> tuple[Any, str]:
    """``(LandingSource, "")`` for a valid page, ``(None, message)`` otherwise; never raises."""
    from skeleton.versioning import core_version

    from .landing_messages import describe_landing

    try:
        source = read_landing_directory(declaration.path)
        check_landing_core(source, core_version()["version"])
    except LandingError as error:
        return None, describe_landing(error)
    expected = expected_landing_id(manifest, declaration.slug)
    if source.id != expected:
        return None, gettext("o id do landing.json precisa ser %(id)s.") % {"id": expected}
    return source, ""


def declared_landing_problems(manifest: Any) -> list[tuple[str, str]]:
    """``[(slug, message)]`` of the invalid landing pages an app declares (check E078)."""
    found = ((item.slug, check_declared_landing(manifest, item)) for item in manifest.landing_pages)
    return [(slug, message) for slug, (source, message) in found if source is None]


def _build_apps() -> dict[str, Landing]:
    from skeleton.system.app_registry import all_apps

    found: dict[str, Landing] = {}
    _DIRECTORIES.clear()
    for manifest in all_apps():
        for declaration in manifest.landing_pages:
            source, _message = check_declared_landing(manifest, declaration)
            if source is None:
                # E078 reports the problem; the log carries only the app label (no path, no value).
                logger.warning("appearance.app_landing_invalid", extra={"app_label": manifest.app_label})
                continue
            name = f"{manifest.app_label}:{declaration.slug}"
            _DIRECTORIES[name] = declaration.path
            found[APP + name] = Landing(
                key=APP + name,
                name=source.name,
                version=source.version,
                description=source.description,
                scopes=source.scopes,
                fields=source.fields,
                digest=source.digest,
                nodes=compile_page(
                    source.html, [item.path for item in source.files], source.fields, assets_base(source.digest)
                ),
                assets={
                    item.path: LandingAsset(item.path, item.mime, item.sha256, item.size, APP + name)
                    for item in source.files
                },
                app_label=manifest.app_label,
                app_name=manifest.label,
            )
    return found


def _app_landings() -> dict[str, Landing]:
    """Built once per process: code never changes at runtime."""
    landings = _APPS["landings"]
    if landings is None:
        landings = _APPS["landings"] = _build_apps()
    return landings


# ----------------------------------------------------------------------------- the uploaded pages

_CACHE: ProcessCache[dict[str, Landing]] = ProcessCache(
    ttl=TTL_S, stale=STALE_S, fallback={}, logger=logger, event="landing_pages.unavailable"
)


def landing_of_row(row: Any) -> Landing | None:
    """The page of a stored package; a row this core can no longer read is out of the list, never an error."""
    manifest, files = row.manifest or {}, row.files or []
    try:
        fields = fields_from(manifest.get("fields", []))
        nodes = _COMPILED.get(row.package_digest)
        if nodes is None:
            paths = [item["path"] for item in files]
            nodes = compile_page(row.html, paths, fields, assets_base(row.package_digest))
            _COMPILED[row.package_digest] = nodes
        assets = {
            item["path"]: LandingAsset(
                item["path"], item["mime"], item["sha256"], item["size"], f"storage:{item['key']}"
            )
            for item in files
        }
        scopes = tuple(manifest["scopes"])
    except (LandingError, KeyError, TypeError):
        logger.warning("appearance.landing_package_unreadable")
        return None
    return Landing(
        key=PACKAGE + row.package_id,
        name=row.name,
        version=row.package_version,
        description=manifest.get("description", ""),
        scopes=scopes,
        fields=fields,
        digest=row.package_digest,
        nodes=nodes,
        assets=assets,
        package_id=row.package_id,
    )


def _load_packages() -> dict[str, Landing]:
    from django.db import transaction

    from .models import LandingPackage

    with transaction.atomic():  # A failed read never breaks the transaction of the request.
        rows = list(LandingPackage.objects.order_by("name", "package_id"))
    for digest in set(_COMPILED) - {row.package_digest for row in rows}:
        _COMPILED.pop(digest, None)
    found = (landing_of_row(row) for row in rows)
    return {landing.key: landing for landing in found if landing is not None}


def _package_landings(*, force: bool = False) -> dict[str, Landing]:
    from django.conf import settings

    if getattr(settings, "SKELETON_SETUP_MODE", False):
        return {}
    return _CACHE.get(_load_packages, force=force)


def reset_landings_cache(*, apps: bool = False) -> None:
    """Forget the uploaded pages (after a write commits); ``apps=True`` also the apps' (tests)."""
    _CACHE.reset()
    if apps:
        _APPS["landings"] = None


# ----------------------------------------------------------------------------- reading


def landings(scope: str | None = None) -> list[Landing]:
    """Every landing page (of ``scope``), the apps' first, in name order."""
    found = [*_app_landings().values(), *_package_landings().values()]
    return sorted(
        (item for item in found if scope is None or scope in item.scopes), key=lambda item: (item.package_id, item.name)
    )


def get_landing(key: Any, scope: str) -> Landing | None:
    """The page of ``key`` when it exists now and was made for ``scope``."""
    if not isinstance(key, str):
        return None
    if key.startswith(APP):
        found = _app_landings().get(key)
    elif key.startswith(PACKAGE):
        found = _package_landings().get(key)
    else:
        return None
    return found if found is not None and scope in found.scopes else None


def landing_asset(tag: str, path: str) -> LandingAsset | None:
    """The file ``path`` of the page whose content is ``tag``; nothing else is ever reachable."""
    for landing in _app_landings().values():
        if landing.tag == tag:
            return landing.assets.get(path)
    for force in (False, True):  # Another process may have just installed it: look again once.
        for landing in _package_landings(force=force).values():
            if landing.tag == tag:
                return landing.assets.get(path)
    return None


def open_landing_asset(asset: LandingAsset | None) -> bytes | None:
    """The bytes of a file, or ``None`` when missing or not the content that was validated."""
    import hashlib

    if asset is None:
        return None
    content = _read_app_file(asset) if asset.locator.startswith(APP) else _read_stored_file(asset)
    if content is None or len(content) != asset.size or hashlib.sha256(content).hexdigest() != asset.sha256:
        return None
    return content


def _read_stored_file(asset: LandingAsset) -> bytes | None:
    from skeleton.files.storage import StorageError, open_object

    try:
        with open_object(asset.locator.partition(":")[2]) as stream:
            data: bytes = stream.read(asset.size + 1)
            return data
    except (StorageError, FileNotFoundError, OSError, ValueError):
        return None


def _read_app_file(asset: LandingAsset) -> bytes | None:
    from pathlib import Path

    directory = _DIRECTORIES.get(asset.locator.partition(":")[2])
    if directory is None:
        return None
    root = Path(directory).resolve()
    path = (root / asset.path).resolve()
    if not path.is_relative_to(root):
        return None
    try:
        with open(path, "rb") as stream:
            return stream.read(asset.size + 1)
    except OSError:
        return None


# ----------------------------------------------------------------------------- the values of a page


def effective_values(landing: Landing, values: Any) -> dict[str, Any]:
    """What the page shows for each field: the stored value while it fits, else the default.

    A new version may change a field (a text that became an address): the stored value is checked
    again here, so what the page prints always obeys the field that prints it.
    """
    stored = values if isinstance(values, Mapping) else {}
    return {
        spec.name: clean_value(spec, stored[spec.name])[0] if spec.name in stored else spec.default
        for spec in landing.fields
    }


def _problem(spec: LandingField, problem: str) -> str:
    if problem == "length":
        from .landing_format import KIND_LENGTH

        return gettext("Use até %(limit)d caracteres.") % {"limit": spec.max_length or KIND_LENGTH[spec.kind]}
    return {
        "type": gettext("Valor inválido."),
        "control": gettext("Use só texto simples, sem caracteres de controle."),
        "url": gettext("Use um endereço https:// ou um caminho deste site começando com /."),
        "email": gettext("Informe um e-mail válido."),
        "phone": gettext("Use só números, espaço e os sinais + ( ) - ."),
        "package": gettext("Use o código de um pacote: letras, números e hífen."),
    }[problem]


def clean_values(landing: Landing, values: Mapping[str, Any]) -> dict[str, Any]:
    """The values to store, one per declared field; errors come by ``landing.values.<name>``.

    A name the page does not declare (left by an older version) is dropped.
    """
    errors: dict[str, list[str]] = {}
    result: dict[str, Any] = {}
    for spec in landing.fields:
        if spec.name not in values:
            result[spec.name] = spec.default
            continue
        result[spec.name], problem = clean_value(spec, values[spec.name])
        if problem:
            errors[f"landing.values.{spec.name}"] = [_problem(spec, problem)]
    if errors:
        raise ValidationError(errors)
    return result


def apply_landing(document: dict[str, Any], *, scope: str, previous: Any) -> dict[str, Any]:
    """``document`` with its landing page checked against the page it names.

    The same choice already stored passes as it is, even while the page is unavailable: editing a
    block never loses the choice nor demands values an updated page declared later.
    """
    chosen = document.get("landing")
    if chosen is None or (isinstance(previous, Mapping) and previous.get("landing") == chosen):
        return document
    landing = get_landing(chosen["key"], scope)
    if landing is None:
        raise ValidationError({"landing": [gettext("Escolha um dos modelos oferecidos.")]})
    return {**document, "landing": {"key": landing.key, "values": clean_values(landing, chosen["values"])}}
