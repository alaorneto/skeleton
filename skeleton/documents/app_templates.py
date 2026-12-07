"""Templates of printable documents that apps ship in their package (#1189).

An app declares template directories in ``runtime.document_templates`` of its manifest
(``skeleton.system.packaging.document_templates`` is the format). Each one is identified as
``<app_id>.<slug>`` and is read once per process: code never changes at runtime. A template whose
texts or page fail the core's own rules is left out and reported by the check E064; the app loads
normally.

A model is offered only where its app is effective in the organization of the context. By default a
table offers the models of its own app; ``DocumentPolicy.templates`` may name models of other apps
explicitly. The organization's active copy of a model (``based_on``, made by "Usar como base") wins
over the model itself. The images stay in the app's package: they are read from disk when a
document is rendered, never copied to the organization's storage unless the model is copied.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("skeleton.documents")
ID_MAX = 120


@dataclass(frozen=True)
class AppDocumentTemplate:
    """A valid model of an app: metadata and texts; the images are read from ``path`` when needed."""

    id: str
    app_label: str
    app_name: str
    slug: str
    name: str
    description: str
    page: dict[str, Any]
    header_markdown: str
    footer_markdown: str
    body_markdown: str
    path: str  # Absolute directory inside the app; never shown, logged or put in a URL.
    images: tuple[tuple[str, str, str], ...] = ()  # (name, file, content type)

    def snapshot(self) -> dict[str, Any]:
        """What an issued document freezes of the model (the images by the model's id, not by a key)."""
        return {
            **self.page,
            "template_code": self.id,
            "template_name": self.name,
            "app_template": self.id,
            "logo_key": "",
            "logo_type": "",
            "letterhead_key": "",
            "letterhead_type": "",
            "header_markdown": self.header_markdown,
            "footer_markdown": self.footer_markdown,
        }


_CACHE: dict[str, dict[str, AppDocumentTemplate] | None] = {"templates": None}


def template_id(manifest: Any, slug: str) -> str:
    return f"{manifest.app_id or manifest.app_label}.{slug}"


def check_declared_template(manifest: Any, declaration: Any) -> tuple[AppDocumentTemplate | None, str]:
    """The model of ``declaration`` when valid by the package format and the core's rules, else a reason."""
    from django.core.exceptions import ValidationError

    from skeleton.system.packaging.document_templates import DocumentTemplateError, read_template_directory

    from .fields import BODY_FIXED, PAGE, validate_text
    from .rendering import PageSpec

    identifier = template_id(manifest, declaration.slug)
    if len(identifier) > ID_MAX:
        return None, f"o identificador {identifier} passa de {ID_MAX} caracteres"
    try:
        package = read_template_directory(declaration.path)
    except DocumentTemplateError as error:
        return None, f"{error.code}: {error}"
    wrong = PageSpec.from_dict(package.page).problems()
    if wrong:
        return None, "campos de página inválidos: " + ", ".join(wrong)
    try:
        for text in (package.header_markdown, package.footer_markdown):
            validate_text(text, allowed=(*BODY_FIXED, *PAGE))
        validate_text(package.body_markdown, allowed=_body_fields())
    except ValidationError as error:
        return None, "; ".join(error.messages)
    return (
        AppDocumentTemplate(
            id=identifier,
            app_label=manifest.app_label,
            app_name=str(manifest.label),
            slug=declaration.slug,
            name=package.name,
            description=package.description,
            page=package.page,
            header_markdown=package.header_markdown,
            footer_markdown=package.footer_markdown,
            body_markdown=package.body_markdown,
            path=declaration.path,
            images=tuple((name, file, kind) for name, (file, kind) in sorted(package.images.items())),
        ),
        "",
    )


def _body_fields() -> tuple[str, ...]:
    from .templates import body_placeholders

    return tuple(body_placeholders())


def declared_template_problems(manifest: Any) -> list[tuple[str, str]]:
    """``[(slug, message)]`` of the invalid templates an app declares (check E064)."""
    problems = []
    for declaration in getattr(manifest, "document_templates", ()):
        template, message = check_declared_template(manifest, declaration)
        if template is None:
            problems.append((declaration.slug, message))
    return problems


def _build() -> dict[str, AppDocumentTemplate]:
    from skeleton.system.app_registry import all_apps

    templates: dict[str, AppDocumentTemplate] = {}
    for manifest in all_apps():
        for declaration in getattr(manifest, "document_templates", ()):
            template, _message = check_declared_template(manifest, declaration)
            if template is None:
                # E064 reports the problem; the log carries only the app label (no path, no value).
                logger.warning("documents.app_template_invalid", extra={"app_label": manifest.app_label})
                continue
            templates[template.id] = template
    return templates


def app_document_templates() -> dict[str, AppDocumentTemplate]:
    """Every valid model of the installed apps, built once per process."""
    templates = _CACHE["templates"]
    if templates is None:
        templates = _CACHE["templates"] = _build()
    return templates


def forget() -> None:
    """Drop the cache (tests and app reloads)."""
    _CACHE["templates"] = None


def _effective(app_label: str) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        return False
    return True


def available_app_templates() -> list[AppDocumentTemplate]:
    """The models of the apps effective in the organization of the context, by app and name."""
    effective: dict[str, bool] = {}
    result = []
    for template in app_document_templates().values():
        if template.app_label not in effective:
            effective[template.app_label] = _effective(template.app_label)
        if effective[template.app_label]:
            result.append(template)
    return sorted(result, key=lambda item: (item.app_name, item.name, item.id))


def available_app_template(identifier: str) -> AppDocumentTemplate | None:
    template = app_document_templates().get(identifier)
    if template is None or not _effective(template.app_label):
        return None
    return template


def _for_table(spec: Any) -> list[AppDocumentTemplate]:
    allowed = spec.documents.templates
    if allowed is None:
        label = spec.model._meta.app_label
        return [item for item in available_app_templates() if item.app_label == label]
    return [item for code in allowed if "." in code and (item := available_app_template(code)) is not None]


def resolved(template: AppDocumentTemplate) -> Any:
    from .services import Resolved

    return Resolved(template.id, template.name, None, template.snapshot(), template.body_markdown)


def offered_app_templates(spec: Any, *, exclude: set[str]) -> list[Any]:
    """The models the table offers that the organization has not copied (an active copy takes their place)."""
    return [resolved(item) for item in _for_table(spec) if item.id not in exclude]


def app_template_for(spec: Any, code: str) -> Any:
    """The model ``code`` for this table, or None (unknown, invalid, not allowed or app not effective)."""
    for item in _for_table(spec):
        if item.id == code:
            return resolved(item)
    return None


def image_bytes(template: AppDocumentTemplate, name: str) -> tuple[bytes, str] | None:
    """The bytes and type of an image of the model, read again and checked; None when gone or invalid."""
    from skeleton.system.packaging.document_templates import IMAGE_MAX_BYTES, JPEG, PNG

    for image, file, kind in template.images:
        if image != name:
            continue
        path = Path(template.path) / file
        try:
            content = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        except OSError:
            return None
        signature = PNG if kind == "image/png" else JPEG
        if not 0 < len(content) <= IMAGE_MAX_BYTES or not content.startswith(signature):
            return None
        return content, kind
    return None


def app_assets(identifier: str) -> dict[str, Any]:
    """The images of a model for the renderer; empty when the app or the image is gone."""
    from .rendering import Asset

    template = app_document_templates().get(identifier)
    if template is None:
        return {}
    assets = {}
    for name, _file, _kind in template.images:
        found = image_bytes(template, name)
        if found is not None:
            assets[name] = Asset(*found)
    return assets
