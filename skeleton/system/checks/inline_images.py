"""Check E076 (#1372): formatted text with images and the attachment policy of its table agree."""

from django.core.checks import Error, register
from django.core.exceptions import FieldDoesNotExist


def inline_image_problems() -> list[tuple[str, str]]:
    """``(table, reason)`` for each field that cites images without the policy, or a policy field that is no text."""
    from django.db import models

    from skeleton.system.presentation import get_model_ui
    from skeleton.system.registry import all_specs

    problems = []
    for spec in all_specs():
        key = spec.model._meta.label_lower
        policy = getattr(spec, "attachments", None)
        image_fields = tuple(getattr(policy, "image_fields", ()) or ())
        for name in image_fields:
            try:
                field = spec.model._meta.get_field(name)
            except FieldDoesNotExist:
                field = None
            if (
                field is None
                or not isinstance(field, models.TextField | models.CharField)
                or field.choices
                or name not in spec.write_fields
            ):
                problems.append(
                    (key, f"AttachmentPolicy.image_fields cita {name!r}, que não é campo de texto gravável.")
                )
        for section in get_model_ui(key).form.sections:
            for item in section.fields:
                if item.widget == "markdown" and "image" in (item.markdown_features or ()):
                    if item.name not in image_fields:
                        problems.append(
                            (
                                key,
                                f"O campo {item.name!r} aceita imagens, mas não está em AttachmentPolicy.image_fields.",
                            )
                        )
    return problems


@register()
def inline_image_checks(app_configs=None, **kwargs):
    return [
        Error(
            f"A tabela {table}: {reason}",
            hint="Declare o campo em TableSpec.attachments (AttachmentPolicy.image_fields); veja docs/files.md.",
            obj=table,
            id="skeleton.E076",
        )
        for table, reason in inline_image_problems()
    ]
