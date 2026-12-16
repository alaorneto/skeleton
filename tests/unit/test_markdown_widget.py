"""The widget of formatted text (#825) and the markdown widget of the declarative UI (#826)."""

import copy
import re
import uuid
from pathlib import Path

import pytest
from django import forms

from skeleton.common.markdown import ALL_FEATURES, FEATURES, MarkdownError
from skeleton.files.inline_images import UploadContext
from skeleton.system.packages import PackageError, validate_manifest
from skeleton.system.presentation import (
    MARKDOWN_IMAGES_CORE_MINIMUM,
    MARKDOWN_WIDGET_CORE_MINIMUM,
    WIDGETS,
    FieldUISpec,
    presentation_from_runtime,
    required_presentation_core,
    validate_runtime_presentation,
)
from skeleton.web.markdown_widget import TOOL_GROUPS, MarkdownTextarea
from tests.unit.test_presentation import manifest_v2

ROOT = Path(__file__).resolve().parents[2]
COMMANDS_JS = ROOT / "frontend" / "src" / "markdown-editor" / "commands.js"


class NoteForm(forms.Form):
    body = forms.CharField(required=True, widget=MarkdownTextarea(attrs={"rows": 6}))
    summary = forms.CharField(required=False, widget=MarkdownTextarea(features=["emphasis", "lists"]))


def _commands_in_js():
    """``id: { feature: "..." }`` of the COMMANDS registry of the browser editor."""
    source = COMMANDS_JS.read_text(encoding="utf-8")
    registry = source[source.index("export const COMMANDS = {") :]
    return dict(re.findall(r"^  (\w+): \{\s*feature: \"(\w+)\"", registry, flags=re.MULTILINE))


def test_toolbar_matches_the_editor_commands():
    tools = {tool.command: tool.feature for group in TOOL_GROUPS for tool in group}
    assert tools == _commands_in_js()
    assert set(tools.values()) == set(ALL_FEATURES)
    icons = [tool.icon for group in TOOL_GROUPS for tool in group]
    assert len(icons) == len(set(icons))


def test_widget_renders_textarea_chrome_and_module_script():
    html = str(NoteForm(initial={"body": "**a** <b>"})["body"])
    assert re.search(r"<textarea [^>]*data-markdown-editor[^>]*>", html)
    assert f'data-markdown-features="{" ".join(FEATURES)}"' in html
    assert "**a** &lt;b&gt;</textarea>" in html  # The value is escaped like any textarea.
    assert '<template data-markdown-chrome="id_body">' in html
    tools = [tool.command for group in TOOL_GROUPS for tool in group if tool.feature in FEATURES]
    assert re.findall(r'data-command="(\w+)"', html) == tools
    assert "data-markdown-link-dialog" in html
    assert re.search(r'<script type="module" src="[^"]*skeleton/web/markdown_editor\.[^"]*js"></script>', html)
    assert "required" in html and 'rows="6"' in html
    assert "<script>" not in html and " style=" not in html


ORG = uuid.UUID("aaaaaaaa-1111-4111-8111-bbbbbbbbbbbb")


def _image_widget(**fields):
    context = UploadContext(
        url=f"/o/{ORG}/images/",
        organization_id=ORG,
        table_key="example_notes.note",
        field="body",
        draft="rascunho-assinado",
        types=("image/png", "image/jpeg"),
        **fields,
    )
    return MarkdownTextarea(features=["emphasis", "link", "image"], images=context)


def test_widget_with_an_upload_context_shows_the_image_button_and_its_dialog():
    html = _image_widget().render("body", "", attrs={"id": "id_body"})
    assert re.findall(r'data-command="(\w+)"', html) == ["bold", "italic", "link", "image"]
    assert 'aria-label="Imagem"' in html and "Ctrl+Alt+I" in html
    assert f'data-markdown-image-upload="/o/{ORG}/images/"' in html
    assert 'data-markdown-image-draft="rascunho-assinado"' in html
    assert 'data-markdown-image-types="image/png image/jpeg"' in html
    # The file choice only offers the types of the policy, and the dialog edits the alternative text.
    assert re.search(r'<input type="file"[^>]*accept="image/png,image/jpeg"[^>]*multiple', html)
    assert "data-markdown-image-dialog" in html and "data-image-alt" in html
    assert re.search(r'role="status" aria-live="polite" data-markdown-status', html)
    assert 'data-text-wait="Aguarde o envio das imagens."' in html
    assert 'data-text-uploading="Enviando imagem…"' in html
    assert "<script>" not in html and " style=" not in html


def test_widget_carries_the_reduction_limits_from_the_settings(settings):
    settings.SKELETON_MARKDOWN_IMAGE_MAX_SIDE = 1600
    settings.SKELETON_MARKDOWN_IMAGE_TARGET_BYTES = 900_000
    html = _image_widget().render("body", "", attrs={"id": "id_body"})
    assert 'data-markdown-image-max-side="1600"' in html
    assert 'data-markdown-image-target-bytes="900000"' in html
    assert 'data-text-reducing="Reduzindo imagem…"' in html
    settings.SKELETON_MARKDOWN_IMAGE_MAX_SIDE = -5  # Never negative: 0 turns the reduction off.
    assert 'data-markdown-image-max-side="0"' in _image_widget().render("body", "", attrs={"id": "id_body"})


def test_widget_for_a_record_sends_for_the_record_not_a_draft():
    record = uuid.UUID("cccccccc-2222-4222-8222-dddddddddddd")
    html = _image_widget(record_id=record).render("body", "", attrs={"id": "id_body"})
    assert f'data-markdown-image-record="{record}"' in html
    assert "data-markdown-image-draft" not in html


def test_image_feature_without_an_upload_context_shows_images_but_no_button():
    widget = MarkdownTextarea(features=["emphasis", "image"])
    html = widget.render("body", "", attrs={"id": "id_body"})
    assert re.findall(r'data-command="(\w+)"', html) == ["bold", "italic"]
    assert "data-markdown-image-upload" not in html
    assert "data-markdown-image-input" not in html and "data-markdown-image-dialog" not in html


def test_field_without_the_image_feature_never_shows_the_button():
    html = str(NoteForm()["body"])
    assert 'data-command="image"' not in html
    assert "data-markdown-image" not in html
    with pytest.raises(ValueError):
        MarkdownTextarea(features=["emphasis"], images=_image_widget().images)


def test_widget_renders_only_the_buttons_of_its_features():
    html = str(NoteForm()["summary"])
    assert re.findall(r'data-command="(\w+)"', html) == ["bold", "italic", "bullet_list", "ordered_list"]
    assert 'data-markdown-features="emphasis lists"' in html
    assert "data-markdown-link-dialog" not in html


def test_widget_posts_the_markdown_and_survives_form_copies():
    form = NoteForm(data={"body": "- **a**\n- b", "summary": ""})
    assert form.is_valid()
    assert form.cleaned_data["body"] == "- **a**\n- b"
    assert copy.deepcopy(NoteForm.base_fields["summary"].widget).features == ("emphasis", "lists")
    assert not NoteForm(data={"body": "", "summary": ""}).is_valid()


def test_widget_refuses_unknown_features():
    with pytest.raises(MarkdownError):
        MarkdownTextarea(features=["tables"])


# ------------------------------------------------------------- declarative UI (#826)


def _runtime(**field):
    runtime = manifest_v2()["runtime"]
    runtime["model_ui"][0]["form"]["sections"][0]["fields"][0].update(field)
    return runtime


def test_markdown_widget_and_features_round_trip():
    assert "markdown" in WIDGETS
    runtime = _runtime(widget="markdown", rows=8, markdown_features=["lists", "emphasis"])
    validate_runtime_presentation(runtime, "contract_ui")
    _, model_ui = presentation_from_runtime(runtime)
    assert model_ui[0].form.sections[0].fields == (
        FieldUISpec("title", widget="markdown", rows=8, markdown_features=("lists", "emphasis")),
    )
    assert required_presentation_core(runtime) == MARKDOWN_WIDGET_CORE_MINIMUM
    runtime = _runtime(widget="markdown", markdown_features=None)
    validate_runtime_presentation(runtime, "contract_ui")


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ({"widget": "textarea", "markdown_features": ["lists"]}, "requires the markdown widget"),
        ({"widget": "markdown", "markdown_features": []}, "non-empty list"),
        ({"widget": "markdown", "markdown_features": ["tables"]}, "non-empty list"),
        ({"widget": "markdown", "markdown_features": "lists"}, "non-empty list"),
        ({"widget": "markdown", "markdown_features": ["lists", "lists"]}, "Duplicate Markdown feature"),
    ],
)
def test_markdown_features_are_closed(field, message):
    with pytest.raises(ValueError, match=message):
        validate_runtime_presentation(_runtime(**field), "contract_ui")


def test_manifest_with_the_markdown_widget_needs_the_core_floor():
    manifest = manifest_v2()
    manifest["runtime"]["model_ui"][0]["form"]["sections"][0]["fields"][0]["widget"] = "markdown"
    manifest["compatibility"]["skeleton"] = ">=0.8.0,<1.0.0"
    with pytest.raises(
        PackageError, match="markdown widget requires a core minimum of " + MARKDOWN_WIDGET_CORE_MINIMUM
    ):
        validate_manifest(manifest)
    manifest["compatibility"]["skeleton"] = f">={MARKDOWN_WIDGET_CORE_MINIMUM},<1.0.0"
    validate_manifest(manifest)


def test_markdown_images_need_their_own_core_floor():
    manifest = manifest_v2()
    field = manifest["runtime"]["model_ui"][0]["form"]["sections"][0]["fields"][0]
    field.update(widget="markdown", markdown_features=["emphasis", "image"])
    assert required_presentation_core(manifest["runtime"]) == MARKDOWN_IMAGES_CORE_MINIMUM
    manifest["compatibility"]["skeleton"] = f">={MARKDOWN_WIDGET_CORE_MINIMUM},<1.0.0"
    with pytest.raises(PackageError, match="Images in formatted text require a core minimum of"):
        validate_manifest(manifest)
    manifest["compatibility"]["skeleton"] = f">={MARKDOWN_IMAGES_CORE_MINIMUM},<1.0.0"
    validate_manifest(manifest)


def test_markdown_widget_fits_only_text_fields():
    from django.db import models

    from skeleton.system.presentation import _widget_allowed

    assert _widget_allowed(models.TextField(), "markdown")
    assert _widget_allowed(models.CharField(max_length=10), "markdown")
    assert not _widget_allowed(models.IntegerField(), "markdown")
    assert not _widget_allowed(models.JSONField(), "markdown")
