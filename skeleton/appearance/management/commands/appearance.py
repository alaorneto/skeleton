"""``manage.py appearance``: the console of the instance brand and of theme packages.

- ``show`` (#592) prints the product name, the footer, the active theme and which images exist
  (yes/no), never a storage key.
- ``reset-theme`` (#595) is the emergency exit: back to the core theme, without an actor, in a
  ``system_context`` with the reason ``appearance.reset_theme``.
- ``check-package`` and ``build-package`` (#634) are for theme authors: they read a directory or
  a zip, check it like the installation does (format, AA contrast, core compatibility) and build
  a deterministic zip. They never open the database.
- ``install-package``, ``remove-package`` and ``list-themes`` (#637) are the operator's side:
  idempotent, for automated deployment, each in a ``system_context`` with its reason.
- ``export-theme`` (#638) writes any theme of the catalog as a package zip.
- ``landing-check`` and ``landing-build`` (#1471) are for landing page authors, without a database;
  ``landing-install`` is the operator's side: idempotent, and it never publishes the page.
"""

import os
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

REASON = "appearance.reset_theme"
INSTALL_REASON = "appearance.install_package"
REMOVE_REASON = "appearance.remove_package"
LANDING_REASON = "appearance.install_landing"


class Command(BaseCommand):
    help = "Marca da instância, saída de emergência do tema, pacotes de tema e landing pages."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("show", help="Mostra a marca e o tema ativo.")
        actions.add_parser("reset-theme", help="Volta ao tema do núcleo.")
        check = actions.add_parser("check-package", help="Confere um pacote de tema (diretório ou .zip).")
        check.add_argument("source")
        build = actions.add_parser("build-package", help="Confere um diretório e monta o .zip do pacote.")
        build.add_argument("source")
        build.add_argument("--output", required=True)
        build.add_argument("--force", action="store_true")
        install = actions.add_parser("install-package", help="Instala ou atualiza um pacote de tema (.zip).")
        install.add_argument("archive")
        remove = actions.add_parser("remove-package", help="Remove um pacote de tema instalado.")
        remove.add_argument("package_id")
        actions.add_parser("list-themes", help="Lista os temas do catálogo.")
        export = actions.add_parser("export-theme", help="Exporta um tema do catálogo como pacote (.zip).")
        which = export.add_mutually_exclusive_group(required=True)
        which.add_argument("--builtin")
        which.add_argument("--theme")
        which.add_argument("--package-id")
        export.add_argument("--output", required=True)
        export.add_argument("--include-brand", action="store_true")
        export.add_argument("--force", action="store_true")
        check = actions.add_parser("landing-check", help="Confere uma landing page (diretório ou .zip).")
        check.add_argument("source")
        build = actions.add_parser("landing-build", help="Confere um diretório e monta o .zip da landing page.")
        build.add_argument("source")
        build.add_argument("--output", required=True)
        build.add_argument("--force", action="store_true")
        install = actions.add_parser("landing-install", help="Instala ou atualiza uma landing page (.zip).")
        install.add_argument("archive")

    def handle(self, *args, **options):
        action = options["action"]
        if action == "reset-theme":
            return self._reset()
        if action == "check-package":
            return self._check_package(options["source"])
        if action == "build-package":
            return self._build_package(options["source"], options["output"], force=options["force"])
        if action == "install-package":
            return self._install_package(options["archive"])
        if action == "remove-package":
            return self._remove_package(options["package_id"])
        if action == "list-themes":
            return self._list_themes()
        if action == "export-theme":
            return self._export_theme(options)
        if action == "landing-check":
            return self._check_landing(options["source"])
        if action == "landing-build":
            return self._build_landing(options["source"], options["output"], force=options["force"])
        if action == "landing-install":
            return self._install_landing(options["archive"])
        return self._show()

    # ----------------------------------------------------------------------- brand

    def _show(self):
        from skeleton.appearance.services import current_brand
        from skeleton.appearance.snapshot import _load

        brand = current_brand()
        appearance = _load()  # Straight from the database, never the cache of this process.
        theme = "núcleo"
        if brand is not None and brand.active_theme_id:
            active = brand.active_theme
            if active is not None and active.source == "package":
                theme = f"pacote: {active.name} ({active.package_id} {active.package_version})"
            else:
                theme = f"personalizado: {active.name}" if active is not None else "núcleo"
        elif brand is not None and brand.builtin_theme:
            theme = f"pronto: {brand.builtin_theme}"
        elif brand is not None and brand.app_theme:
            from skeleton.appearance.app_themes import get_app_theme

            found = get_app_theme(brand.app_theme)
            label = brand.app_theme.split(":", 1)[0]
            theme = (
                f"da app {found.app_label}: {found.package.name}"
                if found is not None
                else f"da app {label} (não instalada; vale o tema do núcleo)"
            )
        origin = {"brand": "sim (enviado)", "theme": "sim (do tema)", "": "não"}

        def text(own, value, empty):
            if not value:
                return empty
            return value if own else f"{value} (do tema)"

        dark = origin[appearance.logo_source] if appearance.logo_dark_version else "não"
        lines = [
            f"Nome do produto: {text(brand and brand.product_name, appearance.product_name, 'Skeleton (padrão)')}",
            f"Rodapé: {text(brand and brand.footer_text, appearance.footer_text, '(vazio)')}",
            f"Tema ativo: {theme}",
            f"Logo: {origin[appearance.logo_source]}",
            f"Logo para o modo escuro: {dark}",
            f"Ícone: {origin[appearance.icon_source]}",
        ]
        self.stdout.write("\n".join(lines))

    def _reset(self):
        from skeleton.appearance.services import activate_theme, current_brand, revision_of
        from skeleton.appearance.snapshot import reset_appearance_cache
        from skeleton.tenancy.context import system_context

        with system_context(reason=REASON), transaction.atomic():
            activate_theme(actor=None, expected_revision=revision_of(current_brand()))
        reset_appearance_cache()
        self.stdout.write(self.style.SUCCESS("Tema do núcleo restaurado."))

    # ----------------------------------------------------------------------- packages (authors)

    def _read(self, source):
        """``(package, files)`` of a directory or a zip, checked like the installation does."""
        from django.core.exceptions import ValidationError

        from skeleton.appearance.package_format import (
            MAX_ARCHIVE_BYTES,
            ThemePackageError,
            archive_files,
            check_core_compatibility,
            directory_files,
            from_files,
        )
        from skeleton.appearance.package_messages import describe, package_error_message
        from skeleton.tenancy.branding import validate_brand_color
        from skeleton.versioning import core_version

        path = Path(source)
        try:
            if path.is_dir():
                files = directory_files(path)
            elif path.is_file():
                if path.stat().st_size > MAX_ARCHIVE_BYTES:
                    raise ThemePackageError("too_large")
                files = archive_files(path.read_bytes())
            else:
                raise CommandError(f"{source} não existe.")
            package = from_files(files)
            check_core_compatibility(package, core_version()["version"])
        except ThemePackageError as error:
            raise CommandError(f"ERRO {error.code}: {describe(error)}") from error
        if package.brand_color:
            try:
                validate_brand_color(package.brand_color)
            except ValidationError as error:
                message = package_error_message("brand_color")
                raise CommandError(f"ERRO brand_color: {message}") from error
        return package, files

    def _summary(self, package):
        kinds = {"logo": "logo", "logo_dark": "logo escuro", "icon": "ícone"}
        images = ", ".join(kinds[image.kind] for image in package.images) or "nenhuma"
        return "\n".join(
            [
                f"Pacote: {package.id} {package.version}",
                f"Nome: {package.name}",
                f"Cor: {package.brand_color or '(do núcleo)'} · cantos: {package.radius} · fonte: "
                f"{package.font_family or package.font}",
                f"Imagens: {images} · fontes: {len(package.fonts)} · CSS: {len(package.custom_css.encode())} bytes",
                f"Nome do produto: {package.product_name or '(não define)'}",
                f"Digest: {package.content_digest}",
            ]
        )

    def _check_package(self, source):
        package, _files = self._read(source)
        self.stdout.write(self._summary(package))
        self.stdout.write(self.style.SUCCESS("Pacote válido."))

    def _build_package(self, source, output, *, force):
        from skeleton.appearance.package_build import build_theme_zip, package_files
        from skeleton.appearance.package_format import read_theme_archive

        root, target = Path(source), Path(output)
        if not root.is_dir():
            raise CommandError("build-package recebe um diretório.")
        if target.resolve().is_relative_to(root.resolve()):
            raise CommandError("O arquivo de saída não pode ficar dentro do diretório do pacote.")
        if target.exists() and not force:
            raise CommandError(f"{output} já existe; use --force para substituir.")
        package, files = self._read(root)
        data = build_theme_zip(package_files(package, files))
        if read_theme_archive(data).content_digest != package.content_digest:  # Defence against a build bug.
            raise CommandError("O zip montado não confere com o diretório.")
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomically(target, data)
        self.stdout.write(f"{target} · {len(data)} bytes · {package.content_digest}")
        self.stdout.write(self.style.SUCCESS("Pacote montado."))

    # ----------------------------------------------------------------------- packages (operators)

    def _install_package(self, archive):
        from django.core.exceptions import ValidationError

        from skeleton.appearance.package_format import MAX_ARCHIVE_BYTES
        from skeleton.appearance.packages import install_theme_package
        from skeleton.appearance.snapshot import reset_appearance_cache
        from skeleton.tenancy.context import system_context

        path = Path(archive)
        if not path.is_file():
            raise CommandError(f"{archive} não existe.")
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise CommandError("O pacote pode ter até 4 MiB.")
        try:
            with system_context(reason=INSTALL_REASON), transaction.atomic():
                result = install_theme_package(actor=None, data=path.read_bytes())
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        reset_appearance_cache()
        theme = result.theme
        texts = {
            "installed": f"Pacote {theme.name} {theme.package_version} instalado (não ativado).",
            "updated": f"Pacote {theme.name} atualizado de {result.previous_version} para {theme.package_version}.",
            "unchanged": "Este pacote já está instalado; nada mudou.",
        }
        self.stdout.write(self.style.SUCCESS(texts[result.outcome]))

    def _remove_package(self, package_id):
        from django.core.exceptions import ValidationError

        from skeleton.appearance.models import InstanceTheme
        from skeleton.appearance.services import delete_theme
        from skeleton.appearance.snapshot import reset_appearance_cache
        from skeleton.tenancy.context import system_context

        with system_context(reason=REMOVE_REASON), transaction.atomic():
            theme = InstanceTheme.objects.filter(source="package", package_id=package_id).first()
            if theme is None:
                raise CommandError(f"Nenhum pacote instalado com o id {package_id}.")
            try:
                delete_theme(actor=None, theme_id=theme.pk, expected_revision=theme.revision)
            except ValidationError as error:
                raise CommandError("Este é o tema ativo. Ative outro tema antes de removê-lo.") from error
        reset_appearance_cache()
        self.stdout.write(self.style.SUCCESS(f"Pacote {package_id} removido."))

    def _list_themes(self):
        from skeleton.appearance.services import current_brand, list_themes
        from skeleton.appearance.themes import BUILTIN_THEMES

        brand = current_brand()
        active_builtin = brand.builtin_theme if brand else ""
        active_theme = brand.active_theme_id if brand else None
        mark = " (ativo)"
        core_active = not active_builtin and not active_theme and not (brand and brand.app_theme)
        lines = [f"núcleo · Cobalto e Ardósia{mark if core_active else ''}"]
        lines += [
            f"pronto · {values.name} ({slug}){mark if slug == active_builtin else ''}"
            for slug, values in BUILTIN_THEMES.items()
            if values.brand_color
        ]
        for theme in list_themes():
            active = mark if theme.pk == active_theme else ""
            if theme.source == "package":
                lines.append(f"pacote · {theme.name} · {theme.package_id} {theme.package_version}{active}")
            else:
                lines.append(f"personalizado · {theme.name}{active}")
        from skeleton.appearance.app_themes import app_themes

        active_app = brand.app_theme if brand else ""
        for key, item in sorted(app_themes().items()):
            active = mark if key == active_app else ""
            lines.append(f"app · {item.package.name} · {item.app_label} {item.app_version}{active}")
        self.stdout.write("\n".join(lines))

    def _export_theme(self, options):
        from django.core.exceptions import ValidationError

        from skeleton.appearance.export import export_theme_package
        from skeleton.appearance.models import InstanceTheme
        from skeleton.appearance.package_format import read_theme_archive
        from skeleton.tenancy.context import system_context

        target = Path(options["output"])
        if target.exists() and not options["force"]:
            raise CommandError(f"{options['output']} já existe; use --force para substituir.")
        with system_context(reason="appearance.export_theme"):
            theme_id = options["theme"]
            if options["package_id"]:
                found = InstanceTheme.objects.filter(source="package", package_id=options["package_id"]).first()
                if found is None:
                    raise CommandError(f"Nenhum pacote instalado com o id {options['package_id']}.")
                theme_id = found.pk
            try:
                _name, data = export_theme_package(
                    actor=None,
                    builtin=options["builtin"] or "",
                    theme_id=theme_id,
                    include_brand=options["include_brand"],
                )
            except ValidationError as error:
                raise CommandError(" ".join(error.messages)) from error
        package = read_theme_archive(data)
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomically(target, data)
        if package.id.startswith("local.theme."):
            self.stdout.write(f"Id local {package.id}: troque-o no theme.json antes de publicar.")
        self.stdout.write(f"{target} · {len(data)} bytes · {package.content_digest}")
        self.stdout.write(self.style.SUCCESS("Tema exportado."))

    # ----------------------------------------------------------------------- landing pages (#1471)

    def _read_landing(self, source):
        """The landing page of a directory or a zip, checked like the installation does."""
        from skeleton.appearance.landing_format import (
            MAX_ARCHIVE_BYTES,
            LandingError,
            check_landing_core,
            read_landing_archive,
            read_landing_directory,
        )
        from skeleton.appearance.landing_messages import describe_landing
        from skeleton.versioning import core_version

        path = Path(source)
        try:
            if path.is_dir():
                landing = read_landing_directory(path)
            elif path.is_file():
                if path.stat().st_size > MAX_ARCHIVE_BYTES:
                    raise LandingError("too_large")
                landing = read_landing_archive(path.read_bytes())
            else:
                raise CommandError(f"{source} não existe.")
            check_landing_core(landing, core_version()["version"])
        except LandingError as error:
            detail = f" ({error.detail})" if error.detail else ""
            raise CommandError(f"ERRO {error.code}: {describe_landing(error)}{detail}") from error
        return landing

    def _check_landing(self, source):
        landing = self._read_landing(source)
        size = sum(item.size for item in landing.files)
        names = {"platform": "plataforma", "organization": "organizações"}
        self.stdout.write(
            "\n".join(
                [
                    f"Landing page: {landing.id} {landing.version}",
                    f"Nome: {landing.name}",
                    f"Para: {', '.join(names[scope] for scope in landing.scopes)}",
                    f"Campos: {', '.join(spec.name for spec in landing.fields) or 'nenhum'}",
                    f"Arquivos: {len(landing.files)} ({size // 1024} KiB) · HTML: {len(landing.html.encode())} bytes",
                    f"Digest: {landing.digest}",
                ]
            )
        )
        self.stdout.write(self.style.SUCCESS("Landing page válida."))

    def _build_landing(self, source, output, *, force):
        from skeleton.appearance.landing_format import MAX_MEMBERS, MAX_UNPACKED_BYTES, read_landing_archive
        from skeleton.appearance.package_build import build_theme_zip
        from skeleton.appearance.package_format import directory_files

        root, target = Path(source), Path(output)
        if not root.is_dir():
            raise CommandError("landing-build recebe um diretório.")
        if target.resolve().is_relative_to(root.resolve()):
            raise CommandError("O arquivo de saída não pode ficar dentro do diretório da landing page.")
        if target.exists() and not force:
            raise CommandError(f"{output} já existe; use --force para substituir.")
        landing = self._read_landing(root)
        data = build_theme_zip(directory_files(root, max_unpacked=MAX_UNPACKED_BYTES, max_members=MAX_MEMBERS))
        if read_landing_archive(data).digest != landing.digest:  # Defence against a build bug.
            raise CommandError("O zip montado não confere com o diretório.")
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomically(target, data)
        self.stdout.write(f"{target} · {len(data)} bytes · {landing.digest}")
        self.stdout.write(self.style.SUCCESS("Landing page montada."))

    def _install_landing(self, archive):
        from django.core.exceptions import ValidationError

        from skeleton.appearance.landing_format import MAX_ARCHIVE_BYTES
        from skeleton.appearance.landing_packages import install_landing
        from skeleton.tenancy.context import system_context

        path = Path(archive)
        if not path.is_file():
            raise CommandError(f"{archive} não existe.")
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise CommandError("O pacote pode ter até 12 MiB.")
        try:
            with system_context(reason=LANDING_REASON), transaction.atomic():
                result = install_landing(actor=None, data=path.read_bytes())
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        record = result.record
        texts = {
            "installed": f"Landing page {record.name} {record.package_version} instalada (não publicada).",
            "updated": f"Landing page {record.name} atualizada de {result.previous_version} para "
            f"{record.package_version}.",
            "unchanged": "Esta landing page já está instalada; nada mudou.",
        }
        self.stdout.write(self.style.SUCCESS(texts[result.outcome]))


def _write_atomically(target, data):
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".theme-", suffix=".zip")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
