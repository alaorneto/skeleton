"""Check E076 (#1372): a field with images needs its table's AttachmentPolicy.image_fields."""

from types import SimpleNamespace

from skeleton.system.checks import inline_images as check
from skeleton.system.presentation import FieldUISpec, FormLayoutSpec, FormSectionSpec, ModelUISpec
from skeleton.system.registry import AttachmentPolicy


def _spec(policy, write_fields=("filename",)):
    from skeleton.files.models import Attachment

    return SimpleNamespace(model=Attachment, attachments=policy, write_fields=write_fields)


def _ui(*features):
    field = FieldUISpec(name="filename", widget="markdown", markdown_features=features or None)
    return ModelUISpec("sk_files.attachment", form=FormLayoutSpec(sections=(FormSectionSpec("a", "A", (field,)),)))


def _problems(monkeypatch, spec, ui):
    monkeypatch.setattr("skeleton.system.registry.all_specs", lambda: [spec])
    monkeypatch.setattr("skeleton.system.presentation.get_model_ui", lambda key: ui)
    return [reason for _, reason in check.inline_image_problems()]


def test_field_with_images_needs_the_policy(monkeypatch):
    assert _problems(monkeypatch, _spec(None), _ui("paragraph", "image"))
    without = AttachmentPolicy(max_bytes=10, types=("image/png",))
    assert _problems(monkeypatch, _spec(without), _ui("paragraph", "image"))
    declared = AttachmentPolicy(max_bytes=10, types=("image/png",), image_fields=("filename",))
    assert _problems(monkeypatch, _spec(declared), _ui("paragraph", "image")) == []
    assert _problems(monkeypatch, _spec(None), _ui("paragraph")) == []


def test_policy_fields_must_be_writable_text(monkeypatch):
    for name in ("missing", "size", "content_type"):
        policy = AttachmentPolicy(max_bytes=10, types=("image/png",), image_fields=(name,))
        assert _problems(monkeypatch, _spec(policy), _ui()), name
    policy = AttachmentPolicy(max_bytes=10, types=("image/png",), image_fields=("filename",))
    assert _problems(monkeypatch, _spec(policy, write_fields=()), _ui())


def test_check_reports_e076(monkeypatch):
    monkeypatch.setattr(check, "inline_image_problems", lambda: [("x.y", "reason")])
    assert [error.id for error in check.inline_image_checks()] == ["skeleton.E076"]
