"""The update rehearsal of the CI (#1004): from the latest published release, with data, to this tree.

Every pull request that touches the agent, a migration or the Compose files proves that an update
from the latest published version works over real data, and that a forced failure ends in the
automatic rollback (#999, #1000) with the data intact. The job (``.github/workflows/ci.yml``,
"Ensaio de atualização") runs, in order:

``packages``
    Four release packages signed by one throwaway key (publisher ``rehearsal``), from git
    worktrees of this repository: ``base`` (the latest ``vX.Y.Z`` tag, built by its own tools, so the
    same code and schema as the published release), ``next`` (this tree with the next minor
    version), and two of the next patch version with a migration that fails: ``fail-atomic`` (in
    the one transaction of ``migrate_atomic``, the way back needs no restore) and ``fail-restore``
    (``atomic = False``, migrated one by one: the way back restores the backup, with the image's
    PostgreSQL 18 client against the server 16).
``seed``
    The Python, run by ``manage.py shell`` of the base release in the web container, that creates
    identities, organizations and memberships through the public provisioning services.
``fingerprint-sql``
    The SQL, run as the superuser of the data server, whose single line is the fingerprint of the
    seeded rows, ``django_migrations`` and the shape of the schema.
``changed``
    ``true`` when the files changed since ``--base`` are ones the rehearsal covers.

Not part of the core: the core never imports ``tools/``.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER = "rehearsal"
TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
# What the rehearsal covers (#1004): a change here runs it on a pull request.
RELEVANT = (
    "deployment_agent/",
    "compose.yaml",
    "compose.sandbox.yaml",
    "Dockerfile",
    "deploy/",
    "requirements.lock",
    "tools/upgrade_rehearsal.py",
    "tools/upgrade_rehearsal.sh",
    ".github/workflows/ci.yml",
    "skeleton/system/management/commands/migrate_atomic.py",
    "skeleton/common/migration_operations.py",
    # The rescue console at the address of the site (#1229): the gate of the web and its relay.
    "skeleton/deployment.py",
    "skeleton/system/rescue.py",
)
SEED_PREFIX = "rehearsal"
SEEDED_TABLES = (
    "sk_accounts_user",
    "account_emailaddress",
    "sk_tenancy_organization",
    "sk_tenancy_membership",
)
FAILURE_TABLE = "rehearsal_failure"


# --------------------------------------------------------------------------- pure helpers


def latest_release_tag(tags: Iterable[str]) -> str:
    """The highest final ``vX.Y.Z`` tag (pre-releases and other tags are ignored)."""
    versions = [(tuple(int(part) for part in match.groups()), tag) for tag in tags if (match := TAG.fullmatch(tag))]
    if not versions:
        raise SystemExit("No vX.Y.Z tag: fetch the tags (actions/checkout with fetch-depth: 0).")
    return max(versions)[1]


def rehearsal_versions(base: str) -> dict[str, str]:
    """``base`` (X.Y.Z), ``next`` (the next minor) and ``failure`` (its next patch)."""
    match = TAG.fullmatch(f"v{base}")
    if match is None:
        raise SystemExit(f"Not a final version: {base}")
    major, minor, _ = (int(part) for part in match.groups())
    return {"base": base, "next": f"{major}.{minor + 1}.0", "failure": f"{major}.{minor + 1}.1"}


def relevant(paths: Iterable[str]) -> bool:
    return any(
        path == prefix or path.startswith(prefix) or "/migrations/" in path for path in paths for prefix in RELEVANT
    )


def failure_migration(leaf: str, *, atomic: bool) -> str:
    """A migration of ``sk_system`` after ``leaf`` that creates a table and then fails."""
    flag = "" if atomic else "    atomic = False  # Migrated one by one: the way back restores the backup.\n"
    return (
        '"""The failure the update rehearsal forces (#1004); never in a published release."""\n\n'
        "from django.db import migrations\n\n\n"
        "class Migration(migrations.Migration):\n"
        f"{flag}"
        f'    dependencies = [("sk_system", "{leaf}")]\n\n'
        "    operations = [\n"
        f'        migrations.RunSQL("CREATE TABLE {FAILURE_TABLE} (id integer)"),\n'
        '        migrations.RunSQL("SELECT 1 / 0"),\n'
        "    ]\n"
    )


def migration_leaf(directory: Path) -> str:
    names = sorted(path.stem for path in directory.glob("[0-9][0-9][0-9][0-9]_*.py"))
    if not names:
        raise SystemExit(f"No migration in {directory}")
    return names[-1]


def fingerprint_sql() -> str:
    """One line: md5 of the seeded rows, of django_migrations and of the schema's columns."""
    parts = [
        f"(SELECT coalesce(md5(string_agg(md5(t::text), ',' ORDER BY md5(t::text))), '') FROM skeleton.{table} t)"  # noqa: S608 - fixed table names
        for table in SEEDED_TABLES
    ]
    parts.append("(SELECT md5(string_agg(app || '.' || name, ',' ORDER BY app, name)) FROM skeleton.django_migrations)")
    parts.append(
        "(SELECT md5(string_agg(table_name || '.' || column_name || ':' || data_type, ','"
        " ORDER BY table_name, column_name)) FROM information_schema.columns WHERE table_schema = 'skeleton')"
    )
    return "SELECT concat_ws(' ', " + ", ".join(parts) + ");"


SEED = f'''
"""Seeded by tools/upgrade_rehearsal.py (#1004) through the public provisioning services."""
from allauth.account.models import EmailAddress

from skeleton.accounts.services import create_identity, create_organization
from skeleton.tenancy.context import system_context

with system_context(reason="rehearsal:seed"):
    people = []
    for name in ("ana", "bruno", "carla"):
        person = create_identity(email=f"{{name}}@{SEED_PREFIX}.example.test", password="Rehearsal-only-2026!")
        EmailAddress.objects.create(user=person, email=person.email, verified=True, primary=True)
        people.append(person)
for index, owner in enumerate(people[:2]):
    create_organization(owner=owner, slug=f"{SEED_PREFIX}-{{index}}", name=f"Rehearsal {{index}}")
print("seeded", len(people), "people and 2 organizations")
'''


# --------------------------------------------------------------------------- packages


def run(*command: str | Path, cwd: Path) -> None:
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def worktree(path: Path, ref: str) -> Path:
    if path.exists():
        run("git", "worktree", "remove", "--force", path, cwd=ROOT)
    run("git", "worktree", "add", "--detach", path, ref, cwd=ROOT)
    return path


PROJECT_VERSION = re.compile(r'(?m)^version = "([^"]+)"')


def tree_version(tree: Path) -> str:
    """The version the tree's ``pyproject.toml`` declares (the core's, which every versioned file follows)."""
    match = PROJECT_VERSION.search((tree / "pyproject.toml").read_text(encoding="utf-8"))
    if match is None:
        raise SystemExit(f"No version in {tree / 'pyproject.toml'}")
    return match.group(1)


def bump(tree: Path, version: str, *, base: str) -> None:
    """Write ``version`` in the tree's versioned files.

    ``release.py bump`` always starts from the latest tag's version (``base``). The release pull
    request (#1045) already carries the next version, above the tag: then the files are rewritten
    from the version the tree has, with the skill's own writer, and nothing is done when the tree
    is already at ``version``.
    """
    current = tree_version(tree)
    if current == version:
        print(f"= {tree.name} already at {version}", flush=True)
        return
    if current == base:
        run(sys.executable, ".claude/skills/dev-workflow/scripts/release.py", "bump", "--to", version, cwd=tree)
        return
    print(f"+ {tree.name}: {current} -> {version} (prepared release)", flush=True)
    rewrite_versions(tree, current, version)


def rewrite_versions(tree: Path, current: str, version: str) -> list[str]:
    scripts = str(tree / ".claude" / "skills" / "dev-workflow" / "scripts")
    sys.path.insert(0, scripts)
    try:
        from devflow.config import load
        from devflow.release import apply_version_files
        from devflow.semver import Version
    finally:
        sys.path.remove(scripts)
    return apply_version_files(load(tree), Version.parse(current), Version.parse(version))


def build(tree: Path, version: str, key: Path, out: Path) -> Path:
    """A release package of ``tree`` at ``version``, signed by ``key``, built by the tree's own tools."""
    wheels = out / f"wheels-{version}-{tree.name}"
    shutil.rmtree(wheels, ignore_errors=True)
    run(
        sys.executable,
        "-m",
        "pip",
        "wheel",
        "--no-deps",
        "--no-build-isolation",
        "--wheel-dir",
        wheels / "core",
        ".",
        cwd=tree,
    )
    agent: list[str | Path] = []
    # A tree before #1154 versions the agent with the core and its tool needs the agent wheel; a
    # later tree's tool stamps the transition agent itself.
    if tree_version(tree / "deployment_agent") == version:
        run(
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            wheels / "agent",
            "./deployment_agent",
            cwd=tree,
        )
        agent = ["--agent-wheel", next((wheels / "agent").glob("*.whl"))]
    target = out / f"build-{tree.name}"
    shutil.rmtree(target, ignore_errors=True)
    run(
        sys.executable,
        "tools/release_artifacts.py",
        "build",
        "--publisher",
        PUBLISHER,
        "--private-key",
        key,
        "--version",
        version,
        "--tag",
        f"v{version}",
        "--core-wheel",
        next((wheels / "core").glob("*.whl")),
        *agent,
        "--out",
        target,
        cwd=tree,
    )
    return next(target.glob("*.release.skapp"))


def packages(out: Path, base_tag: str | None) -> dict[str, str]:
    sys.path.insert(0, str(ROOT))
    from skeleton.system.packages import initialize_keys

    out.mkdir(parents=True, exist_ok=True)
    tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=ROOT, check=True, capture_output=True, text=True)
    tag = base_tag or latest_release_tag(tags.stdout.split())
    versions = rehearsal_versions(tag.removeprefix("v"))
    keys = out / "keys"
    shutil.rmtree(keys, ignore_errors=True)
    private, public = initialize_keys(keys / "private.pem", keys / "public.pem")
    trees = out / "trees"
    trees.mkdir(exist_ok=True)
    built = {"base": build(worktree(trees / "base", tag), versions["base"], private, out)}
    nxt = worktree(trees / "next", "HEAD")
    bump(nxt, versions["next"], base=versions["base"])
    built["next"] = build(nxt, versions["next"], private, out)
    for name, atomic in (("fail-atomic", True), ("fail-restore", False)):
        tree = worktree(trees / name, "HEAD")
        bump(tree, versions["failure"], base=versions["base"])
        migrations = tree / "skeleton" / "system" / "migrations"
        leaf = migration_leaf(migrations)
        (migrations / "9001_rehearsal_failure.py").write_text(failure_migration(leaf, atomic=atomic), encoding="utf-8")
        built[name] = build(tree, versions["failure"], private, out)
    stack = out / "stack"
    stack.mkdir(exist_ok=True)
    for name, path in built.items():
        shutil.copyfile(path, stack / f"{name}.release.skapp")
    shutil.copyfile(public, stack / "publisher.pub.pem")
    (stack / "seed.py").write_text(SEED, encoding="utf-8")
    result = {**versions, "tag": tag, "publisher": PUBLISHER, "next_tree": str(nxt)}
    (stack / "versions.json").write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
    return result


# --------------------------------------------------------------------------- command line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="upgrade_rehearsal")
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("packages", help="The four signed release packages and the seed")
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--base-tag", help="Instead of the latest vX.Y.Z tag")
    build_parser.add_argument("--from-latest-release", action="store_true", help="The default; kept for clarity")
    changed = commands.add_parser("changed", help="Print true when the rehearsal covers the changed files")
    changed.add_argument("--base", required=True)
    commands.add_parser("fingerprint-sql")
    commands.add_parser("seed")
    options = parser.parse_args(argv)
    if options.command == "packages":
        print(json.dumps(packages(options.out, options.base_tag), indent=2, sort_keys=True))
    elif options.command == "changed":
        diff = subprocess.run(
            ["git", "diff", "--name-only", f"{options.base}...HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        print("true" if relevant(diff.stdout.split()) else "false")
    elif options.command == "fingerprint-sql":
        print(fingerprint_sql())
    else:
        print(SEED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
