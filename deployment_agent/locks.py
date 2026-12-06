"""Hash-locked environments of a release: parse, merge and build the lock (#929).

``deployment_agent.releases`` re-exports every name, which stays the import path.
"""

import re
import shutil
from collections.abc import Mapping, Sequence
from email.parser import BytesParser
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from zipfile import ZipFile

from packaging.markers import Marker, default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from skeleton_protocol.errors import PackageError
from skeleton_protocol.wheels import validate_wheel_set

from .environments import publisher_environment
from .storage import AgentError, atomic_bytes, atomic_json, file_hash
from .types import JSON, StrPath

if TYPE_CHECKING:
    from .config import Config
    from .storage import Store


def parse_lock(path: StrPath, target_environment: Mapping[str, Any] | None = None) -> JSON:
    return parse_lock_text(Path(path).read_text(), target_environment)


def parse_lock_text(text: str, target_environment: Mapping[str, Any] | None = None) -> JSON:
    text = text.replace("\\\n", " ")
    rows: JSON = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = line.split(" #", 1)[0].strip()
        hashes = re.findall(r"--hash=sha256:([a-f0-9]{64})", line)
        requirement_text = re.sub(r"\s*--hash=sha256:[a-f0-9]{64}", "", line).strip()
        try:
            requirement = Requirement(requirement_text)
        except Exception:  # noqa: BLE001 - any parse failure of the lock is the same refusal
            raise AgentError("invalid_requirements_lock") from None
        pins = list(requirement.specifier)
        if len(pins) != 1 or pins[0].operator != "==" or "*" in pins[0].version or requirement.url or not hashes:
            raise AgentError("unlocked_dependency")
        name = canonicalize_name(requirement.name)
        if requirement.marker and not requirement.marker.evaluate(
            cast(Mapping[str, Any], target_environment or default_environment())
        ):
            continue
        if name in rows:
            raise AgentError("duplicate_locked_dependency")
        rows[name] = {"version": pins[0].version, "hashes": set(hashes), "extras": set(requirement.extras)}
    return rows


def wheel_metadata(path: StrPath) -> tuple[str, str]:
    with ZipFile(path) as archive:
        entries = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(entries) != 1:
            raise AgentError("invalid_wheel")
        metadata = BytesParser().parsebytes(archive.read(entries[0]))
        return canonicalize_name(metadata["Name"]), metadata["Version"]


def _package_selections(manifests: Sequence[JSON], rows: JSON, target_environment: Mapping[str, Any]) -> JSON:
    """Exact pins the packages declare for the target; one version per distribution."""
    selections: JSON = {}
    for manifest in manifests:
        for dependency in manifest["python_dependencies"]:
            marker = dependency.get("marker")
            if marker:
                if not Marker(marker).evaluate(target_environment):
                    continue
            name = canonicalize_name(dependency["name"])
            version = dependency["version"]
            if name in selections and Version(selections[name]["version"]) != Version(version):
                raise AgentError("dependency_version_conflict", 409)
            record = selections.setdefault(
                name, {"version": version, "hashes": set(), "extras": rows.get(name, {}).get("extras", set())}
            )
            record["hashes"].add(dependency["sha256"])
    return selections


def _merge_project_lock(config: "Config", rows: JSON, target_environment: Mapping[str, Any]) -> None:
    """Add the derived project's own pins (project_requirements_lock) to the publisher's lock."""
    path = config.get("project_requirements_lock")
    if not path:
        return
    for name, row in parse_lock(path, target_environment).items():
        if name not in rows:
            rows[name] = row
        elif Version(rows[name]["version"]) != Version(row["version"]):
            raise AgentError("dependency_version_conflict", 409)
        else:
            rows[name]["hashes"] |= row["hashes"]
            rows[name]["extras"] |= row["extras"]


def build_lock(
    config: "Config",
    release: Path,
    manifests: Sequence[JSON],
    target_environment: Mapping[str, Any] | None = None,
    *,
    store: "Store | None" = None,
    core_digest: str | None = None,
) -> JSON:
    """Hash-locked requirements of a release: the publisher environment when the core came in a
    release package for this target (#495), else the operator lock and wheelhouse."""
    target_environment = target_environment or default_environment()
    staging = release / ".publisher-environment"
    try:
        return _build_lock(config, release, manifests, target_environment, store, core_digest, staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)  # Never left in the release (owned files, image).


def _build_lock(
    config: "Config",
    release: Path,
    manifests: Sequence[JSON],
    target_environment: Mapping[str, Any],
    store: "Store | None",
    core_digest: str | None,
    staging: Path,
) -> JSON:
    environment = (
        publisher_environment(config, store, core_digest, target_environment) if store and core_digest else None
    )
    extra_wheels: list[Path] = []
    if environment is None:
        rows = parse_lock(config["requirements_lock"], target_environment)
    else:
        rows = parse_lock(environment.materialize(staging), target_environment)
        _merge_project_lock(config, rows, target_environment)
        extra_wheels = list((staging / "wheels").glob("*.whl"))
    wheels = release / "wheels"
    rows.update(_package_selections(manifests, rows, target_environment))
    if "django-skeleton" not in rows or "django" not in rows:
        raise AgentError("missing_core_dependencies", 409)
    wheelhouse = Path(config["wheelhouse"])
    available: dict[str, set[str]] = {}
    for path in [*wheelhouse.glob("*.whl"), *extra_wheels, *wheels.glob("*.whl")]:
        name, version = wheel_metadata(path)
        value = file_hash(path)
        if name not in rows or Version(version) != Version(rows[name]["version"]) or value not in rows[name]["hashes"]:
            continue
        target = wheels / path.name
        if target.exists() and file_hash(target) != value:
            raise AgentError("wheel_filename_collision", 409)
        if not target.exists():
            shutil.copyfile(path, target)
        available.setdefault(name, set()).add(value)
    if any(name not in available for name in rows):
        raise AgentError("locked_wheel_unavailable", 409)
    for path in wheels.glob("*.whl"):
        name, version = wheel_metadata(path)
        if name not in available or file_hash(path) not in available[name]:
            path.unlink()
    try:
        ownership = validate_wheel_set(list(wheels.glob("*.whl")), target_environment=target_environment)
    except PackageError:
        raise AgentError("wheel_set_conflict", 409) from None
    atomic_json(release / "wheel-ownership.json", ownership, 0o644)
    lines = []
    for name, row in sorted(rows.items()):
        extras = f"[{','.join(sorted(row['extras']))}]" if row["extras"] else ""
        lines.append(
            f"{name}{extras}=={row['version']} "
            + " ".join(f"--hash=sha256:{value}" for value in sorted(available[name]))
        )
    atomic_bytes(release / "requirements.lock", ("\n".join(lines) + "\n").encode(), 0o644)
    return rows
