"""Load apps under development from their own checkouts (#518): development and test only.

``SKELETON_DEV_APPS`` lists checkout directories of apps that live in their own git repository.
Each checkout is the app package itself (``manifest.json`` at its root), and the directory name
is the package name. The manifest is validated like any app manifest and must be ``kind: "app"``.

The app is imported under its managed namespace, ``applications.<package>``, exactly as in a
release, by a finder that maps that one module name to the checkout. Nothing is added to
``sys.path``, so a sibling directory never becomes importable and the core is never shadowed.
The production, migration, build and setup profiles refuse a non-empty value
(:func:`refuse_dev_apps`): in production an app only enters by a signed package.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

NAMESPACE = "applications"
REFUSED = (
    "SKELETON_DEV_APPS só é aceito nos perfis de desenvolvimento e teste; "
    "em produção uma app entra por pacote assinado."
)
_RESERVED_LABEL_PREFIXES = ("skeleton_", "sk_")
_MAX_MANIFEST_BYTES = 1024 * 1024


class DevAppFinder(importlib.abc.MetaPathFinder):
    """Maps ``applications.<package>`` to a checkout; provides the namespace when no project has one."""

    def __init__(self):
        self.packages: dict[str, Path] = {}

    def find_spec(self, fullname, path=None, target=None):
        if fullname == NAMESPACE:
            # Only reached when no project ``applications`` package exists (a standalone app repository).
            spec = importlib.machinery.ModuleSpec(NAMESPACE, None, is_package=True)
            spec.submodule_search_locations = []
            return spec
        prefix, _, package = fullname.partition(".")
        if prefix != NAMESPACE or package not in self.packages:
            return None
        root = self.packages[package]
        return importlib.util.spec_from_file_location(
            fullname, root / "__init__.py", submodule_search_locations=[str(root)]
        )


def _finder() -> DevAppFinder:
    for finder in sys.meta_path:
        if isinstance(finder, DevAppFinder):
            return finder
    finder = DevAppFinder()
    # Last: a real project package or module always wins, and a collision is refused below.
    sys.meta_path.append(finder)
    return finder


def _fail(path, reason):
    raise ImproperlyConfigured(f"SKELETON_DEV_APPS: {path}: {reason}")


def _manifest(root: Path) -> dict:
    from skeleton.system.packages import PackageError, validate_manifest

    source = root / "manifest.json"
    if not source.is_file():
        _fail(root, "manifest.json não encontrado na raiz do checkout.")
    if source.stat().st_size > _MAX_MANIFEST_BYTES:
        _fail(root, "manifest.json grande demais.")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ImproperlyConfigured(f"SKELETON_DEV_APPS: {root}: manifest.json não é JSON UTF-8 válido.") from exc
    if not isinstance(raw, dict) or raw.get("kind") != "app":
        _fail(root, 'o manifesto precisa ter kind "app".')
    label, config = raw.get("app_label"), raw.get("app_config")
    if not isinstance(label, str) or not isinstance(config, str):
        _fail(root, "o manifesto precisa declarar app_label e app_config.")
    if label.startswith(_RESERVED_LABEL_PREFIXES) or config.startswith("skeleton."):
        _fail(root, "label ou AppConfig reservado ao núcleo.")
    try:
        return validate_manifest(raw)
    except PackageError as exc:
        raise ImproperlyConfigured(f"SKELETON_DEV_APPS: {root}: manifesto inválido: {exc}") from exc


def _existing_origin(module: str) -> str | None:
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    return spec.origin or ",".join(spec.submodule_search_locations or ()) or module


def dev_app_manifests(paths) -> list[dict]:
    """The validated manifests of the checkouts in ``paths`` (no import hook registered).

    Read before the first-party apps enter ``INSTALLED_APPS``: a library a dev app depends on is
    installed with it (#793). ``dev_app_configs`` validates the checkouts again, as before.
    """
    manifests = []
    for raw in paths:
        raw = str(raw).strip()
        if not raw:
            continue
        root = Path(raw).expanduser().resolve()
        if not root.is_dir():
            _fail(root, "o diretório não existe.")
        manifests.append(_manifest(root))
    return manifests


def dev_app_configs(paths) -> list[str]:
    """AppConfig paths of the checkouts in ``paths``, in order and without duplicates."""
    configs: list[str] = []
    for raw in paths:
        raw = str(raw).strip()
        if not raw:
            continue
        root = Path(raw).expanduser().resolve()
        if not root.is_dir():
            _fail(root, "o diretório não existe.")
        manifest = _manifest(root)
        package, config = manifest["package_name"], manifest["app_config"]
        if root.name != package:
            _fail(
                root,
                f"o diretório precisa se chamar {package!r}, o nome do pacote; "
                f"clone o repositório num diretório com esse nome.",
            )
        module = f"{NAMESPACE}.{package}"
        finder = _finder()
        current = finder.packages.get(package)
        if current is not None and current != root:
            _fail(root, f"o pacote {package!r} já foi carregado de {current}.")
        if current is None:
            origin = _existing_origin(module)
            if origin is not None:
                _fail(root, f"o pacote {module!r} já é importável de {origin}.")
            finder.packages[package] = root
        if config not in configs:
            configs.append(config)
    return configs


def dev_suite_records(paths) -> dict[str, dict]:
    """The suites of the checkouts in ``paths``, as records of the inventory ``suites`` section (#1192).

    A checkout belongs to the suite whose ``suite.json`` sits in its parent directory: the layout
    of ``skeleton_startsuite`` (one directory per app under the suite root). The suite is read and
    validated like a published one and registered with ``origin: "development"``: its loaded
    optional members count as chosen, and the checks compare versions and declarations as in an
    installation. Nothing is read outside the parent directory of a listed checkout.
    """
    from skeleton.system.packaging.errors import PackageError
    from skeleton.system.packaging.suite import SUITE_FILE, read_suite_file, suite_icon_markup

    loaded, roots = set(), {}
    for raw in paths:
        raw = str(raw).strip()
        if not raw:
            continue
        root = Path(raw).expanduser().resolve()
        manifest = _manifest(root)
        loaded.add(manifest["app_id"])
        suite_file = root.parent / SUITE_FILE
        if suite_file.is_file():
            roots.setdefault(suite_file, root)
    records: dict[str, dict] = {}
    for suite_file, root in roots.items():
        try:
            suite = read_suite_file(suite_file, files=False)
            icon = suite_icon_markup(suite_file.parent, suite)
        except (OSError, PackageError) as exc:
            raise ImproperlyConfigured(f"SKELETON_DEV_APPS: {suite_file}: suíte inválida: {exc}") from exc
        if suite["suite_id"] in records:
            _fail(root, f"a suíte {suite['suite_id']!r} aparece em mais de um diretório.")
        record = {
            "version": suite["version"],
            "publisher": suite["publisher"],
            "name": suite["name"],
            "description": suite["description"],
            "documentation_root": suite["documentation_root"],
            "configuration": list(suite.get("configuration") or []),
            "compatibility": dict(suite["compatibility"]),
            "members": {
                "required": list(suite["members"]["required"]),
                "optional": [app_id for app_id in suite["members"]["optional"] if app_id in loaded],
            },
            "origin": "development",
        }
        if icon:
            record["icon"] = icon
        records[suite["suite_id"]] = record
    return records


def registered_checkouts() -> dict[str, Path]:
    """Package name -> checkout of the apps loaded by :func:`dev_app_configs` in this process."""
    for finder in sys.meta_path:
        if isinstance(finder, DevAppFinder):
            return dict(finder.packages)
    return {}


def managed_module_name(path) -> str | None:
    """``applications.<package>.<module>`` of a ``.py`` file inside a loaded checkout, or ``None``."""
    path = Path(path).resolve()
    for package, root in registered_checkouts().items():
        if not path.is_relative_to(root) or path.suffix != ".py":
            continue
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts.pop()
        directory = root
        for part in parts[:-1]:
            directory = directory / part
            if not (directory / "__init__.py").is_file():
                return None
        return ".".join([NAMESPACE, package, *parts])
    return None


def refuse_dev_apps(base) -> None:
    """Called by every profile but development and test."""
    if tuple(base.get("SKELETON_DEV_APPS", ())):
        raise ImproperlyConfigured(REFUSED)
