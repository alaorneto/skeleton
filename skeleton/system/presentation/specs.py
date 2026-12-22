"""Limits, widgets and the frozen specifications of presentation metadata. Free of Django."""

import re
from dataclasses import dataclass

from skeleton.common.field_names import SYSTEM_FIELD_NAMES

MAX_ADMIN_ENTRIES = 100
MAX_MODEL_UI = 200
MAX_LAYOUT_FIELDS = 200
MAX_LABEL_LENGTH = 200
MAX_HELP_TEXT_LENGTH = 2000
# Manifest v2 and field dimensions: understood by every published core (0.1.0 on, #569).
MANIFEST_V2_CORE_MINIMUM = "0.0.0"
FIELD_DIMENSIONS_CORE_MINIMUM = "0.0.0"
# Formatted text (#826): the release that publishes the markdown widget.
MARKDOWN_WIDGET_CORE_MINIMUM = "0.9.0"
# Images in formatted text (#1371): the release that publishes the ``image`` feature.
MARKDOWN_IMAGES_CORE_MINIMUM = "0.33.0"
# The name of a registered condition: the app label, a dot and a simple identifier.
_REQUIREMENT = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\Z")
# A section or an area of the settings rail, by the app that declares it: ``<app_label>.<id>`` (#1483).
_SETTINGS_NAME = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\Z")
_CAPABILITY = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\Z")
_PERMISSION_ACTIONS = ("read", "create", "update", "delete", "restore", "manage_access", "audit")
WIDGETS = frozenset(
    {
        "text",
        "textarea",
        "markdown",
        "number",
        "checkbox",
        "select",
        "date",
        "datetime",
        "time",
        "uuid",
        "json",
        "reference",
    }
)
SYSTEM_READ_FIELDS = frozenset(SYSTEM_FIELD_NAMES)  # Single source in skeleton.common.field_names (#310).
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*\Z")


@dataclass(frozen=True)
class AdminSectionSpec:
    id: str
    label: str
    order: int = 0


@dataclass(frozen=True)
class AdminScreenSpec:
    """A configuration/parameter screen, never a business-table viewer or form."""

    id: str
    section_id: str
    label: str
    scope: str
    kind: str
    order: int = 0
    url_name: str | None = None
    handler_id: str | None = None
    organization_admin_only: bool = False
    sensitive: bool = False
    # Only on organization ``custom`` screens (#1058): a condition the app registers with
    # ``register_admin_requirement``; with a reason, the screen opens read-only and refuses writes.
    require: str | None = None
    # Sub-routes owned by an organization ``custom`` screen (#1103): keep ``settings_area`` active.
    routes: tuple[str, ...] = ()
    # Optional visibility/access gates on organization ``custom`` screens (#1103): a core capability
    # (e.g. ``flows.manage``) or an owned table permission (``<app_label>.<model>:<action>``).
    capability: str | None = None
    permission: str | None = None
    # The area of the organization's settings rail (#1483) this screen is a tab of, by name only
    # (``<app_label>.<area id>``): the area may be another app's, which need not be installed.
    settings_area: str | None = None


@dataclass(frozen=True)
class SettingsSectionSpec:
    """A heading of its own in the organization's settings rail (#1483), above "Pessoas e acesso"."""

    id: str
    label: str
    order: int = 0


@dataclass(frozen=True)
class SettingsAreaSpec:
    """An area of the settings rail (#1483): the screens that name it, of any app, are its tabs.

    ``section`` names a section, of this app or of another one, as ``<app_label>.<section id>``.
    ``icon`` is a concept of ``CONCEPT_ICONS``; ``icon_svg`` a stroke icon inside the app, as in the menu.
    """

    id: str
    label: str
    section: str
    order: int = 0
    icon: str = ""
    icon_svg: str = ""
    description: str = ""


@dataclass(frozen=True)
class AdministrationSpec:
    configuration_sections: tuple[AdminSectionSpec, ...] = ()
    sections: tuple[AdminSectionSpec, ...] = ()
    screens: tuple[AdminScreenSpec, ...] = ()
    settings_sections: tuple[SettingsSectionSpec, ...] = ()
    settings_areas: tuple[SettingsAreaSpec, ...] = ()


@dataclass(frozen=True)
class FieldUISpec:
    name: str
    label: str | None = None
    help_text: str | None = None
    widget: str | None = None
    read_only: bool = False
    col_span: int | None = None
    rows: int | None = None
    # Only with the markdown widget: the features of the dialect the field accepts (None: all).
    markdown_features: tuple[str, ...] | None = None


@dataclass(frozen=True)
class FormSectionSpec:
    id: str
    label: str
    fields: tuple[FieldUISpec, ...]
    tab_id: str | None = None
    columns: int = 1


@dataclass(frozen=True)
class TabSpec:
    id: str
    label: str


@dataclass(frozen=True)
class FormLayoutSpec:
    sections: tuple[FormSectionSpec, ...] = ()
    tabs: tuple[TabSpec, ...] = ()


@dataclass(frozen=True)
class ListSpec:
    columns: tuple[str, ...] = ("__label__", "sysid", "updated_at")
    filters: tuple[str, ...] = ()
    title_field: str | None = None


@dataclass(frozen=True)
class ModelUISpec:
    table_key: str
    list: ListSpec = ListSpec()
    form: FormLayoutSpec = FormLayoutSpec()
