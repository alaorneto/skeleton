from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from django_stubs_ext import StrOrPromise


@dataclass(frozen=True)
class AttachmentPolicy:
    """Opt-in to attachments on a table: size limit and allowed MIME types (checked by content).

    ``external_reader(record, user) -> bool`` (#534), declared in code, lets an external person
    download the attachments of a record from the portal when it answers true; without it, no
    attachment of the table ever leaves through the portal.

    ``image_fields`` (#1372) are the formatted text fields whose Markdown may cite images of the
    record (the ``image`` feature); ``image_types`` the raster types they accept, proven by the
    content (PNG, JPEG and WebP by default; GIF only when listed; SVG never). The images share
    ``max_bytes``, the quota and the antivirus of the attachments, but never ``types``.
    """

    max_bytes: int
    types: tuple[str, ...]
    external_reader: Callable[[Any, Any], bool] | None = None
    image_fields: tuple[str, ...] = ()
    image_types: tuple[str, ...] = ("image/png", "image/jpeg", "image/webp")

    def __post_init__(self):
        from skeleton.files.image_metadata import IMAGE_TYPES

        if isinstance(self.image_fields, str) or isinstance(self.image_types, str):
            raise ValueError("AttachmentPolicy image_fields and image_types are sequences of names.")
        object.__setattr__(self, "image_fields", tuple(self.image_fields))
        object.__setattr__(self, "image_types", tuple(self.image_types))
        if len(set(self.image_fields)) != len(self.image_fields):
            raise ValueError("AttachmentPolicy image_fields repeat a field.")
        unknown = set(self.image_types) - set(IMAGE_TYPES)
        if unknown or (self.image_fields and not self.image_types):
            raise ValueError("AttachmentPolicy image_types accept only PNG, JPEG, WebP and GIF.")


@dataclass(frozen=True)
class CommentPolicy:
    """Opt-in to comments on a table (#187): whoever reads a record reads and writes its comments."""

    enabled: bool = True


@dataclass(frozen=True)
class DocumentPolicy:
    """Opt-in to printable documents on a table (#1186): issue a PDF from a record of it.

    ``fields`` are the placeholders of the body this table offers (``{campo}``), besides the fixed
    ones of every document; ``values(record) -> {field: value}``, declared in code, fills them from
    the record when a person issues on its page (an app may also pass them through the service
    API). ``templates`` limits the template codes offered (``None``: every active template, plus
    the models of the table's app). Issuing needs ``read`` and ``issue_action`` on the record
    (``update`` by default); reading and downloading need ``read``.

    ``markdown_fields`` (#1391) are the names of ``fields`` whose value is Markdown of the dialect,
    such as a formatted text field of the record with its images. Alone on a line of the body
    (``{descricao}``) such a placeholder prints the formatted text, images included; anywhere else
    it is escaped text like the others. The images must be of the record the document is issued from.

    ``external_reader(record, user) -> bool`` (#1445), declared in code, lets an external person
    download in the portal the available documents of a record when it answers true, decided from
    the live target on every request, like ``AttachmentPolicy.external_reader``; without it, no
    document of the table ever leaves through the portal.
    """

    fields: tuple[str, ...] = ()
    values: Callable[[Any], Any] | None = None
    templates: tuple[str, ...] | None = None
    issue_action: str = "update"
    markdown_fields: tuple[str, ...] = ()
    external_reader: Callable[[Any, Any], bool] | None = None

    def __post_init__(self):
        import re

        from skeleton.documents.fields import BODY_FIXED, PAGE

        if isinstance(self.fields, str) or not all(isinstance(name, str) for name in self.fields):
            raise TypeError("DocumentPolicy.fields must be a tuple of placeholder names.")
        object.__setattr__(self, "fields", tuple(self.fields))
        for name in self.fields:
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name) or name in BODY_FIXED or name in PAGE:
                raise ValueError(f"DocumentPolicy field {name!r} is not a free placeholder name.")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("DocumentPolicy.fields has a repeated name.")
        if self.templates is not None:
            if isinstance(self.templates, str):
                raise TypeError("DocumentPolicy.templates must be a tuple of template codes.")
            object.__setattr__(self, "templates", tuple(self.templates))
        if self.issue_action not in ("read", "create", "update"):
            raise ValueError("DocumentPolicy.issue_action is read, create or update.")
        if self.values is not None and not callable(self.values):
            raise TypeError("DocumentPolicy.values must be callable.")
        if self.external_reader is not None and not callable(self.external_reader):
            raise TypeError("DocumentPolicy.external_reader must be callable.")
        if isinstance(self.markdown_fields, str) or not all(isinstance(name, str) for name in self.markdown_fields):
            raise TypeError("DocumentPolicy.markdown_fields must be a tuple of placeholder names.")
        object.__setattr__(self, "markdown_fields", tuple(self.markdown_fields))
        unknown = sorted(set(self.markdown_fields) - set(self.fields))
        if unknown:
            raise ValueError(f"DocumentPolicy.markdown_fields names fields it does not offer: {unknown}.")


@dataclass(frozen=True)
class GlobalSearchPolicy:
    """Opt-in to the global search (#581): the table's search_fields are searched by every surface.

    ``order`` sorts the groups of results (lower first; ties by table label). Whoever reads a
    record finds it; the policy never widens what ``authorized_queryset`` returns.
    """

    order: int = 100


@dataclass(frozen=True)
class SealPolicy:
    """What the seal of a SealableMixin table also freezes (#527, #529).

    ``attachments="frozen"`` (default): no upload, removal or restoration of an attachment after the
    seal, and the live attachments enter the seal digest; ``"open"`` leaves them free and outside it.
    ``comments="open"`` (default) keeps commenting; ``"frozen"``: no new comment, edit or deletion.
    """

    attachments: str = "frozen"
    comments: str = "open"

    def __post_init__(self):
        if self.attachments not in ("frozen", "open") or self.comments not in ("frozen", "open"):
            raise ValueError("SealPolicy values are 'frozen' or 'open'.")


@dataclass(frozen=True)
class TableSpec:
    model: type
    description: "StrOrPromise"  # Translated lazily.
    label: "StrOrPromise | None" = None
    scope: str = "organization"
    read_fields: tuple = ()
    write_fields: tuple = ()
    sensitive_fields: tuple = ()
    expose_api: bool = False
    attachments: AttachmentPolicy | None = None
    comments: CommentPolicy | None = None
    # Printable documents issued from records of the table (#1186).
    documents: DocumentPolicy | None = None
    # Sealable tables (#527): required for a SealableMixin model, refused for any other (E040).
    seal: SealPolicy | None = None
    # Derived table (#561): the foreign key to the record that decides access to this one. Only an
    # unexposed OrganizationRecord declares it; the chain ends at an exposed SecuredRecord (E042).
    access_parent: str | None = None
    # ((field, sequence key), ...): filled by the generic creation, never written by clients (#156).
    sequence_fields: tuple = ()
    # Text columns of the full-text search (#180): read_fields, text, never sensitive; the table's
    # migration installs the index with InstallSearchIndex.
    search_fields: tuple = ()
    # Personal data (#189): still readable through read_fields, but redacted by the audit
    # triggers, so the audit names the person only by sysid. Frozen with the infrastructure.
    personal_fields: tuple = ()
    # Opt-in to the global search (#581): needs expose_api, search_fields and a title field (E044).
    global_search: GlobalSearchPolicy | None = None
    # Container without administrative read shortcut (#1083): when False, ``organization_admin``
    # does not bypass visibility/grants to read rows of this table or of tables derived from it.
    # Access management (``manage_access`` / ``access.manage``) remains with the administrator.
    admin_reads: bool = True

    def __post_init__(self):
        """Field lists are tuples of names: a bare string or a non-string item is refused at once (#310)."""
        for name in ("read_fields", "write_fields", "sensitive_fields"):
            value = getattr(self, name)
            if isinstance(value, str) or not all(isinstance(item, str) for item in value):
                raise TypeError(f"TableSpec.{name} must be a tuple of field names (got {value!r}).")
            object.__setattr__(self, name, tuple(value))
        if isinstance(self.sequence_fields, str):
            raise TypeError("TableSpec.sequence_fields must be a tuple of (field, sequence key) pairs.")
        # Items are validated by the sequence check, which reports them with the model's label.
        object.__setattr__(self, "sequence_fields", tuple(self.sequence_fields))
        if type(self.admin_reads) is not bool:
            raise TypeError(f"TableSpec.admin_reads must be a bool (got {self.admin_reads!r}).")


_registry = {}


def register(spec):
    key = spec.model._meta.label_lower
    if key in _registry and _registry[key] != spec:
        raise ValueError(f"Duplicate table specification: {key}")
    _registry[key] = spec
    return spec


def get_spec(key):
    return _registry[key]


def all_specs():
    return tuple(_registry[key] for key in sorted(_registry))


def register_core_specs():
    """Explicit core inventory; an undeclared new model fails system checks."""
    from django.apps import apps

    from .core_specs import declarations

    seen = set()
    for table in declarations():
        if table.key in seen:
            raise ValueError(f"Duplicate table specification: {table.key}")
        seen.add(table.key)
        register(table.resolve(apps))
