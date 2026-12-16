"""The form widget of formatted text (#825): a textarea that the Markdown editor enhances.

``MarkdownTextarea(features=...)`` renders a plain ``<textarea>`` (the field without JavaScript)
plus, in a ``<template>``, the editor's toolbar, mode tabs and link dialog with the texts already
translated, and the module script ``skeleton/web/markdown_editor.js`` (built by ``frontend/``).
Only the buttons of the field's features are rendered; the server renders the stored value with
the same list (``skeleton.common.markdown.render_html``).

A field with the ``image`` feature (#1371) shows the images of its organization; with ``images``
(the upload context of ``FileService.inline_image_upload`` or of the record form, #1373) the
editor also sends new ones, to the route and for the record (or the draft) it names.
"""

from __future__ import annotations

from dataclasses import dataclass

from django import forms
from django.conf import settings
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from skeleton.common.markdown import validate_features

__all__ = ["TOOL_GROUPS", "MarkdownTextarea", "Tool"]


@dataclass(frozen=True)
class Tool:
    command: str
    feature: str
    label: str | Promise
    shortcut: str
    icon: str


# The groups of the toolbar. ``command`` is the key of COMMANDS in
# frontend/src/markdown-editor/commands.js (tests/unit/test_markdown_widget.py checks both).
TOOL_GROUPS: tuple[tuple[Tool, ...], ...] = (
    (
        Tool("bold", "emphasis", _("Negrito"), "Ctrl+B", "format-bold"),
        Tool("italic", "emphasis", _("Itálico"), "Ctrl+I", "format-italic"),
        Tool("underline", "underline", _("Sublinhado"), "Ctrl+U", "format-underline"),
        Tool("strike", "strike", _("Tachado"), "Ctrl+Shift+X", "format-strike"),
        Tool("code", "code", _("Código"), "Ctrl+E", "format-code"),
    ),
    (Tool("heading", "heading", _("Título"), "Ctrl+Alt+2", "format-heading"),),
    (
        Tool("bullet_list", "lists", _("Lista com marcadores"), "Ctrl+Shift+8", "format-list-bullet"),
        Tool("ordered_list", "lists", _("Lista numerada"), "Ctrl+Shift+7", "format-list-number"),
        Tool("quote", "quote", _("Citação"), "Ctrl+Shift+9", "format-quote"),
    ),
    (
        Tool("link", "link", _("Link"), "Ctrl+K", "format-link"),
        # Only with an upload context (#1374): without one the field shows images, never sends them.
        Tool("image", "image", _("Imagem"), "Ctrl+Alt+I", "format-image"),
    ),
)

DEFAULT_IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")


class MarkdownTextarea(forms.Textarea):
    """A textarea for Markdown of the closed dialect, with the editor of formatted text."""

    template_name = "skeleton/web/widgets/markdown_textarea.html"

    def __init__(self, attrs=None, *, features=None, images=None):
        self.features = validate_features(features)
        if images is not None and "image" not in self.features:
            raise ValueError("An image upload context needs the image feature.")
        self.images = images
        super().__init__(attrs)

    def __deepcopy__(self, memo):
        copy = super().__deepcopy__(memo)
        copy.features = self.features
        copy.images = self.images
        return copy

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["attrs"]["data-markdown-editor"] = ""
        context["widget"]["attrs"]["data-markdown-features"] = " ".join(self.features)
        if self.images is not None:
            attrs = context["widget"]["attrs"]
            attrs["data-markdown-image-organization"] = str(self.images.organization_id)
            attrs["data-markdown-image-upload"] = self.images.url
            attrs["data-markdown-image-table"] = self.images.table_key
            attrs["data-markdown-image-field"] = self.images.field
            if self.images.record_id is not None:
                attrs["data-markdown-image-record"] = str(self.images.record_id)
            elif self.images.draft:
                attrs["data-markdown-image-draft"] = self.images.draft
            attrs["data-markdown-image-types"] = " ".join(getattr(self.images, "types", ()) or DEFAULT_IMAGE_TYPES)
            # The reduction in the browser (#1375); 0 sends the images as they are.
            attrs["data-markdown-image-max-side"] = max(
                0, int(getattr(settings, "SKELETON_MARKDOWN_IMAGE_MAX_SIDE", 2048))
            )
            attrs["data-markdown-image-target-bytes"] = max(
                0, int(getattr(settings, "SKELETON_MARKDOWN_IMAGE_TARGET_BYTES", 1_500_000))
            )
        elif "image" in self.features:
            from skeleton.common.context import current_context

            # Without an upload context the editor still shows the images of the organization.
            organization_id = current_context().organization_id
            if organization_id is not None:
                context["widget"]["attrs"]["data-markdown-image-organization"] = str(organization_id)
        enabled = set(self.features)
        if self.images is None:
            enabled.discard("image")
        context["widget"]["markdown_tools"] = [
            group for group in ([tool for tool in tools if tool.feature in enabled] for tools in TOOL_GROUPS) if group
        ]
        context["widget"]["markdown_link"] = "link" in enabled
        context["widget"]["markdown_images"] = "image" in enabled
        if "image" in enabled:
            context["widget"]["markdown_image_accept"] = context["widget"]["attrs"][
                "data-markdown-image-types"
            ].replace(" ", ",")
        return context
