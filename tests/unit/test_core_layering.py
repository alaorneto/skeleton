"""Direction of imports between core packages (docs/architecture.md).

The exception list only shrinks: a new violation fails, and so does a listed
exception that no longer exists (delete its line).
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KERNEL = {"accounts", "tenancy", "access", "system", "audit"}
SURFACES = {"web", "api"}
UNRESTRICTED = {"web", "api", "setup", "conf", "contrib", "testing"}

# (file, imported module): reason and the issue that removes it.
KNOWN_EXCEPTIONS: dict[tuple[str, str], str] = {}


def _package(module):
    parts = module.split(".")
    return parts[1] if parts[0] == "skeleton" and len(parts) > 1 else None


def _imports(tree, module_name):
    def walk(node, typing_only):
        for child in ast.iter_child_nodes(node):
            test = getattr(child, "test", None)
            guarded = typing_only or (
                isinstance(child, ast.If) and getattr(test, "id", getattr(test, "attr", "")) == "TYPE_CHECKING"
            )
            if not guarded and isinstance(child, ast.Import):
                yield from (alias.name for alias in child.names)
            elif not guarded and isinstance(child, ast.ImportFrom):
                if child.level:
                    base = module_name.split(".")[: -child.level]
                    target = ".".join(base + ([child.module] if child.module else []))
                else:
                    target = child.module or ""
                if target == "skeleton":
                    yield from ("skeleton." + alias.name for alias in child.names)
                else:
                    yield target
            yield from walk(child, guarded)

    yield from walk(tree, False)


def _violates(source, target, filename):
    if target in (None, source):
        return False
    if source == "common":
        return True  # R1
    if source in KERNEL and target in SURFACES | {"service_api", "contrib"}:
        return True  # R2
    if {source, target} == SURFACES:
        return True  # R3
    if source == "service_api" and target in SURFACES:
        return True  # R4
    surface_module = "views" in filename or "urls" in filename
    return target in SURFACES and source not in UNRESTRICTED and not surface_module  # R5


def _found():
    found = set()
    for path in sorted((ROOT / "skeleton").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if "/migrations/" in relative or relative.count("/") < 2:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        source = relative.split("/")[1]
        for module in _imports(tree, relative[:-3].replace("/", ".")):
            if _violates(source, _package(module), path.name):
                found.add((relative, module))
    return found


def test_no_new_layering_violation():
    assert sorted(_found() - set(KNOWN_EXCEPTIONS)) == []


def test_known_exceptions_still_exist():
    # A fixed exception must be deleted from KNOWN_EXCEPTIONS in the same pull request.
    assert sorted(set(KNOWN_EXCEPTIONS) - _found()) == []


def _module_imports(directory, package):
    for path in sorted((ROOT / directory).rglob("*.py")):
        relative = path.relative_to(ROOT / directory).with_suffix("")
        module = ".".join([package, *relative.parts]).removesuffix(".__init__")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for target in _imports(tree, module if path.name != "__init__.py" else module + ".__init__"):
            yield path.relative_to(ROOT).as_posix(), target


def test_the_protocol_library_imports_neither_django_nor_the_core():
    """R6 (#1152): skeleton_protocol is installed without Django and without the core."""
    found = [
        (path, target)
        for path, target in _module_imports("skeleton_protocol", "skeleton_protocol")
        if target.split(".")[0] in {"django", "skeleton", "deployment_agent"}
    ]
    assert found == []


def test_the_core_reaches_the_protocol_library_only_through_its_packaging_seams():
    """Only the historical aliases and packaging import skeleton_protocol: the contract is always installed."""
    allowed_prefixes = ("skeleton/system/packaging/", "skeleton/instance/", "skeleton/system/packages.py")
    aliases = {
        "skeleton/versioning.py",
        "skeleton/system/dependencies.py",
        "skeleton/common/stroke_icons.py",
        "skeleton/system/deployment_client.py",
        "skeleton/system/joining.py",
    }
    found = sorted(
        {
            path
            for path, target in _module_imports("skeleton", "skeleton")
            if target.split(".")[0] == "skeleton_protocol"
            and not path.startswith(allowed_prefixes)
            and path not in aliases
        }
    )
    assert found == []
