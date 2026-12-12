"""Private, operator-generated deployment metadata; no ORM or code hot loading."""

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class DeploymentInventory:
    generation: int
    core: dict
    apps: tuple
    retained_schema_paths: tuple
    migration_archives: tuple
    frozen_infrastructure: dict | None = None
    # First-party libraries (#793): required by the active apps, and those the agent keeps retained
    # after the last app that used them was removed (names of skeleton.conf.bundled).
    required_libraries: tuple = ()
    retained_libraries: tuple = ()
    # Suites installed as one unit (#1140): suite_id -> {version, digest, publisher, name,
    # compatibility, dependencies, conflicts, members: {required, optional}, origin}.
    suites: dict = field(default_factory=dict)

    @property
    def installed_apps(self):
        return tuple(item["manifest"]["app_config"] for item in self.apps if item["state"] == "installed")


def _private_path(value, base):
    if not isinstance(value, str) or not value:
        raise ImproperlyConfigured("Deployment inventory contains an invalid path.")
    path = Path(value)
    return str(path.resolve() if path.is_absolute() else (base / path).resolve())


_STRUCTURAL_PROBLEMS = frozenset(
    {"missing_dependency", "incompatible_dependency_version", "dependency_cycle", "conflicting_release"}
)


def _dependency_ordered(entries, core_version, provided=(), suites=None):
    """Fail closed on a broken graph and list apps dependency-first for INSTALLED_APPS.

    Platform compatibility stays with system check E011, which reports it with context. An
    installed suite satisfies a dependency on its suite id (#1140).
    """
    from skeleton.system.dependencies import resolve_dependencies

    active = [entry["manifest"] for entry in entries if entry["state"] != "schema_retained"]
    relations = {
        suite_id: {key: record.get(key) or {} for key in ("dependencies", "conflicts")} | {"version": record["version"]}
        for suite_id, record in (suites or {}).items()
    }
    resolution = resolve_dependencies(active, core=core_version, provided=provided, suites=relations)
    if any(problem.code in _STRUCTURAL_PROBLEMS for problem in resolution.problems):
        raise ValueError("dependencies")
    rank = {app_id: index for index, app_id in enumerate(resolution.order)}
    return sorted(
        entries, key=lambda entry: (entry["manifest"]["app_id"] not in rank, rank.get(entry["manifest"]["app_id"], 0))
    )


def _validate_core(core):
    if not isinstance(core, dict):
        raise ValueError("core")
    core_files = core.get("files", {})
    if not isinstance(core_files, dict):
        raise ValueError("core file inventory")
    for name, info in core_files.items():
        if not name.startswith("skeleton/") or "\\" in name or ".." in Path(name).parts:
            raise ValueError("core file path")
        if not isinstance(info, dict) or not re.fullmatch(r"[a-f0-9]{64}", info.get("sha256", "")):
            raise ValueError("core file digest")
        if type(info.get("size")) is not int or info["size"] < 0:
            raise ValueError("core file size")
    if core.get("version") is not None and (
        not isinstance(core.get("digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", core["digest"])
    ):
        raise ValueError("core digest")


def _validate_apps(apps, base):
    if not isinstance(apps, list):
        raise ValueError("apps")
    labels, packages, ids = set(), set(), set()
    normalized = []
    from skeleton.system.packages import validate_manifest

    for item in apps:
        if not isinstance(item, dict) or item.get("state") not in {"installed", "project-local", "schema_retained"}:
            raise ValueError("state")
        manifest = validate_manifest(item["manifest"])
        if manifest["kind"] != "app":
            raise ValueError("kind")
        label, package, app_id = manifest["app_label"], manifest["package_name"], manifest["app_id"]
        if label in labels or package in packages or app_id in ids:
            raise ValueError("duplicate identity")
        labels.add(label)
        packages.add(package)
        ids.add(app_id)
        digest = item.get("digest")
        if item["state"] != "project-local" or digest is not None:
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("digest")
        normalized.append({**item, "manifest": manifest, "path": _private_path(item["path"], base)})
    return normalized


_SUITE_FIELDS = frozenset(
    {
        "version",
        "digest",
        "digest_override",
        "publisher",
        "name",
        "description",
        "documentation_root",
        "configuration",
        "icon",
        "compatibility",
        "dependencies",
        "conflicts",
        "members",
        "origin",
    }
)


def _validate_suites(suites, normalized):
    """The ``suites`` section (#1140): each member entry names its suite, and each suite its members."""
    if not isinstance(suites, dict) or len(suites) > 256:
        raise ValueError("suites")
    from packaging.version import Version

    from skeleton.system.packaging.limits import STABLE_ID

    marked = {}
    for entry in normalized:
        suite_id = entry.get("suite_id")
        if suite_id is not None:
            if suite_id not in suites or entry["manifest"].get("suite") != suite_id:
                raise ValueError("suite member")
            marked[entry["manifest"]["app_id"]] = suite_id
    for suite_id, record in suites.items():
        if not isinstance(suite_id, str) or not STABLE_ID.fullmatch(suite_id):
            raise ValueError("suite id")
        if (
            not isinstance(record, dict)
            or not set(record) <= _SUITE_FIELDS
            or not isinstance(record.get("version"), str)
        ):
            raise ValueError("suite record")
        Version(record["version"])  # InvalidVersion is a ValueError.
        if not isinstance(record.get("digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", record["digest"]):
            raise ValueError("suite digest")
        members = record.get("members")
        if (
            not isinstance(members, dict)
            or set(members) != {"required", "optional"}
            or not all(isinstance(value, list) for value in members.values())
        ):
            raise ValueError("suite members")
        for key in ("dependencies", "conflicts"):
            if not isinstance(record.get(key, {}), dict):
                raise ValueError("suite relations")
        # What the core shows (#1149): text of bounded size and the configuration field list.
        for key, limit in (("name", 200), ("description", 4096), ("documentation_root", 255), ("icon", 65536)):
            if key in record and (not isinstance(record[key], str) or len(record[key]) > limit):
                raise ValueError("suite text")
        if not isinstance(record.get("configuration", []), list) or not all(
            isinstance(field, dict) for field in record.get("configuration", [])
        ):
            raise ValueError("suite configuration")
        named = {*members["required"], *members["optional"]}
        if named != {app_id for app_id, owner in marked.items() if owner == suite_id}:
            raise ValueError("suite members")
    return {suite_id: dict(record) for suite_id, record in suites.items()}


def _validate_archives(archives, normalized, base):
    archive_labels = set()
    clean_archives = []
    for archive in archives:
        label, package = archive["app_label"], archive["package_name"]
        module = archive["migrations_module"]
        if not _IDENTIFIER.fullmatch(label) or not _IDENTIFIER.fullmatch(package):
            raise ValueError("archive identity")
        if (
            not isinstance(module, str)
            or label in archive_labels
            or not module.endswith(".migrations")
            or not all(_IDENTIFIER.fullmatch(p) for p in module.split("."))
        ):
            raise ValueError("archive module")
        if not any(a["state"] == "schema_retained" and a["manifest"]["app_label"] == label for a in normalized):
            raise ValueError("archive without retained app")
        archive_labels.add(label)
        clean_archives.append({**archive, "path": _private_path(archive["path"], base)})
    if archive_labels != {a["manifest"]["app_label"] for a in normalized if a["state"] == "schema_retained"}:
        raise ValueError("missing archive")
    return clean_archives


def _validate_retained(retained, base):
    clean_retained = []
    for entry in retained:
        if isinstance(entry, dict):
            if set(entry) != {"path", "sha256"} or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]):
                raise ValueError("retained digest")
            clean_retained.append({**entry, "path": _private_path(entry["path"], base)})
        else:
            clean_retained.append(_private_path(entry, base))
    return clean_retained


def _validate_frozen(frozen, base):
    if frozen is None:
        return None
    if (
        not isinstance(frozen, dict)
        or set(frozen) != {"path", "sha256"}
        or not re.fullmatch(r"[a-f0-9]{64}", frozen["sha256"])
    ):
        raise ValueError("frozen infrastructure reference")
    return {**frozen, "path": _private_path(frozen["path"], base)}


def load_deployment_inventory(path, *, bundled_apps=()):
    """Read the private inventory; bundled_apps are the SKELETON_BUNDLED_APPS names (#254)."""
    if not path:
        return DeploymentInventory(0, {}, (), (), ())
    from skeleton.conf.bundled import bundled_app_ids, bundled_libraries, libraries_required_by, library_app_ids

    # An unknown name keeps its own message; the libraries ship in the wheel and are always provided (#793).
    provided = (*bundled_app_ids(bundled_apps), *library_app_ids())
    source = Path(path).resolve()
    try:
        if source.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("oversized")
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or type(data.get("generation")) is not int or data["generation"] < 0:
            raise ValueError("generation")
        core = data["core"]
        _validate_core(core)
        apps = _validate_apps(data["apps"], source.parent)
        suites = _validate_suites(data.get("suites", {}), apps)
        normalized = _dependency_ordered(apps, core.get("version"), provided, suites)
        retained = data.get("retained_schema_paths", [])
        archives = data.get("migration_archives", [])
        if not isinstance(retained, list) or not isinstance(archives, list):
            raise ValueError("retained metadata")
        clean_archives = _validate_archives(archives, normalized, source.parent)
        clean_retained = _validate_retained(retained, source.parent)
        frozen = _validate_frozen(data.get("frozen_infrastructure"), source.parent)
        required = libraries_required_by(
            entry["manifest"] for entry in normalized if entry["state"] in {"installed", "project-local"}
        )
        kept = data.get("retained_libraries", [])
        if (
            not isinstance(kept, list)
            or len(set(kept)) != len(kept)
            or not set(kept) <= set(bundled_libraries())
            or set(kept) & set(required)
        ):
            raise ValueError("retained libraries")
        return DeploymentInventory(
            data["generation"],
            core,
            tuple(normalized),
            tuple(clean_retained),
            tuple(clean_archives),
            frozen,
            required_libraries=required,
            retained_libraries=tuple(kept),
            suites=suites,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ImproperlyConfigured("Invalid private deployment inventory.") from exc


class MigrationArchiveConfig(AppConfig):
    """Original label and genuine migrations, without business model/ready hooks."""

    def import_models(self):
        self.models = self.apps.all_models[self.label]
        self.models_module = None

    def ready(self):
        pass


def migration_archive_configs(inventory):
    configs, modules = [], {}
    for archive in inventory.migration_archives:
        path = Path(archive["path"])
        name = archive["migrations_module"].removesuffix(".migrations")
        if name != path.name or not name.startswith("archive_") or not path.is_dir():
            raise ImproperlyConfigured("Migration archive is not an isolated package.")
        import ast

        try:
            for entrypoint in (path / "__init__.py", path / "migrations" / "__init__.py"):
                body = ast.parse(entrypoint.read_text(encoding="utf-8")).body
                if body and not (
                    len(body) == 1
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    raise ValueError("archive entrypoint")
            if (path / "models.py").exists() or (path / "apps.py").exists():
                raise ValueError("business entrypoint")
        except (OSError, SyntaxError, ValueError) as exc:
            raise ImproperlyConfigured("Unsafe migration archive entrypoint.") from exc
        # The agent verifies archive contents and migration imports before activation.
        # Only the migrator adds this root; runtime never imports historical code.
        if str(path.parent) not in sys.path:
            sys.path.insert(0, str(path.parent))
        import importlib

        module = importlib.import_module(name)
        if Path(module.__file__).resolve() != (path / "__init__.py").resolve():
            raise ImproperlyConfigured("Migration archive import resolved outside its approved path.")
        config = MigrationArchiveConfig(name, module)
        config.label = archive["app_label"]
        config.path = str(path)
        configs.append(config)
        modules[config.label] = archive["migrations_module"]
    return configs, modules


def confirm_core(inventory, *, root=None):
    """Prove the loaded release's bytes and origin, not an inventory claim."""
    from skeleton.versioning import core_version

    actual = core_version()
    expected = inventory.core.get("version")
    if not expected:
        return actual, True
    files = inventory.core.get("files", {})
    expected_origin = inventory.core.get("origin", "installed")
    if (
        expected_origin not in {"installed", "source"}
        or expected != actual["version"]
        or actual["origin"] != expected_origin
        or not files
    ):
        return actual, False
    import hashlib
    import logging
    import os

    base = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    try:
        for name, info in files.items():
            path = base / name
            if not path.is_file() or path.is_symlink() or path.stat().st_size != info["size"]:
                return actual, False
            if hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
                return actual, False
        core_dir = base / "skeleton"
        listed_py = {name for name in files if name.endswith(".py")}
        found_py = set()
        for current, dirs, filenames in os.walk(core_dir, followlinks=False):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for filename in filenames:
                if filename.endswith(".py"):
                    found_py.add(Path(current, filename).relative_to(base).as_posix())
        extra = sorted(found_py - listed_py)
        if extra:
            logging.getLogger("skeleton.security").warning(
                "deployment.core_extra_files",
                extra={"event": "deployment.core_extra_files", "extra_count": len(extra)},
            )
            return actual, False
    except OSError:
        return actual, False
    return actual, True


def release_response(request, confirmation=None):
    from django.conf import settings
    from django.http import HttpResponseNotAllowed, JsonResponse

    request.get_host()
    if request.method not in {"GET", "HEAD"}:
        return HttpResponseNotAllowed(["GET", "HEAD"])
    inventory = settings.SKELETON_DEPLOYMENT_STATE
    actual, confirmed = confirmation if confirmation is not None else confirm_core(inventory)
    body = {
        "status": "ok" if confirmed else "release_mismatch",
        "generation": inventory.generation,
        "core": {"version": actual["version"], "origin": actual["origin"], "digest": inventory.core.get("digest")},
    }
    if getattr(settings, "SKELETON_NODE_ID", ""):
        body["node_id"] = settings.SKELETON_NODE_ID  # Which node answered, in a cluster (#681).
    response = JsonResponse(body, status=200 if confirmed else 503)
    response["Cache-Control"] = "no-store"
    if request.method == "HEAD":
        response.content = b""
    return response


RESCUE_PATH = "/deployment-rescue"  # The agent's rescue console (#1229): skeleton.system.rescue.


class MaintenanceMiddleware:
    """The deployment gate and the release confirmation, before sessions or DB middleware.

    The deployment marker, written only by the deployment agent during an update, closes every
    request with ``maintenance_response``; the agent's smoke requests pass it, so the new release
    is checked before public traffic. There is no administrative maintenance mode in the
    application (#674): planned maintenance is done in the infrastructure (proxy, Coolify).

    One address stays open behind the marker: ``/deployment-rescue/`` is handed to the agent's rescue
    console (#1229, ``skeleton.system.rescue``), which decides by itself who may use it. Without
    the marker that address only leads to the platform's pages.
    """

    def __init__(self, get_response):
        from django.conf import settings

        self.get_response = get_response
        self.marker = settings.SKELETON_MAINTENANCE_MARKER
        self.smoke_paths = frozenset(getattr(settings, "SKELETON_DEPLOYMENT_SMOKE_PATHS", ()))
        token_file = getattr(settings, "SKELETON_DEPLOYMENT_SMOKE_TOKEN_FILE", None)
        self.smoke_token = Path(token_file).read_text().strip() if token_file else None
        if self.smoke_token and (not self.smoke_token.isascii() or len(self.smoke_token) < 32):
            raise ImproperlyConfigured("Deployment smoke token must have at least 32 ASCII characters.")
        self.confirmation = confirm_core(settings.SKELETON_DEPLOYMENT_STATE)

    def _private_smoke(self, request):
        import secrets

        header = request.headers.get("X-Skeleton-Deployment-Smoke", "")
        return bool(
            self.smoke_token
            and request.method in {"GET", "HEAD"}
            and request.path_info in self.smoke_paths
            and header.isascii()
            and secrets.compare_digest(header, self.smoke_token)
        )

    def __call__(self, request):
        from skeleton.common.maintenance_response import maintenance_response

        if request.path_info == "/health/release/":
            return release_response(request, self.confirmation)
        if self._private_smoke(request):
            return self.get_response(request)
        closed = bool(self.marker and Path(self.marker).exists())
        if request.path_info.startswith(RESCUE_PATH):
            from skeleton.system.rescue import is_rescue, rescue_response

            if is_rescue(request.path_info):
                return rescue_response(request, closed=closed)
        if closed:
            return maintenance_response(request)
        return self.get_response(request)
