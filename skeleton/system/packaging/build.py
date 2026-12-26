"""Building and re-signing artifacts from an app source, with static migration leaves."""

import ast
import hashlib
import io
import json
import os
import zipfile
from base64 import b64encode
from pathlib import Path

from packaging.version import Version

from skeleton.common.search_sql import TEXT_SEARCH_CORE_MINIMUM
from skeleton.system.presentation import (
    required_presentation_core,
    validate_runtime_presentation,
)

from . import archive as artifacts
from . import limits
from .errors import PackageError, _fail
from .limits import (
    APP_INTEGRATIONS_CORE_MINIMUM,
    BUILD_EXCLUDED_DIRECTORIES,
    INSTANCE_SECRETS_CORE_MINIMUM,
    PORTAL_CORE_MINIMUM,
    SERVICE_API_CORE_MINIMUM,
)
from .manifest import (
    CONNECTION_STEPS_CORE_MINIMUM,
    INSTANCE_REQUIREMENTS_CORE_MINIMUM,
    MANY_OUTBOUND_HOSTS_CORE_MINIMUM,
    PERMANENT_PUBLIC_LINKS_CORE_MINIMUM,
    POSTING_PUBLIC_LINKS_CORE_MINIMUM,
    load_manifest,
    validate_manifest,
)
from .primitives import _path, _specifier, _stable_id, canonical_json
from .signing import _private_key
from .zipio import read_member


def _role(path):
    if path.startswith("wheels/"):
        return "wheel"
    if "/migrations/" in path:
        return "migration"
    if "/templates/" in path:
        return "template"
    if "/static/" in path:
        return "static"
    if "/docs/" in path:
        return "documentation"
    return "code" if path.endswith(".py") else "data"


def _uses_fragment_index(data):
    """Reconhece a operação em migrations escritas à mão ou pelo Django, sem importar a app."""
    if b"InstallSearchFragmentIndex" not in data:
        return False
    try:
        nodes = ast.walk(ast.parse(data))
    except (SyntaxError, ValueError):
        return False
    return any(
        isinstance(node, ast.alias)
        and node.name == "InstallSearchFragmentIndex"
        or isinstance(node, ast.Attribute)
        and node.attr == "InstallSearchFragmentIndex"
        for node in nodes
    )


def build_artifact(manifest, payloads, output_path, private_key_path):
    """Build app/core from a complete mapping of archive path -> regular local file."""
    m = json.loads(canonical_json(manifest))
    if type(m.get("manifest_version")) is not int or m["manifest_version"] not in (1, 2):
        _fail("Unsupported manifest format.")
    # Building a new artifact is a new publication, unlike reading/resigning a
    # historical artifact whose canonical bytes must remain unchanged.
    m["manifest_version"] = 2
    if m.get("kind") == "app":
        validate_runtime_presentation(m["runtime"], m["app_label"], error_class=PackageError)
        minimum = required_presentation_core(m["runtime"])
        if "service_api" in m["runtime"]:
            minimum = max(minimum, SERVICE_API_CORE_MINIMUM, key=Version)
        if any(m["runtime"].get(key) for key in ("portal_urls", "portal_api_urls")):
            minimum = max(minimum, PORTAL_CORE_MINIMUM, key=Version)
        # Hosts, secrets, inbound webhooks and public links (#1200): only a core that knows them.
        if any(key in m["runtime"] for key in ("outbound_hosts", "secret_fields", "inbound_webhooks", "public_links")):
            minimum = max(minimum, APP_INTEGRATIONS_CORE_MINIMUM, key=Version)
        # More hosts than the first limit (#1476): only a core that accepts them.
        if len(m["runtime"].get("outbound_hosts", ())) > limits.MAX_OUTBOUND_HOSTS:
            minimum = max(minimum, MANY_OUTBOUND_HOSTS_CORE_MINIMUM, key=Version)
        # A secret of the instance (#1208): only a core that stores and shows it.
        if any(entry.get("scope") == "instance" for entry in m["runtime"].get("secret_fields", ())):
            minimum = max(minimum, INSTANCE_SECRETS_CORE_MINIMUM, key=Version)
        # A permanent public link or one that reads its query (#1404): only a core that serves them.
        if any("permanent" in entry or "query" in entry for entry in m["runtime"].get("public_links", ())):
            minimum = max(minimum, PERMANENT_PUBLIC_LINKS_CORE_MINIMUM, key=Version)
        # A permanent public link that takes a form (#1453): only a core that answers its POST.
        if any("accepts_post" in entry for entry in m["runtime"].get("public_links", ())):
            minimum = max(minimum, POSTING_PUBLIC_LINKS_CORE_MINIMUM, key=Version)
        # The steps to connect the app (#1486): only a core that shows them.
        if "connection_steps" in m["runtime"]:
            minimum = max(minimum, CONNECTION_STEPS_CORE_MINIMUM, key=Version)
        # What the app needs from the instance (#1546): only a core that reads it.
        if "requirements" in m["runtime"]:
            minimum = max(minimum, INSTANCE_REQUIREMENTS_CORE_MINIMUM, key=Version)
        m["compatibility"]["skeleton"] = _specifier(m["compatibility"]["skeleton"] + ",>=" + minimum)
    m["files"] = []
    contents = {}
    for name, source in sorted(payloads.items()):
        _path(name)
        source = Path(source)
        if source.is_symlink() or not source.is_file():
            _fail("Payload must be regular files, never links.")
        if source.stat().st_size > limits.MAX_FILE_BYTES:
            _fail("Payload file too large.")
        data = source.read_bytes()
        contents[name] = data
        # O manifesto fonte do exemplo também serve a ensaios com versões antigas.
        # Um pacote novo deve exigir a versão que sabe aplicar a operação (#1361).
        if (
            m["kind"] == "app"
            and name.startswith("app/migrations/")
            and name.endswith(".py")
            and _uses_fragment_index(data)
        ):
            m["compatibility"]["skeleton"] = _specifier(
                m["compatibility"]["skeleton"] + ",>=" + TEXT_SEARCH_CORE_MINIMUM
            )
        m["files"].append(
            {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "role": _role(name)}
        )
    for dependency in m["python_dependencies"]:
        if dependency["wheel"] not in contents:
            _fail("Declared wheel is missing.")
        dependency["sha256"] = hashlib.sha256(contents[dependency["wheel"]]).hexdigest()
    m = validate_manifest(m)
    raw = canonical_json(m)
    key = _private_key(private_key_path)
    output = Path(output_path)
    if output.exists():
        _fail("Output already exists; releases are immutable.")
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            created = True
            archive.writestr("manifest.json", raw)
            archive.writestr("manifest.sig", b64encode(key.sign(raw)))
            for name, data in contents.items():
                archive.writestr(name, data)
        artifacts.validate_package(output, {m["publisher"]: key.public_key()})
    except Exception:
        if created:  # Only what this process created: a concurrent output is never removed (#255).
            output.unlink(missing_ok=True)
        raise
    return output


def _literal_dependencies(tree):
    """Same-file Migration.dependencies as (label, name) pairs; None when not a plain literal."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Migration":
            for statement in node.body:
                if isinstance(statement, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "dependencies" for target in statement.targets
                ):
                    if not isinstance(statement.value, (ast.List, ast.Tuple)):
                        return None
                    pairs = []
                    for element in statement.value.elts:
                        if (
                            isinstance(element, ast.Tuple)
                            and len(element.elts) == 2
                            and all(
                                isinstance(item, ast.Constant) and isinstance(item.value, str) for item in element.elts
                            )
                        ):
                            pairs.append((element.elts[0].value, element.elts[1].value))
                        # Calls such as swappable_dependency() never name this app's own migrations.
                    return pairs
            return []
    return None


def static_migration_leaves(migrations_dir, app_label):
    """Leaf migration names from source, without importing code; None when undeterminable."""
    directory = Path(migrations_dir)
    if not directory.is_dir():
        return set()
    names, referenced = set(), set()
    for path in sorted(directory.glob("*.py")):
        if path.name == "__init__.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
        except (SyntaxError, UnicodeDecodeError, ValueError):
            return None
        dependencies = _literal_dependencies(tree)
        if dependencies is None:
            return None
        names.add(path.stem)
        referenced.update(name for label, name in dependencies if label == app_label)
    return names - referenced


def check_migration_leaves(app_root, manifest):
    """Message describing a leaves mismatch, or None when they agree or cannot be determined."""
    actual = static_migration_leaves(Path(app_root) / "migrations", manifest["app_label"])
    declared = set(manifest["migrations"]["leaves"])
    if actual is None or actual == declared:
        return None
    return f"Manifest migrations.leaves {sorted(declared)} differ from the migration files {sorted(actual)}."


def migration_rule_errors(app_root, manifest):
    """The E054/W054 violations of an app's own migrations, read from the files (#1011)."""
    from skeleton.system.migration_rules import record_tables_in, scan_migrations

    directory = Path(app_root) / "migrations"
    if not directory.is_dir():
        return []
    return scan_migrations(directory, record_tables_in(directory, manifest["app_label"]), relative_to=Path(app_root))


def migration_rule_error(app_root, manifest):
    """The first E054 violation as a message, or None; W054 never refuses a build."""
    for violation in migration_rule_errors(app_root, manifest):
        if violation.is_error:
            return f"{violation.code} {violation.path}:{violation.line} ({violation.operation}): {violation.message}"
    return None


def _scan_application_root(root, manifest_source):
    """Archive payloads plus (code, message, path) violations the build rejects, in walk order."""
    payloads, violations = {}, []
    for current, directories, filenames in os.walk(root, followlinks=False):
        for name in list(directories):
            candidate = Path(current) / name
            if candidate.is_symlink():
                relative = candidate.relative_to(root).as_posix()
                violations.append(("symlink", "Application root contains a symlink.", relative))
            if name in BUILD_EXCLUDED_DIRECTORIES:
                directories.remove(name)
        for name in filenames:
            source = Path(current) / name
            relative = source.relative_to(root).as_posix()
            if source.is_symlink():
                violations.append(("symlink", "Application root contains a symlink.", relative))
                continue
            if name.endswith((".pyc", ".pyo")) or source.resolve() == manifest_source:
                continue
            if (
                any(part.startswith(".") for part in source.relative_to(root).parts)
                or name == ".env"
                or name.endswith(".sqlite3")  # the instance configuration store and its copies
                or name.endswith((".pem", ".key"))
            ):
                violations.append(("private_file", "Private files must not be packaged.", relative))
                continue
            payloads["app/" + relative] = source
    return payloads, violations


def build_package(app_root, manifest_path, output_path, private_key_path, wheels=()):
    root = Path(app_root).resolve()
    manifest = load_manifest(manifest_path)
    if manifest["kind"] != "app":
        _fail("build_package requires an application manifest.")
    leaves_problem = check_migration_leaves(root, manifest)
    if leaves_problem:
        _fail(leaves_problem)
    rule = migration_rule_error(root, manifest)
    if rule:
        _fail(rule)  # What the record guards would refuse in production (#1011).
    if "service_api" not in manifest["runtime"]:
        # Historical artifacts without it still load; a new publication must declare its service API.
        _fail("New releases require runtime.service_api (docs/service-api.md).")
    output = Path(output_path).resolve()
    if output.is_relative_to(root):
        _fail("Build output must be outside the application root.")
    payloads, violations = _scan_application_root(root, Path(manifest_path).resolve())
    if violations:
        _fail(violations[0][1])
    from .themes import instance_theme_problems

    for slug, code, message, path, _line in instance_theme_problems(root, manifest):
        _fail(f"Instance theme {slug} is invalid ({code}{': ' + path if path else ''}): {message}")
    from .landing_pages import landing_page_problems

    for slug, code, message, path, line in landing_page_problems(root, manifest):
        where = f": {path}{f':{line}' if line else ''}" if path else ""
        _fail(f"Landing page {slug} is invalid ({code}{where}): {message}")
    from .document_templates import document_template_problems

    for slug, code, message, path in document_template_problems(root, manifest):
        _fail(f"Document template {slug} is invalid ({code}{': ' + path if path else ''}): {message}")
    from .help_articles import help_problems

    for code, message, path in help_problems(root, manifest):
        _fail(f"Help articles are invalid ({code}{': ' + path if path else ''}): {message}")
    for wheel in wheels:
        wheel = Path(wheel)
        name = "wheels/" + wheel.name
        if name in payloads:
            _fail("Duplicate supplied wheel.")
        payloads[name] = wheel
    # Runtime uses the same canonical contract after relocation; the package's
    # root signed manifest remains authoritative (no circular inventory hash).
    return build_artifact(manifest, payloads, output_path, private_key_path)


def sign_package(path, output_path, private_key_path, *, publisher=None):
    """Inspect all hashes/structure first, then republish with an operator signature."""
    package = artifacts.validate_archive(path)
    m = package.manifest
    if publisher is not None:
        m["publisher"] = _stable_id(publisher)
    m = validate_manifest(m)
    output = Path(output_path)
    if output.exists():
        _fail("Signed output must be a new artifact.")
    key = _private_key(private_key_path)
    raw = canonical_json(m)
    created = False
    try:
        with (
            zipfile.ZipFile(io.BytesIO(package._snapshot)) as source,
            zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as target,
        ):
            created = True
            target.writestr("manifest.json", raw)
            target.writestr("manifest.sig", b64encode(key.sign(raw)))
            for item in m["files"]:
                data = read_member(source, source.getinfo(item["path"]))
                if hashlib.sha256(data).hexdigest() != item["sha256"]:
                    _fail("Payload changed during signing.")
                target.writestr(item["path"], data)
        artifacts.validate_package(output, {m["publisher"]: key.public_key()})
    except Exception:
        if created:
            output.unlink(missing_ok=True)
        raise
    return output
