"""The pure parts of the CI update rehearsal (#1004): which release, which versions, which failure."""

import ast

import pytest

from tools import upgrade_rehearsal as rehearsal


def test_the_base_is_the_highest_final_release_tag():
    tags = ["v0.9.0", "v0.12.0", "v0.11.1", "v0.13.0-beta.1", "v0.10.10", "nightly", "v1.0"]
    assert rehearsal.latest_release_tag(tags) == "v0.12.0"
    with pytest.raises(SystemExit):
        rehearsal.latest_release_tag(["nightly"])


def test_the_next_minor_and_its_patch():
    assert rehearsal.rehearsal_versions("0.12.0") == {"base": "0.12.0", "next": "0.13.0", "failure": "0.13.1"}
    assert rehearsal.rehearsal_versions("1.4.2")["next"] == "1.5.0"


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["deployment_agent/rollout.py"], True),
        (["skeleton/flows/migrations/0010_x.py"], True),
        (["compose.yaml"], True),
        (["skeleton/system/management/commands/migrate_atomic.py"], True),
        (["skeleton/system/rescue.py"], True),
        (["docs/testing.md", "skeleton/web/templates/x.html"], False),
    ],
)
def test_a_pull_request_runs_the_rehearsal_only_when_it_touches_what_it_covers(paths, expected):
    assert rehearsal.relevant(paths) is expected


@pytest.mark.parametrize("atomic", [True, False])
def test_the_forced_failure_is_a_valid_migration_that_creates_a_table_then_fails(atomic):
    source = rehearsal.failure_migration("0042_last", atomic=atomic)
    tree = ast.parse(source)
    namespace: dict = {}
    exec(compile(tree, "9001_rehearsal_failure.py", "exec"), namespace)  # noqa: S102 - the generated text itself
    migration = namespace["Migration"]("9001_rehearsal_failure", "sk_system")
    assert migration.dependencies == [("sk_system", "0042_last")]
    assert migration.atomic is atomic
    assert [operation.sql for operation in migration.operations] == [
        f"CREATE TABLE {rehearsal.FAILURE_TABLE} (id integer)",
        "SELECT 1 / 0",
    ]


def test_the_latest_migration_of_a_directory(tmp_path):
    for name in ("0001_initial.py", "0010_more.py", "0002_x.py", "__init__.py"):
        (tmp_path / name).write_text("")
    assert rehearsal.migration_leaf(tmp_path) == "0010_more"


def test_the_fingerprint_reads_every_seeded_table_the_migrations_and_the_schema():
    sql = rehearsal.fingerprint_sql()
    for table in rehearsal.SEEDED_TABLES:
        assert f"FROM skeleton.{table} t" in sql
    assert "skeleton.django_migrations" in sql and "information_schema.columns" in sql
    ast.parse(rehearsal.SEED)  # The seed is valid Python for manage.py shell.


VERSIONED = (
    ".github/dev-workflow.toml",
    "pyproject.toml",
    "deployment_agent/pyproject.toml",
    "skeleton_protocol/pyproject.toml",
    "skeleton/contrib/calendar/manifest.json",
    "skeleton/contrib/calendar/docs/service-api.md",
    "skeleton/contrib/ledger/manifest.json",
    "skeleton/contrib/ledger/docs/service-api.md",
    "skeleton/contrib/helpcenter/manifest.json",
    "skeleton/contrib/helpcenter/docs/service-api.md",
    "skeleton/contrib/support/manifest.json",
    "skeleton/contrib/support/docs/service-api.md",
    "docs/deployment.md",
    "docs/extending.md",
    "docs/service-api.md",
)


@pytest.fixture
def tree(tmp_path):
    """A copy of the versioned files, the workflow config and the skill: what ``bump`` touches."""
    import shutil

    for name in VERSIONED:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rehearsal.ROOT / name, target)
    skill = ".claude/skills/dev-workflow/scripts"
    shutil.copytree(rehearsal.ROOT / skill, tmp_path / skill, ignore=shutil.ignore_patterns("__pycache__"))
    return tmp_path


def test_a_tree_at_the_tag_version_is_bumped_by_the_skill(tree, monkeypatch):
    calls = []
    monkeypatch.setattr(rehearsal, "run", lambda *command, cwd: calls.append((command, cwd)))
    current = rehearsal.tree_version(tree)
    rehearsal.bump(tree, "99.1.0", base=current)
    assert calls and calls[0][0][1:] == (".claude/skills/dev-workflow/scripts/release.py", "bump", "--to", "99.1.0")


def test_a_tree_already_at_the_version_is_left_alone(tree, monkeypatch):
    monkeypatch.setattr(rehearsal, "run", lambda *command, cwd: pytest.fail("nothing to run"))
    current = rehearsal.tree_version(tree)
    rehearsal.bump(tree, current, base="0.0.1")
    assert rehearsal.tree_version(tree) == current


def test_a_prepared_release_is_bumped_from_the_version_it_carries(tree, monkeypatch):
    """The release pull request (#1045): its files carry the next version, above the latest tag."""
    monkeypatch.setattr(rehearsal, "run", lambda *command, cwd: pytest.fail("release.py starts from the tag"))
    base = rehearsal.tree_version(tree)
    prepared = "98.0.0"
    rehearsal.rewrite_versions(tree, base, prepared)
    assert rehearsal.tree_version(tree) == prepared
    rehearsal.bump(tree, "98.0.1", base=base)
    assert rehearsal.tree_version(tree) == "98.0.1"
    agent = (tree / "deployment_agent" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "98.0.1"' not in agent  # The agent has its own version (#1154).
    assert '"version": "98.0.1"' in (tree / "skeleton/contrib/ledger/manifest.json").read_text(encoding="utf-8")
