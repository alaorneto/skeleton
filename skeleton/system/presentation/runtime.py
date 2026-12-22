"""Manifest v2 presentation JSON: validation and conversion to specifications. Free of Django."""

import re

from skeleton.common.markdown import ALL_FEATURES as MARKDOWN_FEATURES

from .specs import (
    _CAPABILITY,
    _IDENTIFIER,
    _PERMISSION_ACTIONS,
    _REQUIREMENT,
    _SETTINGS_NAME,
    FIELD_DIMENSIONS_CORE_MINIMUM,
    MANIFEST_V2_CORE_MINIMUM,
    MARKDOWN_IMAGES_CORE_MINIMUM,
    MARKDOWN_WIDGET_CORE_MINIMUM,
    MAX_ADMIN_ENTRIES,
    MAX_HELP_TEXT_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_LAYOUT_FIELDS,
    MAX_MODEL_UI,
    WIDGETS,
    AdministrationSpec,
    AdminScreenSpec,
    AdminSectionSpec,
    FieldUISpec,
    FormLayoutSpec,
    FormSectionSpec,
    ListSpec,
    ModelUISpec,
    SettingsAreaSpec,
    SettingsSectionSpec,
    TabSpec,
)

SCREEN_FIELDS = (
    "id",
    "section_id",
    "label",
    "scope",
    "kind",
    "order",
    "url_name",
    "handler_id",
    "organization_admin_only",
    "sensitive",
    "require",
    "routes",
    "capability",
    "permission",
    "settings_area",
)
SETTINGS_AREA_FIELDS = ("id", "label", "section", "order", "icon", "icon_svg", "description")


class _Checks:
    """The small checks every block shares, raising the caller's error_class."""

    def __init__(self, app_label, error_class):
        self.app_label = app_label
        self.error_class = error_class

    def fail(self, message):
        raise self.error_class(message)

    def obj(self, value, allowed, required=()):
        if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
            self.fail("Unknown or missing presentation fields.")

    def entries(self, value, maximum):
        if not isinstance(value, (list, tuple)) or len(value) > maximum:
            self.fail("Presentation entry limit exceeded or invalid list.")
        return value

    def text(self, value, maximum=MAX_LABEL_LENGTH, *, empty=False):
        if not isinstance(value, str) or (not value and not empty) or len(value) > maximum or "\x00" in value:
            self.fail("Invalid presentation text.")

    def identifier(self, value):
        if not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH or not _IDENTIFIER.fullmatch(value):
            self.fail("Presentation IDs require simple identifiers.")

    def table(self, value):
        if not isinstance(value, str) or not re.fullmatch(re.escape(self.app_label) + r"\.[a-z][a-z0-9_]*", value):
            self.fail("Presentation model must belong to the application.")

    def unique(self, values, message):
        if len(values) != len(set(values)):
            self.fail(message)

    def sections(self, value):
        for item in self.entries(value, MAX_ADMIN_ENTRIES):
            self.obj(item, ("id", "label", "order"), ("id", "label"))
            self.identifier(item["id"])
            self.text(item["label"])
            if type(item.get("order", 0)) is not int:
                self.fail("Section order must be an integer.")
        ids = [item["id"] for item in value]
        self.unique(ids, "Duplicate presentation section ID.")
        return set(ids)

    def settings_name(self, value, declared):
        """``<app_label>.<id>`` of a settings section or area (#1483); one of this app must be declared."""
        if not isinstance(value, str) or len(value) > MAX_LABEL_LENGTH or not _SETTINGS_NAME.fullmatch(value):
            self.fail("A settings section or area is named <app_label>.<id>.")
        owner, identifier = value.split(".", 1)
        if owner == self.app_label and identifier not in declared:
            self.fail("A settings section or area of the application must be declared in its manifest.")


def _validate_app_url_name(c, value, message):
    if (
        not isinstance(value, str)
        or len(value) > MAX_LABEL_LENGTH
        or not re.fullmatch(re.escape(c.app_label) + r"(?:\:[a-zA-Z_][a-zA-Z0-9_-]*)+", value)
    ):
        c.fail(message)


def _validate_tenant_screen(c, screen):
    if screen.get("handler_id") is not None:
        c.fail("Tenant screens cannot declare platform handlers.")
    if screen["kind"] == "custom":
        _validate_app_url_name(c, screen.get("url_name"), "Custom tenant URL must use the application namespace.")
        routes = screen.get("routes")
        if routes is not None:
            items = c.entries(routes, MAX_ADMIN_ENTRIES)
            for route in items:
                _validate_app_url_name(c, route, "Custom tenant sub-routes must use the application namespace.")
            c.unique(items, "Duplicate administrative screen sub-route.")
        capability = screen.get("capability")
        if capability is not None and (
            not isinstance(capability, str)
            or len(capability) > MAX_LABEL_LENGTH
            or not _CAPABILITY.fullmatch(capability)
        ):
            c.fail("A screen capability must be a dotted capability identifier.")
        permission = screen.get("permission")
        if permission is not None:
            actions = "|".join(_PERMISSION_ACTIONS)
            pattern = re.escape(c.app_label) + rf"\.[a-z][a-z0-9_]*:(?:{actions})\Z"
            if (
                not isinstance(permission, str)
                or len(permission) > MAX_LABEL_LENGTH
                or not re.fullmatch(pattern, permission)
            ):
                c.fail("A screen permission must name an owned table and action (<app_label>.<model>:<action>).")
        if not screen.get("organization_admin_only", False) and capability is None and permission is None:
            c.fail("Tenant custom parameter screens require organization-admin restriction or an explicit gate.")
        requirement = screen.get("require")
        if requirement is not None and (
            not isinstance(requirement, str)
            or len(requirement) > MAX_LABEL_LENGTH
            or not _REQUIREMENT.fullmatch(requirement)
            or requirement.split(".", 1)[0] != c.app_label
        ):
            c.fail("A screen requirement must name a condition of the application (<app_label>.<name>).")
    else:
        if screen.get("url_name") is not None:
            c.fail("Only custom tenant screens may declare a URL.")
        if screen.get("require") is not None:
            c.fail("Only custom tenant screens may declare a requirement.")
        if any(screen.get(key) not in (None, (), []) for key in ("routes", "capability", "permission")):
            c.fail("Only custom tenant screens may declare sub-routes or gates.")


def _validate_settings_areas(c, administration):
    """The app's own sections and areas of the settings rail (#1483); returns the area IDs."""
    section_ids = c.sections(administration.get("settings_sections", []))
    areas = c.entries(administration.get("settings_areas", []), MAX_ADMIN_ENTRIES)
    for area in areas:
        c.obj(area, SETTINGS_AREA_FIELDS, ("id", "label", "section"))
        c.identifier(area["id"])
        c.text(area["label"])
        c.settings_name(area["section"], section_ids)
        if type(area.get("order", 0)) is not int:
            c.fail("Settings area order must be an integer.")
        for key in ("icon", "icon_svg", "description"):
            c.text(area.get(key, ""), empty=True)
        if area.get("icon") and area.get("icon_svg"):
            c.fail("A settings area declares either icon or icon_svg, not both.")
        if area.get("icon") and not re.fullmatch(r"[a-z][a-z_]{0,63}", area["icon"]):
            c.fail("A settings area icon must name a concept (lowercase letters and underscores).")
        path = area.get("icon_svg", "")
        if path and (
            not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*\.svg", path)
            or ".." in path
            or path.split("/")[0] in ("migrations", "templates", "docs", "wheels")
        ):
            c.fail("A settings area icon_svg must be an .svg file inside the application.")
    c.unique([area["id"] for area in areas], "Duplicate settings area ID.")
    return {area["id"] for area in areas}


def _validate_screen(c, screen, section_ids, area_ids):
    c.obj(screen, SCREEN_FIELDS, ("id", "section_id", "label", "scope", "kind"))
    c.identifier(screen["id"])
    c.identifier(screen["section_id"])
    c.text(screen["label"])
    if screen["section_id"] not in section_ids:
        c.fail("Administrative screen requires a declared section.")
    if screen["scope"] not in ("platform", "organization") or screen["kind"] not in ("configuration", "custom"):
        c.fail("Invalid administrative screen scope/kind.")
    if type(screen.get("order", 0)) is not int or any(
        type(screen.get(key, False)) is not bool for key in ("organization_admin_only", "sensitive")
    ):
        c.fail("Invalid administrative screen order/flags.")
    if screen.get("settings_area") is not None:
        if screen["scope"] != "organization":
            c.fail("Only organization screens may name a settings area.")
        c.settings_name(screen["settings_area"], area_ids)
    if screen["scope"] == "platform":
        if (
            screen["kind"] != "custom"
            or not screen.get("handler_id")
            or screen.get("url_name") is not None
            or screen.get("organization_admin_only", False)
            or screen.get("require") is not None
            or any(screen.get(key) not in (None, (), []) for key in ("routes", "capability", "permission"))
        ):
            c.fail("Platform parameter screens require an owned handler, not tenant resources.")
        c.identifier(screen["handler_id"])
    else:
        _validate_tenant_screen(c, screen)


def _validate_administration(c, runtime):
    """Sections and screens; returns the configuration section IDs."""
    administration = runtime.get("administration", {})
    c.obj(administration, ("configuration_sections", "sections", "screens", "settings_sections", "settings_areas"))
    configuration_ids = c.sections(administration.get("configuration_sections", []))
    section_ids = c.sections(administration.get("sections", []))
    area_ids = _validate_settings_areas(c, administration)
    screens = c.entries(administration.get("screens", []), MAX_ADMIN_ENTRIES)
    for screen in screens:
        _validate_screen(c, screen, section_ids, area_ids)
    c.unique([screen["id"] for screen in screens], "Duplicate administrative screen ID.")
    return configuration_ids


def _validate_configuration_fields(c, runtime, configuration_ids):
    # Precondition: each item is an object; the manifest validation (packages) checks it first.
    configuration = c.entries(runtime.get("configuration_fields", []), MAX_LAYOUT_FIELDS)
    for item in configuration:
        if item.get("label") is not None:
            c.text(item["label"])
        c.text(item.get("help_text", ""), MAX_HELP_TEXT_LENGTH, empty=True)
        if item.get("section_id") is not None:
            c.identifier(item["section_id"])
            if item["section_id"] not in configuration_ids:
                c.fail("Configuration field references an unknown section.")


def _validate_list(c, listing):
    c.obj(listing, ("columns", "filters", "title_field"))
    for key in ("columns", "filters"):
        if key in listing:
            names = c.entries(listing[key], MAX_LAYOUT_FIELDS)
            if key == "columns" and not names:
                c.fail("A model list requires at least one column.")
            for name in names:
                if key == "columns" and name == "__label__":
                    continue
                c.identifier(name)
            c.unique(names, "Duplicate list column/filter.")
    if listing.get("title_field") is not None:
        c.identifier(listing["title_field"])


def _validate_form_field(c, field, field_names):
    if isinstance(field, str):
        c.identifier(field)
        field_names.append(field)
        return
    c.obj(
        field, ("name", "label", "help_text", "widget", "read_only", "col_span", "rows", "markdown_features"), ("name",)
    )
    c.identifier(field["name"])
    field_names.append(field["name"])
    if field.get("label") is not None:
        c.text(field["label"])
    if field.get("help_text") is not None:
        c.text(field["help_text"], MAX_HELP_TEXT_LENGTH, empty=True)
    if field.get("widget") is not None and field["widget"] not in WIDGETS:
        c.fail("Unknown presentation widget.")
    if type(field.get("read_only", False)) is not bool:
        c.fail("read_only must be boolean.")
    for dimension, maximum in (("col_span", 12), ("rows", 40)):
        value = field.get(dimension)
        if value is not None and (type(value) is not int or not 1 <= value <= maximum):
            c.fail(f"{dimension} must be an integer from 1 to {maximum} or null.")
    if field.get("rows") is not None and (
        field.get("read_only", False) or field.get("widget") not in (None, "textarea", "markdown", "json")
    ):
        c.fail("rows requires an editable textarea widget.")
    if field.get("markdown_features") is not None:
        features = field["markdown_features"]
        if field.get("widget") != "markdown":
            c.fail("markdown_features requires the markdown widget.")
        if (
            type(features) is not list
            or not features
            or any(type(name) is not str or name not in MARKDOWN_FEATURES for name in features)
        ):
            c.fail("markdown_features must be a non-empty list of known Markdown features.")
        c.unique(features, "Duplicate Markdown feature.")


def _validate_form_layout(c, layout):
    c.obj(layout, ("sections", "tabs"))
    tabs = c.entries(layout.get("tabs", []), MAX_ADMIN_ENTRIES)
    for tab in tabs:
        c.obj(tab, ("id", "label"), ("id", "label"))
        c.identifier(tab["id"])
        c.text(tab["label"])
    c.unique([tab["id"] for tab in tabs], "Duplicate form tab ID.")
    tab_ids = {tab["id"] for tab in tabs}
    form_sections = c.entries(layout.get("sections", []), MAX_ADMIN_ENTRIES)
    field_count = 0
    field_names = []
    for section in form_sections:
        c.obj(section, ("id", "label", "fields", "tab_id", "columns"), ("id", "label", "fields"))
        c.identifier(section["id"])
        c.text(section["label"])
        if section.get("tab_id") is not None and section["tab_id"] not in tab_ids:
            c.fail("Form section references an unknown tab.")
        if type(section.get("columns", 1)) is not int or section.get("columns", 1) not in (1, 2):
            c.fail("Form sections support one or two columns.")
        fields = c.entries(section["fields"], MAX_LAYOUT_FIELDS)
        field_count += len(fields)
        for field in fields:
            _validate_form_field(c, field, field_names)
    if field_count > MAX_LAYOUT_FIELDS:
        c.fail("Form field entry limit exceeded.")
    c.unique(field_names, "A form field may appear only once.")
    c.unique([section["id"] for section in form_sections], "Duplicate form section ID.")
    if tab_ids - {section.get("tab_id") for section in form_sections}:
        c.fail("Every form tab must contain a section.")


def _validate_model_ui(c, runtime):
    models = c.entries(runtime.get("model_ui", []), MAX_MODEL_UI)
    for model in models:
        c.obj(model, ("table_key", "list", "form"), ("table_key",))
        c.table(model["table_key"])
        _validate_list(c, model.get("list", {}))
        _validate_form_layout(c, model.get("form", {}))
    c.unique([model["table_key"] for model in models], "Duplicate model presentation.")


def validate_runtime_presentation(runtime, app_label, *, error_class=ValueError):
    """Validate v2 JSON before loading any Django or publisher code; never normalize it.

    The blocks run in their original order: the first failure decides the message.
    """
    c = _Checks(app_label, error_class)
    configuration_ids = _validate_administration(c, runtime)
    _validate_configuration_fields(c, runtime, configuration_ids)
    _validate_model_ui(c, runtime)


def required_presentation_core(runtime) -> str:
    """Return the minimum core for validated JSON without adding signed defaults."""
    dimensions = markdown = False
    for model in runtime.get("model_ui", ()):
        for section in model.get("form", {}).get("sections", ()):
            for field in section["fields"]:
                if not isinstance(field, dict):
                    continue
                if field.get("widget") == "markdown":
                    if "image" in (field.get("markdown_features") or ()):
                        return MARKDOWN_IMAGES_CORE_MINIMUM
                    markdown = True
                dimensions = dimensions or "col_span" in field or "rows" in field
    if markdown:
        return MARKDOWN_WIDGET_CORE_MINIMUM
    return FIELD_DIMENSIONS_CORE_MINIMUM if dimensions else MANIFEST_V2_CORE_MINIMUM


def _field_spec(field):
    values = dict(field)
    if values.get("markdown_features") is not None:
        values["markdown_features"] = tuple(values["markdown_features"])
    return FieldUISpec(**values)


def _screen_spec(item):
    values = dict(item)
    if "routes" in values and values["routes"] is not None:
        values["routes"] = tuple(values["routes"])
    return AdminScreenSpec(**values)


def presentation_from_runtime(runtime):
    administration = runtime.get("administration", {})
    admin = AdministrationSpec(
        configuration_sections=tuple(
            AdminSectionSpec(**item) for item in administration.get("configuration_sections", ())
        ),
        sections=tuple(AdminSectionSpec(**item) for item in administration.get("sections", ())),
        screens=tuple(_screen_spec(item) for item in administration.get("screens", ())),
        settings_sections=tuple(SettingsSectionSpec(**item) for item in administration.get("settings_sections", ())),
        settings_areas=tuple(SettingsAreaSpec(**item) for item in administration.get("settings_areas", ())),
    )
    ui = []
    for item in runtime.get("model_ui", ()):
        listing = item.get("list", {})
        layout = item.get("form", {})
        ui.append(
            ModelUISpec(
                item["table_key"],
                ListSpec(
                    tuple(listing.get("columns", ListSpec().columns)),
                    tuple(listing.get("filters", ())),
                    listing.get("title_field"),
                ),
                FormLayoutSpec(
                    tuple(
                        FormSectionSpec(
                            section["id"],
                            section["label"],
                            tuple(
                                FieldUISpec(field) if isinstance(field, str) else _field_spec(field)
                                for field in section["fields"]
                            ),
                            section.get("tab_id"),
                            section.get("columns", 1),
                        )
                        for section in layout.get("sections", ())
                    ),
                    tuple(TabSpec(**tab) for tab in layout.get("tabs", ())),
                ),
            )
        )
    return admin, tuple(ui)
