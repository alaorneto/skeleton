"""Application and core manifests: validation, loading and the template of a new app."""

import json
import re
from pathlib import Path

from skeleton.system.presentation import (
    FIELD_DIMENSIONS_CORE_MINIMUM,
    MANIFEST_V2_CORE_MINIMUM,
    MARKDOWN_IMAGES_CORE_MINIMUM,
    MARKDOWN_WIDGET_CORE_MINIMUM,
    required_presentation_core,
    validate_runtime_presentation,
)
from skeleton_protocol import limits, requirements
from skeleton_protocol.archive import required_documents  # noqa: F401 - historical location
from skeleton_protocol.envelope import (
    APPLICATION_KINDS,
    validate_application_identity,
    validate_core_identity,
    validate_core_sources,
    validate_files,
    validate_header,
    validate_lifecycle,
    validate_migrations,
    validate_python_dependencies,
    validate_relations,
)
from skeleton_protocol.errors import PackageError, _fail
from skeleton_protocol.limits import (
    ACCESS_PROFILE_ID,
    ACCESS_PROFILES_CORE_MINIMUM,
    ADMIN_REQUIREMENT_CORE_MINIMUM,
    ADMIN_SCREEN_SETTINGS_CORE_MINIMUM,
    BUNDLED_LIBRARY_KIND,
    CONFIGURATION_OWNERS,
    DOCUMENT_TEMPLATE_SLUG,
    DOCUMENT_TEMPLATES_CORE_MINIMUM,
    INSTANCE_THEME_RESERVED_DIRECTORIES,
    INSTANCE_THEME_SLUG,
    INSTANCE_THEMES_CORE_MINIMUM,
    INTEGRATION_NAME,
    MAX_ACCESS_PROFILES,
    MAX_DOCUMENT_TEMPLATES,
    MAX_INBOUND_WEBHOOKS,
    MAX_INSTANCE_THEMES,
    MAX_PROFILE_PERMISSIONS,
    MAX_PUBLIC_LINKS,
    MAX_SECRET_FIELDS,
    NAVIGATION_ICON_CORE_MINIMUM,
    OUTBOUND_HOST_LABEL,
    PLATFORM_MANAGED_CONFIG_CORE_MINIMUM,
    PORTAL_CORE_MINIMUM,
    PROFILE_ACTIONS,
    SECRET_SCOPES,
    SERVICE_API_CORE_MINIMUM,
    SERVICE_CLASS,
)
from skeleton_protocol.primitives import (
    _core_floor_at_least,
    _identifier,
    _json,
    _object,
    _owned_module,
    _path,
    _string,
    canonical_json,
)


def _validate_service_api(value, prefix):
    """runtime.service_api: one module inside the app package and simple, unique class names."""
    _object(value, ("module", "classes"), ("module", "classes"))
    module = value["module"]
    if not _owned_module(module, prefix):
        _fail("runtime.service_api.module must belong to the application.")
    classes = value["classes"]
    if (
        not isinstance(classes, list)
        or not 1 <= len(classes) <= limits.MAX_SERVICE_CLASSES
        or len(set(classes)) != len(classes)
        or any(not isinstance(name, str) or not SERVICE_CLASS.fullmatch(name) for name in classes)
    ):
        _fail("runtime.service_api.classes requires unique simple class names.")


MANIFEST_FIELDS = frozenset(
    {
        "manifest_version",
        "kind",
        "app_id",
        "component_id",
        "app_label",
        "package_name",
        "app_config",
        "name",
        "description",
        "version",
        "publisher",
        "compatibility",
        "dependencies",
        "conflicts",
        "runtime",
        "migrations",
        "files",
        "python_dependencies",
        "lifecycle",
        "release_notes",
        "build",
        "suite",
    }
)
MANIFEST_REQUIRED = frozenset(
    {
        "manifest_version",
        "kind",
        "name",
        "description",
        "version",
        "publisher",
        "compatibility",
        "dependencies",
        "migrations",
        "files",
        "python_dependencies",
        "lifecycle",
    }
)


def _validate_header(value):
    """Fields, format, kind and the scalar identity of any manifest; returns the canonical copy."""
    _object(value, MANIFEST_FIELDS, MANIFEST_REQUIRED)
    return validate_header(json.loads(canonical_json(value)))


# How a first-party app comes on in the organizations (#1327); third-party apps have no such field.
ACTIVATION_MODES = ("manual", "default_on")


def _runtime_fields(m, bundled):
    runtime_fields = (
        "urls",
        "api_urls",
        "default_enabled",
        "configuration_fields",
        "navigation",
        "documentation_root",
    )
    if m["manifest_version"] == 2:
        runtime_fields += (
            "administration",
            "model_ui",
            "service_api",
            "portal_urls",
            "portal_api_urls",
            "instance_themes",
            # Landing pages of the app (#1471), offered to the instance and to the organizations.
            "landing_pages",
            "document_templates",
            # Help articles of the app (#1278), shown by the help center of the instance.
            "help",
            "access_profiles",
            "access_profile_contributions",
            # The external integrations of the app (#1200).
            "outbound_hosts",
            "secret_fields",
            "inbound_webhooks",
            "public_links",
            # The steps to connect the app to its provider, shown on the app's page (#1486).
            "connection_steps",
            # What the app needs from the instance, checked before any operation (#1546).
            "requirements",
        )
        if not _core_floor_at_least(m["compatibility"]["skeleton"], MANIFEST_V2_CORE_MINIMUM):
            _fail("Manifest v2 requires a core minimum of " + MANIFEST_V2_CORE_MINIMUM + ".")
    if bundled:
        if m["manifest_version"] != 2:
            _fail("First-party apps use manifest v2.")
        # Only a first-party app may come on by itself in every organization (#1327).
        runtime_fields += ("user_urls", "activation")
    return runtime_fields


def _validate_configuration_fields(m, r):
    names = set()
    for config in r["configuration_fields"]:
        config_fields = ("name", "type", "default", "max_length")
        if m["manifest_version"] == 2:
            config_fields += ("label", "help_text", "section_id", "managed_by")
        _object(config, config_fields, ("name", "type", "default"))
        name = _identifier(config["name"])
        if m["manifest_version"] == 2 and name in {"enabled", "revision", "csrfmiddlewaretoken"}:
            _fail("Reserved application configuration control name.")
        if name in names or any(s in name for s in ("secret", "password", "token", "private_key")):
            _fail("Duplicate or secret application configuration.")
        names.add(name)
        expected = {"str": str, "int": int, "bool": bool}.get(config["type"])
        maximum = config.get("max_length", 200)
        if (
            expected is None
            or type(config["default"]) is not expected
            or type(maximum) is not int
            or not 1 <= maximum <= 10000
            or (expected is str and len(config["default"]) > maximum)
        ):
            _fail("Invalid scalar configuration field.")
        owner = config.get("managed_by", "organization")
        if owner not in CONFIGURATION_OWNERS:
            _fail("Invalid configuration field owner.")
        if owner == "platform" and not _core_floor_at_least(
            m["compatibility"]["skeleton"], PLATFORM_MANAGED_CONFIG_CORE_MINIMUM
        ):
            _fail("managed_by platform requires a core minimum of " + PLATFORM_MANAGED_CONFIG_CORE_MINIMUM + ".")


# The subject of a menu entry (#1276): the rail groups the apps of a domain under it.
NAVIGATION_SUBJECT_CORE_MINIMUM = "0.26.0"
# ``permanent`` and ``query`` in runtime.public_links (#1404): a link without validity that answers
# GET with the declared query parameters; ``package build`` writes this floor when an app uses one.
PERMANENT_PUBLIC_LINKS_CORE_MINIMUM = "0.33.0"
MAX_PUBLIC_LINK_QUERY = 5
# ``accepts_post`` and ``failure_limit`` (#1453): a permanent link that takes a form (a kiosk), with
# a limit of refused answers an hour per link.
POSTING_PUBLIC_LINKS_CORE_MINIMUM = "0.37.0"
MAX_PUBLIC_LINK_FAILURES = 100
DEFAULT_PUBLIC_LINK_FAILURES = 10
PUBLIC_LINK_QUERY_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}\Z")
# More than ``MAX_OUTBOUND_HOSTS`` exact hosts in runtime.outbound_hosts (#1476): a provider with a host
# per state, such as the national health data network. ``package build`` writes this floor then.
MANY_OUTBOUND_HOSTS_CORE_MINIMUM = "0.40.0"
MAX_MANY_OUTBOUND_HOSTS = 64


# Order, extra gates and variants of a menu entry, and the app's own sections and areas of the
# organization's settings rail (#1483).
NAVIGATION_PROFILES_CORE_MINIMUM = "0.42.0"
SETTINGS_AREAS_CORE_MINIMUM = "0.42.0"
# The steps to connect an app to its provider, shown on its page in the organization (#1486).
CONNECTION_STEPS_CORE_MINIMUM = "0.42.0"
MAX_CONNECTION_STEPS = 8
# What the app needs from the instance, checked before any operation (runtime.requirements, #1546).
INSTANCE_REQUIREMENTS_CORE_MINIMUM = "0.46.0"
MAX_NAVIGATION_VARIANTS = 10
MAX_NAVIGATION_ORDER = 10_000


def _validate_navigation(m, r, label):
    fields = ("label", "url_name", "table_key", "action")
    if m["manifest_version"] == 2:
        fields += ("icon", "icon_svg", "subject", "order", "capability", "permission", "variants")
    for entry in r["navigation"]:
        _object(entry, fields, ("label", "url_name", "table_key"))
        _string(entry["label"], 200)
        _string(entry["url_name"], 200)
        if (
            not isinstance(entry["table_key"], str)
            or not re.fullmatch(re.escape(label) + r"\.[a-z][a-z0-9_]*", entry["table_key"])
            or entry.get("action", "read")
            not in ("read", "create", "update", "delete", "restore", "manage_access", "audit")
        ):
            _fail("Invalid navigation ownership/action.")
        _validate_navigation_icon(m, entry)
        _validate_navigation_subject(m, entry)
        _validate_navigation_profiles(m, entry, label)


def _validate_navigation_order(value):
    if type(value) is not int or not 0 <= value <= MAX_NAVIGATION_ORDER:
        _fail(f"navigation order must be an integer from 0 to {MAX_NAVIGATION_ORDER}.")


def _validate_navigation_gate(entry):
    """The optional extra gate (#1483): a capability or a table permission. It only hides or renames."""
    if "capability" in entry and (
        not isinstance(entry["capability"], str)
        or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", entry["capability"])
    ):
        _fail("navigation capability must be a dotted capability identifier.")
    if "permission" in entry and (
        not isinstance(entry["permission"], str)
        or not re.fullmatch(
            r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*:(?:read|create|update|delete|restore|manage_access|audit)",
            entry["permission"],
        )
    ):
        _fail("navigation permission must name a table and action (<app_label>.<model>:<action>).")


def _validate_navigation_profiles(m, entry, label):
    """Order, extra gate and variants of a menu entry (#1483), with their core floor."""
    if not {"order", "capability", "permission", "variants"} & set(entry):
        return
    if "order" in entry:
        _validate_navigation_order(entry["order"])
    _validate_navigation_gate(entry)
    variants = entry.get("variants", [])
    if not isinstance(variants, list) or len(variants) > MAX_NAVIGATION_VARIANTS:
        _fail(f"navigation variants must be a list of up to {MAX_NAVIGATION_VARIANTS} items.")
    for variant in variants:
        _object(variant, ("capability", "permission", "label", "url_name", "subject", "order"), ())
        if not {"capability", "permission"} & set(variant):
            _fail("A navigation variant names the capability or the permission it is for.")
        _validate_navigation_gate(variant)
        if "label" in variant:
            _string(variant["label"], 200)
        if "url_name" in variant:
            _string(variant["url_name"], 200)
            if not variant["url_name"].startswith(label + ":"):
                _fail("A navigation variant must use a route of the application.")
        if "order" in variant:
            _validate_navigation_order(variant["order"])
        _validate_navigation_subject(m, variant)
    if not _core_floor_at_least(m["compatibility"]["skeleton"], NAVIGATION_PROFILES_CORE_MINIMUM):
        _fail(
            "navigation order, gates and variants require a core minimum of " + NAVIGATION_PROFILES_CORE_MINIMUM + "."
        )


def _validate_navigation_subject(m, entry):
    """The subject of a menu entry (#1276): a short single-line label, with its core floor."""
    if "subject" not in entry:
        return
    subject = entry["subject"]
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 40 or subject != subject.strip():
        _fail("navigation subject must be a label of 1 to 40 characters without surrounding spaces.")
    if any(char in subject for char in "\r\n\t"):
        _fail("navigation subject must be a single line.")
    if not _core_floor_at_least(m["compatibility"]["skeleton"], NAVIGATION_SUBJECT_CORE_MINIMUM):
        _fail("navigation subject requires a core minimum of " + NAVIGATION_SUBJECT_CORE_MINIMUM + ".")


def _validate_navigation_icon(m, entry):
    """The icon of a menu entry (#842): a concept name or a stroke SVG inside the app, not both.

    Only the shape is checked here (no Django, no files): the concept and the SVG itself are
    checked against the icons of the core and of the other apps by ``skeleton.E051``.
    """
    if "icon" not in entry and "icon_svg" not in entry:
        return
    if "icon" in entry and "icon_svg" in entry:
        _fail("A navigation entry declares either icon or icon_svg, not both.")
    if "icon" in entry and (
        not isinstance(entry["icon"], str) or not re.fullmatch(r"[a-z][a-z_]{0,63}", entry["icon"])
    ):
        _fail("navigation icon must name a concept (lowercase letters and underscores).")
    if "icon_svg" in entry:
        _path(entry["icon_svg"])
        if not entry["icon_svg"].endswith(".svg") or entry["icon_svg"].split("/")[0] in {
            "migrations",
            "templates",
            "docs",
            "wheels",
        }:
            _fail("navigation icon_svg must be an .svg file outside migrations, templates, docs or wheels.")
    if not _core_floor_at_least(m["compatibility"]["skeleton"], NAVIGATION_ICON_CORE_MINIMUM):
        _fail("navigation icon requires a core minimum of " + NAVIGATION_ICON_CORE_MINIMUM + ".")


def _validate_presentation(m, r, label, prefix):
    """Manifest v2 presentation and service API, with the core floors they require."""
    validate_runtime_presentation(r, label, error_class=PackageError)
    required = required_presentation_core(r)
    if required == FIELD_DIMENSIONS_CORE_MINIMUM and not _core_floor_at_least(
        m["compatibility"]["skeleton"], FIELD_DIMENSIONS_CORE_MINIMUM
    ):
        _fail("Field dimensions require a core minimum of 0.3.0.")
    if required == MARKDOWN_WIDGET_CORE_MINIMUM and not _core_floor_at_least(
        m["compatibility"]["skeleton"], MARKDOWN_WIDGET_CORE_MINIMUM
    ):
        _fail("The markdown widget requires a core minimum of " + MARKDOWN_WIDGET_CORE_MINIMUM + ".")
    if required == MARKDOWN_IMAGES_CORE_MINIMUM and not _core_floor_at_least(
        m["compatibility"]["skeleton"], MARKDOWN_IMAGES_CORE_MINIMUM
    ):
        _fail("Images in formatted text require a core minimum of " + MARKDOWN_IMAGES_CORE_MINIMUM + ".")
    screens = r.get("administration", {}).get("screens", ())
    if any(screen.get("require") is not None for screen in screens) and not _core_floor_at_least(
        m["compatibility"]["skeleton"], ADMIN_REQUIREMENT_CORE_MINIMUM
    ):
        _fail("A screen requirement (require) needs a core minimum of " + ADMIN_REQUIREMENT_CORE_MINIMUM + ".")
    if any(
        screen.get("routes")
        or screen.get("capability") is not None
        or screen.get("permission") is not None
        or (
            screen.get("scope") == "organization"
            and screen.get("kind") == "custom"
            and not screen.get("organization_admin_only", False)
        )
        for screen in screens
    ) and not _core_floor_at_least(m["compatibility"]["skeleton"], ADMIN_SCREEN_SETTINGS_CORE_MINIMUM):
        _fail("Screen routes or custom gates require a core minimum of " + ADMIN_SCREEN_SETTINGS_CORE_MINIMUM + ".")
    administration = r.get("administration", {})
    if (
        administration.get("settings_sections")
        or administration.get("settings_areas")
        or any(screen.get("settings_area") is not None for screen in screens)
    ) and not _core_floor_at_least(m["compatibility"]["skeleton"], SETTINGS_AREAS_CORE_MINIMUM):
        _fail("Settings sections and areas require a core minimum of " + SETTINGS_AREAS_CORE_MINIMUM + ".")
    if "service_api" in r:
        _validate_service_api(r["service_api"], prefix)
        if not _core_floor_at_least(m["compatibility"]["skeleton"], SERVICE_API_CORE_MINIMUM):
            _fail("runtime.service_api requires a core minimum of " + SERVICE_API_CORE_MINIMUM + ".")
    if any(r.get(key) is not None for key in ("portal_urls", "portal_api_urls")) and not _core_floor_at_least(
        m["compatibility"]["skeleton"], PORTAL_CORE_MINIMUM
    ):
        _fail("runtime.portal_urls requires a core minimum of " + PORTAL_CORE_MINIMUM + ".")


def _validate_instance_themes(m, value):
    """runtime.instance_themes (#642): up to four theme directories of the app, with the core floor."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_INSTANCE_THEMES:
        _fail(f"runtime.instance_themes requires 1 to {MAX_INSTANCE_THEMES} entries.")
    slugs, paths = set(), []
    for entry in value:
        _object(entry, ("slug", "path"), ("slug", "path"))
        slug, path = entry["slug"], entry["path"]
        if not isinstance(slug, str) or not INSTANCE_THEME_SLUG.fullmatch(slug) or slug in slugs:
            _fail("runtime.instance_themes requires unique slugs of lowercase letters, digits and hyphens.")
        _path(path)
        if path.split("/")[0] in INSTANCE_THEME_RESERVED_DIRECTORIES:
            _fail("runtime.instance_themes path cannot live in migrations, templates, static, docs or wheels.")
        if any(path == other or path.startswith(other + "/") or other.startswith(path + "/") for other in paths):
            _fail("runtime.instance_themes paths must be distinct and never nested.")
        slugs.add(slug)
        paths.append(path)
    if not _core_floor_at_least(m["compatibility"]["skeleton"], INSTANCE_THEMES_CORE_MINIMUM):
        _fail("runtime.instance_themes requires a core minimum of " + INSTANCE_THEMES_CORE_MINIMUM + ".")


def _validate_landing_pages(m, value):
    """runtime.landing_pages (#1471): up to four page directories of the app, with the core floor."""
    from .landing_pages import LANDING_PAGES_CORE_MINIMUM, MAX_LANDING_PAGES

    if not isinstance(value, list) or not 1 <= len(value) <= MAX_LANDING_PAGES:
        _fail(f"runtime.landing_pages requires 1 to {MAX_LANDING_PAGES} entries.")
    slugs, paths = set(), []
    for entry in value:
        _object(entry, ("slug", "path"), ("slug", "path"))
        slug, path = entry["slug"], entry["path"]
        if not isinstance(slug, str) or not INSTANCE_THEME_SLUG.fullmatch(slug) or slug in slugs:
            _fail("runtime.landing_pages requires unique slugs of lowercase letters, digits and hyphens.")
        _path(path)
        if path.split("/")[0] in INSTANCE_THEME_RESERVED_DIRECTORIES:
            _fail("runtime.landing_pages path cannot live in migrations, templates, static, docs or wheels.")
        if any(path == other or path.startswith(other + "/") or other.startswith(path + "/") for other in paths):
            _fail("runtime.landing_pages paths must be distinct and never nested.")
        slugs.add(slug)
        paths.append(path)
    if not _core_floor_at_least(m["compatibility"]["skeleton"], LANDING_PAGES_CORE_MINIMUM):
        _fail("runtime.landing_pages requires a core minimum of " + LANDING_PAGES_CORE_MINIMUM + ".")


def _validate_document_templates(m, value):
    """runtime.document_templates (#1189): up to eight template directories of the app, with the core floor."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_DOCUMENT_TEMPLATES:
        _fail(f"runtime.document_templates requires 1 to {MAX_DOCUMENT_TEMPLATES} entries.")
    slugs, paths = set(), []
    for entry in value:
        _object(entry, ("slug", "path"), ("slug", "path"))
        slug, path = entry["slug"], entry["path"]
        if not isinstance(slug, str) or not DOCUMENT_TEMPLATE_SLUG.fullmatch(slug) or slug in slugs:
            _fail("runtime.document_templates requires unique slugs of lowercase letters, digits and hyphens.")
        _path(path)
        if path.split("/")[0] in INSTANCE_THEME_RESERVED_DIRECTORIES:
            _fail("runtime.document_templates path cannot live in migrations, templates, static, docs or wheels.")
        if any(path == other or path.startswith(other + "/") or other.startswith(path + "/") for other in paths):
            _fail("runtime.document_templates paths must be distinct and never nested.")
        slugs.add(slug)
        paths.append(path)
    if not _core_floor_at_least(m["compatibility"]["skeleton"], DOCUMENT_TEMPLATES_CORE_MINIMUM):
        _fail("runtime.document_templates requires a core minimum of " + DOCUMENT_TEMPLATES_CORE_MINIMUM + ".")


def _validate_help(m, value, bundled):
    """runtime.help (#1278): one directory of help articles of the app, with the core floor.

    A first-party app (#1284) ships inside the core wheel at the core's own version, so it always
    has the feature its core has: the floor only guards apps released apart from the core.
    """
    from .help_articles import HELP_CORE_MINIMUM, validate_runtime_help

    try:
        validate_runtime_help(value)
    except ValueError as error:
        _fail(str(error))
    if not bundled and not _core_floor_at_least(m["compatibility"]["skeleton"], HELP_CORE_MINIMUM):
        _fail("runtime.help requires a core minimum of " + HELP_CORE_MINIMUM + ".")


def _validate_profile_permissions(value, label):
    """The table permissions of a profile or contribution (#1059): own tables, table actions only."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_PROFILE_PERMISSIONS:
        _fail(f"An access profile requires 1 to {MAX_PROFILE_PERMISSIONS} table permissions.")
    tables = set()
    for entry in value:
        if isinstance(entry, dict) and set(entry) - {"table_key", "actions"}:
            _fail("An access profile gives table permissions only, never capabilities.")
        _object(entry, ("table_key", "actions"), ("table_key", "actions"))
        table_key, actions = entry["table_key"], entry["actions"]
        if not isinstance(table_key, str) or not re.fullmatch(re.escape(label) + r"\.[a-z][a-z0-9_]*", table_key):
            _fail("An access profile gives permissions only on tables of its own application.")
        if table_key in tables:
            _fail("Duplicate table in an access profile.")
        tables.add(table_key)
        if (
            not isinstance(actions, list)
            or not actions
            or len(set(actions)) != len(actions)
            or any(action not in PROFILE_ACTIONS for action in actions)
        ):
            _fail("Access profile actions must be unique table actions: " + ", ".join(PROFILE_ACTIONS) + ".")


def _validate_access_profiles(m, r, label):
    """runtime.access_profiles and runtime.access_profile_contributions (#1059), with the core floor."""
    profiles = r.get("access_profiles", [])
    contributions = r.get("access_profile_contributions", [])
    for value in (profiles, contributions):
        if not isinstance(value, list) or len(value) > MAX_ACCESS_PROFILES:
            _fail(f"Access profiles and contributions are lists of at most {MAX_ACCESS_PROFILES} entries.")
    ids = set()
    for profile in profiles:
        if isinstance(profile, dict) and "capabilities" in profile:
            _fail("An access profile gives table permissions only, never capabilities.")
        _object(profile, ("id", "label", "description", "table_permissions"), ("id", "label", "table_permissions"))
        identifier = profile["id"]
        if (
            not isinstance(identifier, str)
            or not ACCESS_PROFILE_ID.fullmatch(identifier)
            or identifier.split(".", 1)[0] != label
        ):
            _fail("An access profile ID is <app_label>.<name> of its own application, up to 64 characters.")
        if identifier in ids:
            _fail("Duplicate access profile ID.")
        ids.add(identifier)
        _string(profile["label"], 150)
        if "description" in profile and (
            not isinstance(profile["description"], str) or len(profile["description"]) > 500
        ):
            _fail("An access profile description is a text of up to 500 characters.")
        _validate_profile_permissions(profile["table_permissions"], label)
    targets = set()
    for contribution in contributions:
        if isinstance(contribution, dict) and "capabilities" in contribution:
            _fail("An access profile gives table permissions only, never capabilities.")
        _object(contribution, ("profile", "table_permissions"), ("profile", "table_permissions"))
        target = contribution["profile"]
        if not isinstance(target, str) or not ACCESS_PROFILE_ID.fullmatch(target) or target in ids:
            _fail("A contribution names the access profile of another application.")
        if target in targets:
            _fail("Duplicate access profile contribution.")
        targets.add(target)
        _validate_profile_permissions(contribution["table_permissions"], label)
    if (profiles or contributions) and not _core_floor_at_least(
        m["compatibility"]["skeleton"], ACCESS_PROFILES_CORE_MINIMUM
    ):
        _fail("runtime.access_profiles requires a core minimum of " + ACCESS_PROFILES_CORE_MINIMUM + ".")


INTEGRATION_KEYS = ("outbound_hosts", "secret_fields", "inbound_webhooks", "public_links", "connection_steps")


def outbound_host_port(entry):
    """``(host, port)`` of a ``runtime.outbound_hosts`` entry, the port 443 when omitted; ``None`` if invalid.

    Exact DNS names only (#1201): lowercase, two labels at least, never a wildcard, a scheme, a
    path, credentials or an IP literal; the optional ``:port`` is a number from 1 to 65535.
    """
    if not isinstance(entry, str) or not 4 <= len(entry) <= 259:
        return None
    host, separator, port = entry.partition(":")
    if separator and (not port.isdigit() or port.startswith("0") or not 1 <= int(port) <= 65535):
        return None
    labels = host.split(".")
    if (
        len(host) > 253
        or len(labels) < 2
        or any(not OUTBOUND_HOST_LABEL.fullmatch(part) for part in labels)
        or labels[-1].isdigit()
    ):
        return None
    return host, int(port) if separator else 443


def _validate_outbound_hosts(value):
    """runtime.outbound_hosts (#1201): the exact hosts the app calls through ``OutboundService``."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_MANY_OUTBOUND_HOSTS:
        _fail(f"runtime.outbound_hosts requires 1 to {MAX_MANY_OUTBOUND_HOSTS} hosts.")
    seen = set()
    for entry in value:
        found = outbound_host_port(entry)
        if found is None:
            _fail(
                "runtime.outbound_hosts requires exact DNS names (no scheme, path, wildcard or IP) "
                "with an optional port from 1 to 65535."
            )
        if found in seen:
            _fail("Duplicate host in runtime.outbound_hosts.")
        seen.add(found)


def _validate_named_entries(value, key, name_key, maximum, fields, required):
    """A list of objects named by a unique lowercase identifier, with optional texts."""
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        _fail(f"runtime.{key} requires 1 to {maximum} entries.")
    names = set()
    for entry in value:
        _object(entry, fields, required)
        name = entry[name_key]
        if not isinstance(name, str) or not INTEGRATION_NAME.fullmatch(name) or name in names:
            _fail(f"runtime.{key} requires unique {name_key} values of lowercase letters, digits and underscores.")
        names.add(name)
        if "label" in entry:
            _string(entry["label"], 150)
        if "help_text" in entry and (not isinstance(entry["help_text"], str) or len(entry["help_text"]) > 500):
            _fail(f"runtime.{key} help_text is a text of up to 500 characters.")
    return names


def _validate_connection_steps(r):
    """runtime.connection_steps (#1486): what who manages the apps does to connect it, in order.

    A step may point to one declared webhook (the page shows its address to copy) or to one secret
    of the organization (the page says whether it is set). Texts only: never an address or a value.
    """
    value = r["connection_steps"]
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_CONNECTION_STEPS:
        _fail(f"runtime.connection_steps requires 1 to {MAX_CONNECTION_STEPS} steps.")
    webhooks = {entry["code"] for entry in r.get("inbound_webhooks", ())}
    secrets = {
        entry["name"] for entry in r.get("secret_fields", ()) if entry.get("scope", "organization") == "organization"
    }
    pointed = set()
    for step in value:
        _object(step, ("title", "detail", "webhook", "secret"), ("title",))
        _string(step["title"], 150)
        if "detail" in step:
            _string(step["detail"], 300)
        if "webhook" in step and "secret" in step:
            _fail("A step of runtime.connection_steps points to a webhook or to a secret, not both.")
        for key, declared in (("webhook", webhooks), ("secret", secrets)):
            if key not in step:
                continue
            if not isinstance(step[key], str) or step[key] not in declared:
                _fail(f"runtime.connection_steps {key} is not declared by the app for the organization.")
            if (key, step[key]) in pointed:
                _fail(f"runtime.connection_steps repeats a {key}.")
            pointed.add((key, step[key]))


def _validate_integrations(m, r):
    """Hosts, secrets, inbound webhooks and public links of the app (#1200).

    The core floor (``APP_INTEGRATIONS_CORE_MINIMUM``) is written by ``package build`` into the
    built artifact, as for ``service_api``: a core that predates the keys refuses them as unknown
    runtime fields, and a checkout loads them on the core under development.
    """
    present = [key for key in INTEGRATION_KEYS if key in r]
    if not present:
        return
    if m["kind"] == BUNDLED_LIBRARY_KIND and any(key != "outbound_hosts" for key in present):
        # A library has no configuration screen nor activation of its own (#792).
        _fail("A first-party library has no secrets, inbound webhooks nor public links of its own.")
    if "outbound_hosts" in r:
        _validate_outbound_hosts(r["outbound_hosts"])
    if "secret_fields" in r:
        names = _validate_named_entries(
            r["secret_fields"],
            "secret_fields",
            "name",
            MAX_SECRET_FIELDS,
            ("name", "label", "help_text", "scope"),
            ("name", "label"),
        )
        if names & {field.get("name") for field in r["configuration_fields"] if isinstance(field, dict)}:
            _fail("A secret field cannot share its name with a configuration field.")
        # Who writes it (#1208): each organization (default) or the platform operator, for the
        # whole instance. Names stay unique across both scopes, so a name means one secret.
        if any(entry.get("scope", "organization") not in SECRET_SCOPES for entry in r["secret_fields"]):
            _fail('runtime.secret_fields scope is "organization" or "instance".')
    if "inbound_webhooks" in r:
        _validate_named_entries(
            r["inbound_webhooks"],
            "inbound_webhooks",
            "code",
            MAX_INBOUND_WEBHOOKS,
            ("code", "label"),
            ("code", "label"),
        )
    if "connection_steps" in r:
        _validate_connection_steps(r)
    if "public_links" in r:
        _validate_named_entries(
            r["public_links"],
            "public_links",
            "scope",
            MAX_PUBLIC_LINKS,
            ("scope", "label", "permanent", "query", "accepts_post", "failure_limit"),
            ("scope",),
        )
        for entry in r["public_links"]:
            if "permanent" in entry and type(entry["permanent"]) is not bool:
                _fail("runtime.public_links permanent is a boolean.")
            if "accepts_post" in entry and (
                type(entry["accepts_post"]) is not bool
                or (entry["accepts_post"] and entry.get("permanent") is not True)
            ):
                _fail("runtime.public_links accepts_post is a boolean, only on a permanent scope.")
            if "failure_limit" in entry and (
                type(entry["failure_limit"]) is not int
                or not 1 <= entry["failure_limit"] <= MAX_PUBLIC_LINK_FAILURES
                or entry.get("accepts_post") is not True
            ):
                _fail(
                    f"runtime.public_links failure_limit is 1 to {MAX_PUBLIC_LINK_FAILURES} refused answers an hour, "
                    "only with accepts_post."
                )
            if "query" in entry:
                query = entry["query"]
                if (
                    not isinstance(query, list)
                    or not 1 <= len(query) <= MAX_PUBLIC_LINK_QUERY
                    or len(set(map(str, query))) != len(query)
                    or not all(isinstance(name, str) and PUBLIC_LINK_QUERY_NAME.fullmatch(name) for name in query)
                ):
                    _fail(
                        f"runtime.public_links query lists 1 to {MAX_PUBLIC_LINK_QUERY} unique parameter names "
                        "of letters, digits and underscores."
                    )


def _validate_runtime(m, label, prefix, bundled):
    r = _object(
        m["runtime"],
        _runtime_fields(m, bundled),
        ("default_enabled", "configuration_fields", "navigation", "documentation_root"),
    )
    if type(r["default_enabled"]) is not bool:
        _fail("default_enabled must be boolean.")
    if m["kind"] == BUNDLED_LIBRARY_KIND and (r["default_enabled"] or r["configuration_fields"]):
        # A library has no activation of its own, so nothing to switch on nor configure (#792).
        _fail("A first-party library has no activation nor configuration of its own.")
    if "activation" in r and (r["activation"] not in ACTIVATION_MODES or m["kind"] == BUNDLED_LIBRARY_KIND):
        # "default_on" (#1327): the app comes on in every organization that never switched it,
        # and the administrator may turn it off. A library follows its dependents instead.
        _fail('runtime.activation is "manual" or "default_on", and only in a first-party app.')
    if m["kind"] == BUNDLED_LIBRARY_KIND and (
        r["navigation"] or any(r.get(key) for key in ("portal_urls", "portal_api_urls", "model_ui"))
    ):
        # A library provides tables, services and APIs to the apps built on it; the apps show the
        # screens (#1113). Its only screens are organization and platform settings.
        _fail("A first-party library has no menu entries, portal routes nor member screens.")
    for key in ("urls", "api_urls", "user_urls", "portal_urls", "portal_api_urls"):
        if r.get(key) is not None and (not isinstance(r[key], str) or not _owned_module(r[key], prefix)):
            _fail("Runtime module must belong to the application.")
    _path(r["documentation_root"])
    if not isinstance(r["configuration_fields"], list) or not isinstance(r["navigation"], list):
        _fail("Runtime fields and navigation require lists.")
    _validate_configuration_fields(m, r)
    _validate_navigation(m, r, label)
    if m["manifest_version"] == 2:
        _validate_presentation(m, r, label, prefix)
    if "instance_themes" in r:
        _validate_instance_themes(m, r["instance_themes"])
    if "landing_pages" in r:
        _validate_landing_pages(m, r["landing_pages"])
    if "document_templates" in r:
        _validate_document_templates(m, r["document_templates"])
    if "help" in r:
        _validate_help(m, r["help"], bundled)
    if "access_profiles" in r or "access_profile_contributions" in r:
        _validate_access_profiles(m, r, label)
    _validate_integrations(m, r)
    if "requirements" in r:
        problem = requirements.problem(r["requirements"], r.get("secret_fields", ()))
        if problem:
            _fail(problem)


def _validate_manifest(value):
    """The blocks run in the order they always did: it decides which error a manifest reports first."""
    m = _validate_header(value)
    if m["kind"] in APPLICATION_KINDS:
        label, prefix, bundled = validate_application_identity(m)
        _validate_runtime(m, label, prefix, bundled)
    else:
        validate_core_identity(m)
    validate_relations(m)
    validate_migrations(m)
    validate_core_sources(m)
    validate_lifecycle(m)
    validate_files(m)
    validate_python_dependencies(m)
    for optional in ("release_notes", "build"):
        if optional in m:
            _string(m[optional])
    return m


def validate_manifest(value):
    """Validate source or inventoried manifest; return canonical independent data."""
    try:
        return _validate_manifest(value)
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("Invalid manifest field type or value.") from exc


def load_manifest(path):
    path = Path(path)
    if path.stat().st_size > limits.MAX_METADATA_BYTES:
        _fail("Manifest is too large.")
    return validate_manifest(_json(path.read_bytes()))
