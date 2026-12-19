"""Generate a new project application from the templates in ``app_template/``.

Rendering is pure and validated before anything touches the disk: the manifest
goes through :func:`skeleton.system.packages.validate_manifest` and the target
directory is created exclusively, so an existing app is never merged or
overwritten. Settings are never edited; the caller prints the next steps.
"""

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from string import Template

from django.utils.translation import gettext

from skeleton.system.packages import (
    PackageError,
    _identifier,
    _stable_id,
    manifest_template,
    validate_manifest,
)

TEMPLATE_ROOT = Path(__file__).resolve().parent / "app_template"
# Public repository of the core; the generated docs link to its docs at the installed tag.
CORE_REPOSITORY_URL = "https://github.com/alaorneto/skeleton"
MODEL_NAME = re.compile(r"[A-Z][A-Za-z0-9]{0,62}\Z")
# Escrito em literais Python e Markdown: sem aspas, barras invertidas ou controles.
DISPLAY_NAME = re.compile(r"[^\"'\\\x00-\x1f\x7f]{1,200}\Z")


@dataclass(frozen=True)
class ApplicationScaffold:
    app_label: str
    package_name: str
    app_id: str
    publisher: str
    model: str
    verbose_name: str
    theme_slug: str = ""  # --with-theme (#645): one instance theme under themes/<slug>/.

    @property
    def config_class(self) -> str:
        return "".join(part.capitalize() for part in self.package_name.split("_")) + "Config"

    @property
    def service_class(self) -> str:
        return f"{self.model}Service"

    @property
    def model_lower(self) -> str:
        return self.model.lower()

    @property
    def table_key(self) -> str:
        return f"{self.app_label}.{self.model_lower}"

    @property
    def app_config(self) -> str:
        return f"applications.{self.package_name}.apps.{self.config_class}"


def build_scaffold(
    *, app_label, app_id, publisher, model="Item", package_name=None, verbose_name=None, theme_slug=None
):
    """Validate the inputs with the package validators and return the scaffold."""
    from .packaging.limits import INSTANCE_THEME_SLUG

    if theme_slug is not None and (not isinstance(theme_slug, str) or not INSTANCE_THEME_SLUG.fullmatch(theme_slug)):
        raise PackageError("Theme slug must be lowercase letters, digits and hyphens, starting with a letter.")
    package_name = package_name or app_label
    _identifier(app_label)
    _identifier(package_name)
    _stable_id(app_id)
    _stable_id(publisher)
    if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
        raise PackageError("Model name must be a CamelCase Python identifier.")
    verbose_name = verbose_name or app_label
    if not DISPLAY_NAME.fullmatch(verbose_name) or verbose_name != verbose_name.strip():
        raise PackageError("Display name must be 1-200 characters without quotes, backslashes or control characters.")
    return ApplicationScaffold(app_label, package_name, app_id, publisher, model, verbose_name, theme_slug or "")


def scaffold_manifest(scaffold, *, version="0.1.0", suite=None):
    """Canonical v2 manifest from ``manifest_template`` with the generated runtime and service API.

    ``version`` is the suite version when the app joins a suite (#1132); ``suite`` is then the
    suite manifest (#1147), whose id and core range the member declares.
    """
    from skeleton.common.search_sql import TEXT_SEARCH_CORE_MINIMUM

    manifest = manifest_template(
        version=version,
        app_id=scaffold.app_id,
        app_label=scaffold.app_label,
        package_name=scaffold.package_name,
        publisher=scaffold.publisher,
        app_config_class=scaffold.config_class,
        service_classes=[scaffold.service_class],
    )
    # A primeira migration de infraestrutura inclui InstallSearchFragmentIndex.
    manifest["compatibility"]["skeleton"] = f">={TEXT_SEARCH_CORE_MINIMUM},<1.0.0"
    prefix = f"applications.{scaffold.package_name}"
    manifest["name"] = scaffold.verbose_name
    manifest["description"] = gettext("%(verbose_name)s: app gerada por skeleton_startapp") % {
        "verbose_name": scaffold.verbose_name
    }
    manifest["runtime"]["urls"] = f"{prefix}.urls"
    manifest["runtime"]["api_urls"] = f"{prefix}.api_urls"
    manifest["runtime"]["navigation"] = [
        {
            "label": scaffold.verbose_name,
            "url_name": f"{scaffold.app_label}:home",
            "table_key": scaffold.table_key,
            "action": "read",
        }
    ]
    if scaffold.theme_slug:
        from .packaging.limits import INSTANCE_THEMES_CORE_MINIMUM
        from .packaging.primitives import _core_floor_at_least

        manifest["runtime"]["instance_themes"] = [
            {"slug": scaffold.theme_slug, "path": f"themes/{scaffold.theme_slug}"}
        ]
        if not _core_floor_at_least(manifest["compatibility"]["skeleton"], INSTANCE_THEMES_CORE_MINIMUM):
            manifest["compatibility"]["skeleton"] = f">={INSTANCE_THEMES_CORE_MINIMUM},<1.0.0"
    if suite is not None:
        manifest["suite"] = suite["suite_id"]
        manifest["compatibility"]["skeleton"] = suite["compatibility"]["skeleton"]
        manifest["compatibility"]["python"] = suite["compatibility"]["python"]
    return validate_manifest(manifest)


THEME_CSS = """/*
 * Tema da instância trazido por esta app (docs/themes.md do núcleo).
 * Use só os tokens do contrato (--color-*, --radius-*, --font-*, --shadow-*), tokens com o prefixo
 * da app e regras sobre as classes de componente estáveis. Nada de url(), @import nem o sinal de
 * menor, nem aqui nos comentários. Confira com: python manage.py appearance check-package themes/SLUG
 */
:root {
}
"""


def scaffold_theme_files(scaffold, manifest):
    """``themes/<slug>/theme.json`` and ``theme.css`` of ``--with-theme`` (#645)."""
    slug = scaffold.theme_slug
    theme = {
        "format": 1,
        "id": f"{scaffold.app_id}.theme.{slug}",
        "version": manifest["version"],
        "name": scaffold.verbose_name[:80],
        "compatibility": {"skeleton": manifest["compatibility"]["skeleton"]},
        "tokens": {"brand_color": "", "radius": "default"},  # No font: the core default, on any core.
        "css": "theme.css",
    }
    return {
        f"themes/{slug}/theme.json": json.dumps(theme, ensure_ascii=False, indent=2) + "\n",
        f"themes/{slug}/theme.css": THEME_CSS.replace("SLUG", slug),
    }


# Repository files of --standalone (#520): the app checkout is the root of its own git repository.
STANDALONE_LAYOUT = {
    ".gitattributes": "standalone/gitattributes-tpl",
    ".gitignore": "standalone/gitignore-tpl",
    ".github/workflows/ci.yml": "standalone/ci.yml-tpl",
    # Shared with the suite repository (#1194): the core wheels checked by the release SHA256SUMS.
    ".github/install-core.sh": "install-core.sh-tpl",
    "pyproject.toml": "standalone/pyproject.toml-tpl",
    "README.md": "standalone/README.md-tpl",
}


def core_docs_url(version):
    """Absolute base of the core docs at the tag of ``version``, valid wherever the app lives (#574).

    The generated docs never link outside the app by relative path: an app in its own repository or
    in a published package has no ``../../../docs``. An unknown version falls back to the default
    branch, still an address that resolves.
    """
    ref = f"v{version}" if version else "main"
    return f"{CORE_REPOSITORY_URL}/blob/{ref}/docs"


def render_files(scaffold, *, standalone=False, version="0.1.0", suite=None):
    """Map each relative path of the new app to its rendered text; ``version`` (and ``suite``) of its manifest."""
    from skeleton.versioning import core_version

    values = {
        "core_docs": core_docs_url(core_version()["version"]),
        "app_label": scaffold.app_label,
        "app_id": scaffold.app_id,
        "config_class": scaffold.config_class,
        "service_class": scaffold.service_class,
        "model": scaffold.model,
        "model_lower": scaffold.model_lower,
        "table_key": scaffold.table_key,
        "verbose_name": scaffold.verbose_name,
        "package_name": scaffold.package_name,
        "skeleton_version": core_version()["version"],
    }
    layout = {
        "__init__.py": "__init__.py-tpl",
        "apps.py": "apps.py-tpl",
        "models.py": "models.py-tpl",
        "service_api.py": "service_api.py-tpl",
        "views.py": "views.py-tpl",
        "urls.py": "urls.py-tpl",
        "api_urls.py": "api_urls.py-tpl",
        f"templates/{scaffold.app_label}/home.html": "home.html-tpl",
        f"templates/{scaffold.app_label}/summary.html": "summary.html-tpl",
        "docs/spec.md": "spec.md-tpl",
        "docs/adr.md": "adr.md-tpl",
        "docs/service-api.md": "service-api.md-tpl",
        "migrations/__init__.py": "__init__.py-tpl",
        "tests/__init__.py": "__init__.py-tpl",
        "tests/conftest.py": "conftest.py-tpl",
        "tests/test_service_api.py": "test_service_api.py-tpl",
    }
    if standalone:
        layout.update(STANDALONE_LAYOUT)
    files = {
        target: Template((TEMPLATE_ROOT / source).read_text(encoding="utf-8")).substitute(values)
        for target, source in layout.items()
    }
    manifest = scaffold_manifest(scaffold, version=version, suite=suite)
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if scaffold.theme_slug:
        files.update(scaffold_theme_files(scaffold, manifest))
    return files


def write_tree(target, files):
    """Create ``target`` exclusively and write ``files`` in it; remove it all on any failure."""
    target = Path(target)
    if target.exists() or target.is_symlink():
        raise PackageError(f"Target directory already exists: {target}")
    target.mkdir(parents=True)
    try:
        for relative, text in files.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                handle.write(text.encode("utf-8"))
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target, sorted(files)


def create_application(scaffold, directory, *, standalone=False):
    """Write the app under ``directory/<package_name>``; refuse an existing target.

    ``standalone`` adds the files of a git repository whose root is the app (#520).
    """
    return write_tree(Path(directory) / scaffold.package_name, render_files(scaffold, standalone=standalone))


def standalone_next_steps(scaffold):
    """Steps of an app generated as the root of its own repository (#520)."""
    label, package = scaffold.app_label, scaffold.package_name
    return [
        gettext("Inicie o repositório: git init, git add -A, git commit (no diretório %(package)s).")
        % {"package": package},
        gettext(
            "Exporte SKELETON_DEV_APPS com o caminho do checkout (o diretório precisa se chamar %(package)s) "
            "e use o manage.py de um projeto do Skeleton."
        )
        % {"package": package},
        f"python manage.py makemigrations {label}",
        f"python manage.py record_infrastructure {label} --write",
        gettext("Confira os índices de busca de search_fields na migration gerada."),
        "python manage.py migrate",
        "python manage.py check_skeleton_schema",
        gettext(
            "Atualize migrations.leaves no manifest.json (ex.: 0001_initial) e revise docs/spec.md, docs/adr.md "
            "e docs/service-api.md."
        ),
        gettext(
            "Rode os testes com DJANGO_SETTINGS_MODULE=skeleton.testing.host.settings num banco *_skeleton_test "
            "(python -m skeleton.testing.database provision prepara um banco descartável)."
        ),
        f"python -m skeleton.system.packages doctor {package} --git-ref HEAD",
        gettext(
            "Publique a partir de uma tag: python -m skeleton.system.packages build --app-root %(package)s "
            "--git-ref <tag> --output <fora da app>.skapp --private-key <chave privada>"
        )
        % {"package": package},
    ]


def next_steps(scaffold, *, standalone=False):
    if standalone:
        return standalone_next_steps(scaffold)
    label = scaffold.app_label
    return [
        gettext('Adicione "%(app_config)s" a PROJECT_APPS em config/settings/project.py.')
        % {"app_config": scaffold.app_config},
        f"python manage.py makemigrations {label}",
        f"python manage.py record_infrastructure {label} --write",
        gettext("Confira os índices de busca de search_fields na migration gerada."),
        "python manage.py migrate",
        "python manage.py sync_table_catalog",
        "python manage.py check_skeleton_schema",
        gettext(
            "Atualize migrations.leaves no manifest.json (ex.: 0001_initial) e revise docs/spec.md, docs/adr.md "
            "e docs/service-api.md."
        ),
        gettext(
            "Exponha em service_api.py (%(service_class)s) só o que outras apps precisam; rode assert_service_contract em tests/."
        )
        % {"service_class": scaffold.service_class},
        gettext(
            "Rode os testes da app: python -m pytest applications/%(package_name)s/tests com TEST_DATABASE_URL "
            "(role skeleton_runtime), TEST_MIGRATION_DATABASE_URL (role skeleton_owner) e "
            "SKELETON_TEST_ALLOW_SCHEMA_RESET=1, num banco *_skeleton_test."
        )
        % {"package_name": scaffold.package_name},
        f"python manage.py package doctor applications/{scaffold.package_name}",
        gettext(
            "Publique com: python manage.py package build --app-root applications/%(package_name)s --manifest applications/%(package_name)s/manifest.json --output <fora da app>.skapp --private-key <chave privada>"
        )
        % {"package_name": scaffold.package_name},
    ]
