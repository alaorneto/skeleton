"""Tables of printable documents (#1185, #1186).

``DocumentTemplate`` is the letterhead and the page of the organization's documents. It is an
``OrganizationRecord`` (audited, revisioned, soft deleted), outside the generic gateway: only
``skeleton.documents.templates`` writes it, with ``documents.manage`` and CAS. The images of the
letterhead live in the private storage under ``org/<organization>/documents/``; their keys are
sensitive and never leave the core.

``DocumentTemplateImage`` (#1392) is an image cited by the texts of a template (the body, the
header or the footer), stored like the logo under ``org/<organization>/documents/`` and read at
``/o/<organization>/documents/images/<image>/`` by the members, who issue with the template.

``DocumentPreview`` is pipeline state (``OperationalRecord``): a sample PDF of a template the
administrator asked to see, deleted with its bytes by ``documents.preview_retention``.

``Document`` is a PDF issued from a record (#1186): an ``OrganizationRecord`` whose authorization
always derives from its target, rendered by the job ``documents.render`` and sealed when its bytes
are stored. After the seal nothing of it changes and it is never deleted: a wrong document is
corrected by issuing another one.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OperationalRecord, OrganizationRecord, SealableMixin

from .rendering import DEFAULT_PAGE_NUMBER_FORMAT, PageSpec

PAGE_FIELDS = tuple(PageSpec.__dataclass_fields__)


class DocumentTemplate(OrganizationRecord):
    class State(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Ativo")
        INACTIVE = "inactive", gettext_lazy("Inativo")

    class PageSize(models.TextChoices):
        A4 = "A4", "A4"
        A5 = "A5", "A5"
        LETTER = "letter", gettext_lazy("Carta")
        LEGAL = "legal", gettext_lazy("Ofício")

    class Orientation(models.TextChoices):
        PORTRAIT = "portrait", gettext_lazy("Retrato")
        LANDSCAPE = "landscape", gettext_lazy("Paisagem")

    class FontFamily(models.TextChoices):
        SERIF = "serif", gettext_lazy("Serifada")
        SANS = "sans", gettext_lazy("Sem serifa")
        MONO = "mono", gettext_lazy("Monoespaçada")

    class PageNumbers(models.TextChoices):
        NONE = "none", gettext_lazy("Sem numeração")
        BOTTOM_CENTER = "bottom_center", gettext_lazy("No rodapé, ao centro")
        BOTTOM_RIGHT = "bottom_right", gettext_lazy("No rodapé, à direita")

    class LogoPosition(models.TextChoices):
        LEFT = "left", gettext_lazy("À esquerda")
        CENTER = "center", gettext_lazy("Ao centro")
        RIGHT = "right", gettext_lazy("À direita")

    class LetterheadPages(models.TextChoices):
        ALL = "all", gettext_lazy("Em todas as páginas")
        FIRST = "first", gettext_lazy("Só na primeira página")

    code = models.SlugField(max_length=60)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=500, blank=True, default="")
    state = models.CharField(max_length=16, choices=State.choices, default=State.ACTIVE)
    is_default = models.BooleanField(default=False)
    # The model of an app this template was copied from (``<app_id>.<slug>``, #1189); empty otherwise.
    based_on = models.CharField(max_length=120, blank=True, default="")
    page_size = models.CharField(max_length=8, choices=PageSize.choices, default=PageSize.A4)
    orientation = models.CharField(max_length=10, choices=Orientation.choices, default=Orientation.PORTRAIT)
    margin_top_mm = models.PositiveSmallIntegerField(default=25)
    margin_right_mm = models.PositiveSmallIntegerField(default=20)
    margin_bottom_mm = models.PositiveSmallIntegerField(default=25)
    margin_left_mm = models.PositiveSmallIntegerField(default=20)
    font_family = models.CharField(max_length=8, choices=FontFamily.choices, default=FontFamily.SERIF)
    font_size_pt = models.PositiveSmallIntegerField(default=11)
    line_height = models.PositiveSmallIntegerField(default=14)
    page_numbers = models.CharField(max_length=16, choices=PageNumbers.choices, default=PageNumbers.BOTTOM_RIGHT)
    page_number_format = models.CharField(max_length=60, default=DEFAULT_PAGE_NUMBER_FORMAT)
    logo_position = models.CharField(max_length=8, choices=LogoPosition.choices, default=LogoPosition.LEFT)
    logo_height_mm = models.PositiveSmallIntegerField(default=15)
    letterhead_pages = models.CharField(max_length=8, choices=LetterheadPages.choices, default=LetterheadPages.ALL)
    logo_key = models.CharField(max_length=300, blank=True, default="")
    logo_type = models.CharField(max_length=32, blank=True, default="")
    letterhead_key = models.CharField(max_length=300, blank=True, default="")
    letterhead_type = models.CharField(max_length=32, blank=True, default="")
    header_markdown = models.TextField(blank=True, default="")
    footer_markdown = models.TextField(blank=True, default="")
    body_markdown = models.TextField(blank=True, default="")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "code"),
                condition=Q(deleted_at__isnull=True),
                name="sk_documents_template_code",
                violation_error_code="unique",
            ),
            models.UniqueConstraint(
                fields=("organization",),
                condition=Q(deleted_at__isnull=True, is_default=True),
                name="sk_documents_template_default",
                violation_error_code="unique",
            ),
            models.CheckConstraint(condition=Q(state__in=("active", "inactive")), name="sk_documents_template_state"),
        ]
        indexes = [models.Index(fields=("organization", "state", "name"), name="sk_documents_template_list")]

    def __str__(self) -> str:
        return self.name

    def page_spec(self) -> PageSpec:
        return PageSpec(**{name: getattr(self, name) for name in PAGE_FIELDS})

    def snapshot(self) -> dict[str, Any]:
        """The page, the letterhead and the texts as they are now, for an issued document (#1186).

        ``images`` lists the live images of its texts (#1392) with the SHA-256 of each: the job
        prints them from here, so a later change of the template never changes an issued document.
        """
        images = [
            {
                "id": str(row.pk),
                "key": row.storage_key,
                "type": row.content_type,
                "size": row.size,
                "sha256": row.sha256,
            }
            for row in self.text_images.order_by("created_at", "sysid")
        ]
        return {
            **self.page_spec().as_dict(),
            "template_code": self.code,
            "template_name": self.name,
            "logo_key": self.logo_key,
            "logo_type": self.logo_type,
            "letterhead_key": self.letterhead_key,
            "letterhead_type": self.letterhead_type,
            "header_markdown": self.header_markdown,
            "footer_markdown": self.footer_markdown,
            "images": images,
        }


class DocumentTemplateImage(OrganizationRecord):
    """An image of the texts of a template (#1392): written only by ``skeleton.documents.templates``."""

    template = models.ForeignKey(DocumentTemplate, on_delete=models.PROTECT, related_name="text_images")
    storage_key = models.CharField(max_length=300)
    content_type = models.CharField(max_length=32)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    immutable_fields = ("template_id", "storage_key", "content_type", "size", "sha256", "width", "height")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(content_type__in=("image/png", "image/jpeg", "image/webp")),
                name="sk_documents_template_image_type",
            ),
        ]
        indexes = [models.Index(fields=("organization", "template", "sha256"), name="sk_documents_template_image")]

    def __str__(self) -> str:
        return f"Template image {self.pk}"


class DocumentPreview(OperationalRecord):
    """A sample PDF of a template, asked by its administrator (#1185); gone after a day."""

    class State(models.TextChoices):
        PENDING = "pending", gettext_lazy("Na fila")
        AVAILABLE = "available", gettext_lazy("Pronta")
        FAILED = "failed", gettext_lazy("Falhou")

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_document_previews"
    )
    template = models.ForeignKey(DocumentTemplate, on_delete=models.PROTECT, related_name="previews")
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    error_code = models.CharField(max_length=64, blank=True, default="")
    file_key = models.CharField(max_length=300, blank=True, default="")
    page_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()
    immutable_fields = ("template_id", "requester_id")

    class Meta(OperationalRecord.Meta):
        indexes = [models.Index(fields=("organization", "expires_at"), name="sk_documents_preview_expiry")]

    def __str__(self) -> str:
        return f"Preview {self.pk} {self.state}"


class Document(SealableMixin, OrganizationRecord):
    class State(models.TextChoices):
        PENDING = "pending", gettext_lazy("Na fila")
        RENDERING = "rendering", gettext_lazy("Gerando")
        AVAILABLE = "available", gettext_lazy("Pronto")
        FAILED = "failed", gettext_lazy("Falhou")

    target_table = models.ForeignKey("sk_system.TableDefinition", on_delete=models.PROTECT, related_name="sk_documents")
    target_sysid = models.UUIDField()
    template = models.ForeignKey(
        DocumentTemplate, on_delete=models.PROTECT, related_name="documents", null=True, blank=True
    )
    # The code chosen: a template of the organization or the model of an app (``<app_id>.<slug>``).
    template_code = models.CharField(max_length=120)
    # The page, the letterhead and the margins as they were at the issue (``DocumentTemplate.snapshot``).
    template_snapshot = models.JSONField(default=dict)
    title = models.CharField(max_length=200)
    number = models.CharField(max_length=60, blank=True, default="")
    body_markdown = models.TextField()
    # The text of every placeholder, already formatted, fixed ones included.
    values = models.JSONField(default=dict)
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    error_code = models.CharField(max_length=64, blank=True, default="")
    storage_key = models.CharField(max_length=300, blank=True, default="")
    size = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    page_count = models.PositiveIntegerField(default=0)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    rendered_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100, blank=True, default="")
    # A PDF an app derived from another one, such as the signed one (#1394): the same target, read
    # like it, and starting with the sealed bytes of ``derived_from``. Empty for a rendered PDF.
    derived_from = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="derivations"
    )
    derivation_label = models.CharField(max_length=80, blank=True, default="")
    # The images printed in the body (#1391): ``{"sysid", "sha256"}`` of each, in order, sealed with it.
    images = models.JSONField(default=list, blank=True)

    immutable_fields = (
        "target_table_id",
        "target_sysid",
        "template_id",
        "template_code",
        "requested_by_id",
        "idempotency_key",
        "derived_from_id",
        "derivation_label",
    )
    seal_fields = (
        "target_table",
        "target_sysid",
        "template_code",
        "template_snapshot",
        "title",
        "number",
        "body_markdown",
        "values",
        "state",
        "storage_key",
        "size",
        "sha256",
        "page_count",
        "rendered_at",
        "images",
    )
    seal_allows_delete = False
    # Only a stored PDF is sealed.
    seal_condition_sql = "NEW.state = 'available' AND NEW.storage_key <> '' AND NEW.sha256 <> ''"

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "requested_by", "idempotency_key"),
                condition=~Q(idempotency_key=""),
                name="sk_documents_document_idempotency",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=Q(state__in=("pending", "rendering", "available", "failed")),
                name="sk_documents_document_state",
            ),
        ]
        indexes = [
            models.Index(
                fields=("organization", "target_table", "target_sysid", "created_at"), name="sk_documents_target"
            ),
        ]

    def __str__(self) -> str:
        return f"Document {self.pk} {self.state}"
