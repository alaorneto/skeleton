"""Generate the repository of a suite of apps (#1132, #1147) and add apps to an existing one.

A suite is a set of apps developed, versioned and installed together: one git repository with
``suite.json`` at its root (the suite manifest) and one directory per app, each made from the
same templates as ``skeleton_startapp`` and declaring ``suite`` in its manifest. Every member
carries the suite version; :mod:`skeleton.system.packaging.suite` checks it and moves it.

As the app generator, this never edits settings and never merges into an existing directory;
adding an app to a suite writes only the new app and the ``members`` of ``suite.json``.
"""

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from string import Template

from django.utils.translation import gettext

from skeleton.system.packages import PackageError, _stable_id, _version

from .app_scaffold import (
    CORE_REPOSITORY_URL,
    DISPLAY_NAME,
    TEMPLATE_ROOT,
    build_scaffold,
    core_docs_url,
    render_files,
    write_tree,
)
from .packaging.limits import MAX_SUITE_MEMBERS, SUITE_KIND, SUITES_CORE_MINIMUM
from .packaging.suite import SUITE_FILE, all_members, read_suite_file, suite_version, write_suite_file

SUITE_TEMPLATE_ROOT = TEMPLATE_ROOT / "suite"
# The repository directory: a plain, portable name (it is also the checkout path in CI).
DIRECTORY_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}\Z")
SUITE_LAYOUT = {
    "README.md": "README.md-tpl",
    "AGENTS.md": "AGENTS.md-tpl",
    ".gitattributes": "gitattributes-tpl",
    ".gitignore": "gitignore-tpl",
    "pyproject.toml": "pyproject.toml-tpl",
    ".github/workflows/ci.yml": "ci.yml-tpl",
    "docs/README.md": "docs-README.md-tpl",
}
# The suite icon: a stroke icon as the apps' menu icons (#842), drawn by the core's icon wrapper.
SUITE_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/>'
    '<rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg>\n'
)
SUITE_COMPATIBILITY = {"skeleton": f">={SUITES_CORE_MINIMUM},<1.0.0", "python": ">=3.12,<3.15"}


@dataclass(frozen=True)
class SuiteScaffold:
    directory: str
    suite_id: str
    name: str
    description: str
    publisher: str
    version: str
    apps: tuple  # ApplicationScaffold of each member, in the order given
    optional: tuple = ()  # app_id of the members that are optional

    @property
    def manifest(self):
        """The suite manifest (``suite.json``) of the new repository."""
        return {
            "manifest_version": 1,
            "kind": SUITE_KIND,
            "suite_id": self.suite_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "publisher": self.publisher,
            "compatibility": dict(SUITE_COMPATIBILITY),
            "members": {
                "required": [app.app_id for app in self.apps if app.app_id not in self.optional],
                "optional": [app.app_id for app in self.apps if app.app_id in self.optional],
            },
            "dependencies": {},
            "conflicts": {},
            "documentation_root": "docs",
            "icon": "icon.svg",
            "configuration": [],
        }


def member_app_id(suite_id, app_label):
    """Default app_id of a member: the suite id followed by the label (``_`` becomes ``-``)."""
    return f"{suite_id}.{app_label.replace('_', '-')}"


def parse_app_option(value, suite_id):
    """``label`` or ``label=app_id`` of ``--app``."""
    label, separator, app_id = value.partition("=")
    label, app_id = label.strip(), app_id.strip()
    if separator and not app_id:
        raise PackageError(f"--app {value!r}: give label=app_id or just the label.")
    return label, app_id or member_app_id(suite_id, label)


def build_suite_scaffold(
    *, directory, suite_id, publisher, apps, name=None, description="", version="0.1.0", optional_apps=()
):
    """Validate every input before anything is written; ``apps`` and ``optional_apps`` hold ``(label, app_id)``."""
    if not isinstance(directory, str) or not DIRECTORY_NAME.fullmatch(directory):
        raise PackageError("Suite directory must be lowercase letters, digits, '_' or '-', up to 100 characters.")
    _stable_id(suite_id)
    _stable_id(publisher)
    version = _version(version)
    name = name or directory
    if not DISPLAY_NAME.fullmatch(name) or name != name.strip():
        raise PackageError("Suite name must be 1-200 characters without quotes, backslashes or control characters.")
    if not isinstance(description, str) or len(description) > 4096 or "\x00" in description:
        raise PackageError("Invalid suite description.")
    if not apps:
        raise PackageError("A suite needs at least one required app (--app).")
    if len(apps) + len(optional_apps) > MAX_SUITE_MEMBERS:
        raise PackageError(f"A suite has at most {MAX_SUITE_MEMBERS} apps.")
    members = tuple(
        build_scaffold(app_label=label, app_id=app_id, publisher=publisher) for label, app_id in (*apps, *optional_apps)
    )
    for attribute in ("app_label", "package_name", "app_id"):
        values = [getattr(member, attribute) for member in members]
        if len(values) != len(set(values)):
            raise PackageError(f"Every app of the suite needs its own {attribute}.")
    if suite_id in {member.app_id for member in members}:
        raise PackageError("The suite id cannot be the app_id of one of its apps.")
    optional = tuple(app_id for _label, app_id in optional_apps)
    return SuiteScaffold(directory, suite_id, name, description, publisher, version, members, optional)


def _render(source, values):
    return Template((SUITE_TEMPLATE_ROOT / source).read_text(encoding="utf-8")).substitute(values)


def _core_values():
    from skeleton.versioning import core_version

    version = core_version()["version"]
    return {
        "skeleton_version": version,
        "core_docs": core_docs_url(version),
        "core_agents": f"{CORE_REPOSITORY_URL}/blob/{f'v{version}' if version else 'main'}/AGENTS.md",
    }


def member_files(member, *, suite):
    """The files of one member app: the app templates plus the app's own ``AGENTS.md``."""
    files = render_files(member, version=suite["version"], suite=suite)
    files["AGENTS.md"] = _render(
        "member-AGENTS.md-tpl",
        {
            "verbose_name": member.verbose_name,
            "app_label": member.app_label,
            "app_id": member.app_id,
            "suite_name": suite["name"],
            **_core_values(),
        },
    )
    return files


def render_suite_files(suite):
    """Map each relative path of the new suite repository to its text."""
    values = {
        **_core_values(),
        "directory": suite.directory,
        "suite_id": suite.suite_id,
        "suite_name": suite.name,
        "publisher": suite.publisher,
        "version": suite.version,
        "first_package": suite.apps[0].package_name,
        "description": suite.description or suite.name,
    }
    files = {target: _render(source, values) for target, source in SUITE_LAYOUT.items()}
    # The script of the standalone app repository (#1194): the core wheels checked by SHA256SUMS.
    files[".github/install-core.sh"] = Template(
        (TEMPLATE_ROOT / "install-core.sh-tpl").read_text(encoding="utf-8")
    ).substitute(values)
    files["icon.svg"] = SUITE_ICON
    manifest = suite.manifest
    for member in suite.apps:
        for relative, text in member_files(member, suite=manifest).items():
            files[f"{member.package_name}/{relative}"] = text
    return files


def create_suite(suite, parent):
    """Write the suite repository under ``parent/<directory>``; refuse an existing target."""
    target = Path(parent) / suite.directory
    files = render_suite_files(suite)
    target_root, names = write_tree(target, files)
    try:
        write_suite_file(target_root / SUITE_FILE, suite.manifest)
        read_suite_file(target_root / SUITE_FILE)
    except BaseException:
        shutil.rmtree(target_root, ignore_errors=True)
        raise
    return target_root, sorted([*names, SUITE_FILE])


def add_application_to_suite(scaffold, suite_root, *, optional=False):
    """Generate ``scaffold`` inside the suite at ``suite_root``, at the suite version, and list it in ``members``.

    Every member present first; the new app joins at the suite version, with the suite's
    publisher and ranges, as a required member or, with ``optional``, an optional one.
    ``suite.json`` is rewritten only after the app is in place.
    """
    suite_root = Path(suite_root)
    suite, members, version = suite_version(suite_root)
    behind = sorted(app_id for app_id, (_d, manifest) in members.items() if manifest["version"] != version)
    if behind:
        raise PackageError(
            f"Members at a version other than the suite's {version}: {', '.join(behind)}. Run package suite-doctor."
        )
    if scaffold.app_id in all_members(suite) or scaffold.app_id in members:
        raise PackageError(f"{scaffold.app_id} is already a member of the suite.")
    if scaffold.app_id == suite["suite_id"]:
        raise PackageError("The suite id cannot be the app_id of one of its apps.")
    if scaffold.publisher != suite["publisher"]:
        raise PackageError(f"Every app of the suite is published by {suite['publisher']}.")
    if len(all_members(suite)) >= MAX_SUITE_MEMBERS:
        raise PackageError(f"A suite has at most {MAX_SUITE_MEMBERS} apps.")
    taken = {manifest["app_label"] for _directory, manifest in members.values()}
    if scaffold.app_label in taken:
        raise PackageError(f"The suite already has an app labelled {scaffold.app_label}.")
    group = "optional" if optional else "required"
    updated = {**suite, "members": {**suite["members"], group: [*suite["members"][group], scaffold.app_id]}}
    target, names = write_tree(suite_root / scaffold.package_name, member_files(scaffold, suite=suite))
    try:
        write_suite_file(suite_root / SUITE_FILE, updated)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target, names, version


def suite_next_steps(suite):
    """Steps after ``skeleton_startsuite``."""
    labels = [member.app_label for member in suite.apps]
    paths = ",".join(f"/caminho/{suite.directory}/{member.package_name}" for member in suite.apps)
    return [
        gettext("Inicie o repositório: git init, git add -A, git commit (no diretório %(directory)s).")
        % {"directory": suite.directory},
        gettext(
            "Exporte SKELETON_DEV_APPS com o caminho de cada app, separados por vírgula (%(paths)s), "
            "e use o manage.py de um projeto do Skeleton."
        )
        % {"paths": paths},
        *(f"python manage.py makemigrations {label}" for label in labels),
        *(f"python manage.py record_infrastructure {label} --write" for label in labels),
        "python manage.py migrate",
        "python manage.py check_skeleton_schema",
        gettext("Atualize migrations.leaves no manifest.json de cada app e revise docs/ e o AGENTS.md de cada uma."),
        gettext(
            "Rode os testes de todas as apps na raiz da suíte com DJANGO_SETTINGS_MODULE=skeleton.testing.host.settings "
            "num banco *_skeleton_test (veja o README.md gerado)."
        ),
        f"python -m skeleton.system.packages suite-doctor {suite.directory} --git-ref HEAD",
        gettext(
            "Mude a versão de todas as apps de uma vez: python -m skeleton.system.packages suite-version "
            "%(directory)s <versão>."
        )
        % {"directory": suite.directory},
        gettext(
            "Publique a partir de uma tag: build de cada app com --git-ref e um único index com --suite "
            "%(directory)s/suite.json (veja o README.md gerado)."
        )
        % {"directory": suite.directory},
    ]


def suite_member_next_steps(scaffold, suite_root, version, *, optional=False):
    """Steps after ``skeleton_startapp --suite``."""
    joined = (
        gettext("A app entrou na suíte na versão %(version)s, como membro opcional (members.optional do suite.json).")
        if optional
        else gettext(
            "A app entrou na suíte na versão %(version)s, como membro obrigatório (members.required do suite.json)."
        )
    )
    return [
        joined % {"version": version},
        gettext("Acrescente %(path)s a SKELETON_DEV_APPS.")
        % {"path": Path(suite_root, scaffold.package_name).as_posix()},
        f"python manage.py makemigrations {scaffold.app_label}",
        f"python manage.py record_infrastructure {scaffold.app_label} --write",
        "python manage.py migrate",
        "python manage.py check_skeleton_schema",
        gettext(
            "Atualize migrations.leaves no manifest.json e revise docs/ e o AGENTS.md da app; para usar outra "
            "app da suíte, declare-a em dependencies e importe só o service_api dela."
        ),
        f"python -m skeleton.system.packages suite-doctor {Path(suite_root).as_posix()}",
    ]
