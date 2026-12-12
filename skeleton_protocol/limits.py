"""Limits, reserved names and fixed formats of package artifacts.

The MAX_* limits are read as attributes of this module at call time, so a test (or an operator
hook) that changes one changes every consumer."""

import re

MAX_ARCHIVE_BYTES = 512 * 1024 * 1024


MAX_FILE_BYTES = 256 * 1024 * 1024


MAX_TOTAL_BYTES = 1024 * 1024 * 1024


MAX_MEMBERS = 4096


MAX_WHEELHOUSE_MEMBERS = 65536


# Members of one wheel (#255): third-party wheels are larger than an app artifact.
MAX_WHEEL_MEMBERS = 32768


MAX_METADATA_BYTES = 2 * 1024 * 1024


# Expanded bytes per compressed byte of one member. 256 (#1182): shared libraries padded with
# zeros, like one of Pillow's, pass 200; the byte and member caps above still bound the total.
MAX_EXPANSION_RATIO = 256


# First-party apps distributed inside the core wheel (#66): kind, package and label namespace.
BUNDLED_KIND = "bundled_app"


# A first-party library (#792): resources other apps use, never an app of its own. It has no
# availability nor activation; it is effective in an organization while an app that depends on it is.
BUNDLED_LIBRARY_KIND = "bundled_library"


BUNDLED_KINDS = (BUNDLED_KIND, BUNDLED_LIBRARY_KIND)


BUNDLED_PACKAGE = "skeleton.contrib"


BUNDLED_LABEL_PREFIX = "skeleton_"


RESERVED_NAMES = frozenset(
    {"skeleton", "config", "applications", "examples", "django", "deployment_agent", "site", "os", "sys"}
)


RESERVED_LAUNCHERS = {
    "gunicorn": "gunicorn",
    "uvicorn": "uvicorn",
    "django-admin": "django",
    "celery": "celery",
    "skeleton-core": "django-skeleton",
}


INTERPRETER_LAUNCHER = re.compile(r"(?:pythonw?|pypy|pip|easy_install)(?:\d+(?:\.\d+)*)?(?:[-_].*)?\Z")


IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*\Z")


STABLE_ID = re.compile(r"[a-z][a-z0-9._-]{1,127}\Z")


SHA256 = re.compile(r"[a-f0-9]{64}\Z")


SERVICE_CLASS = re.compile(r"[A-Z][A-Za-z0-9_]{0,99}\Z")


MAX_SERVICE_CLASSES = 32


# Manifest fields unknown to an older core raise the floor of compatibility.skeleton. Every published core
# (0.1.0 on, #569) understands the fields below, so their floor is 0.0.0; a field of a later release gets
# the version that publishes it.
# runtime.service_api (docs/service-api.md).
SERVICE_API_CORE_MINIMUM = "0.0.0"
# runtime.portal_urls and runtime.portal_api_urls (docs/portal.md, #533): the portal of external people.
PORTAL_CORE_MINIMUM = "0.0.0"
# runtime.instance_themes (docs/appearance.md, #642): themes of the instance shipped with the app.
INSTANCE_THEMES_CORE_MINIMUM = "0.3.0"
# ``managed_by: "platform"`` in configuration fields (docs/managed-settings.md, #702).
PLATFORM_MANAGED_CONFIG_CORE_MINIMUM = "0.6.0"
# ``icon`` and ``icon_svg`` in navigation entries (docs/extending.md, #842): the icon of the entry.
NAVIGATION_ICON_CORE_MINIMUM = "0.10.0"
# ``require`` on organization custom screens (docs/application-admin-ui-plan.md, #1058): a condition
# of the app that opens the screen read-only.
ADMIN_REQUIREMENT_CORE_MINIMUM = "0.15.0"
# ``routes``, ``capability`` and ``permission`` on organization custom screens (#1103): keep the
# screen and its sub-routes inside the settings area with its own visibility gate.
ADMIN_SCREEN_SETTINGS_CORE_MINIMUM = "0.18.0"
# runtime.access_profiles and runtime.access_profile_contributions (docs/access-control.md, #1059):
# the roles and groups an app offers, reconciled in each organization where it is effective.
ACCESS_PROFILES_CORE_MINIMUM = "0.15.0"
# ``deferred`` on dashboard widgets and slot contributions (docs/extending.md, #1166): registered in
# code, so checks E045 and E056 ask for this floor in compatibility.skeleton when an app sets it.
DEFERRED_PANELS_CORE_MINIMUM = "0.21.0"
# runtime.document_templates (docs/documents.md, #1189): templates of printable documents shipped
# with the app, offered to the organizations where it is effective.
DOCUMENT_TEMPLATES_CORE_MINIMUM = "0.22.0"
# The external integrations of apps (docs/service-api.md, #1200): runtime.outbound_hosts (#1201),
# runtime.secret_fields (#1202), runtime.inbound_webhooks (#1203) and runtime.public_links (#1204).
APP_INTEGRATIONS_CORE_MINIMUM = "0.22.0"
# ``"scope": "instance"`` in runtime.secret_fields (#1208): a secret of the whole instance, written
# by the platform operator; ``package build`` writes this floor when an app declares one.
INSTANCE_SECRETS_CORE_MINIMUM = "0.23.0"
# Who writes a secret of runtime.secret_fields: each organization (the default) or the platform.
SECRET_SCOPES = ("organization", "instance")
MAX_OUTBOUND_HOSTS = 16
MAX_SECRET_FIELDS = 16
MAX_INBOUND_WEBHOOKS = 8
MAX_PUBLIC_LINKS = 16
# One DNS label of an outbound host: lowercase letters, digits and inner hyphens.
OUTBOUND_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
# Names of secrets, codes of inbound webhooks and scopes of public links: lowercase identifiers.
INTEGRATION_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
MAX_ACCESS_PROFILES = 32
MAX_PROFILE_PERMISSIONS = 64
# ``<app_label>.<name>``; at most 64 characters, the length of a role or group code.
ACCESS_PROFILE_ID = re.compile(r"(?=.{3,64}\Z)[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\Z")
# Table actions a profile may give: the actions of a table permission, never a capability.
PROFILE_ACTIONS = ("read", "create", "update", "delete", "restore", "manage_access", "audit")
CONFIGURATION_OWNERS = ("organization", "platform")
MAX_INSTANCE_THEMES = 4
INSTANCE_THEME_SLUG = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
# Directories with a role in the build: a theme never lives inside one of them.
INSTANCE_THEME_RESERVED_DIRECTORIES = ("migrations", "templates", "static", "docs", "wheels")
MAX_DOCUMENT_TEMPLATES = 8
DOCUMENT_TEMPLATE_SLUG = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")


SERVICE_API_DOCUMENT = "service-api.md"


SERVICE_API_HEADINGS = ("## Serviços", "## DTOs", "## Histórico de versões")


# v1 entries lack dependency ranges; the verified artifact manifest stays authoritative. v3 adds
# the publisher's suites (#1088): an index is v3 only when it declares one, so agents that read
# only v1 and v2 keep reading every index without suites.
# v4 (#1148): a suite is a component of its own, with the artifact, digest and signature of its
# .sksuite and the digest of each member pinned; v3 suites (no artifact) stay readable.
CATALOG_VERSIONS = (1, 2, 3, 4)
SUITES_CATALOG_VERSION = 3
SUITE_COMPONENTS_CATALOG_VERSION = 4
MAX_SUITES = 256
MAX_SUITE_MEMBERS = 64
# The suite manifest (#1147): its own format counter and kind. An app manifest that declares
# ``suite``, and every suite, require a core that knows suites as entities.
SUITE_KIND = "suite"
SUITE_MANIFEST_VERSIONS = (1,)
SUITES_CORE_MINIMUM = "0.21.0"
MAX_SUITE_CONFIGURATION_FIELDS = 64


BUILD_EXCLUDED_DIRECTORIES = frozenset(
    {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache", "build", "dist", ".venv"}
)


DOCUMENT_HEADINGS = {
    "spec.md": ("## Contract", "## Acceptance"),
    "adr.md": ("## Context", "## Decision", "## Consequences"),
}


SUGGESTIBLE_PROBLEM_CODES = ("missing_dependency", "incompatible_dependency_version")


# Release packages (#492): one signed .skapp per core release, with the core package, the locked
# dependency wheels of each target and the deployment agent wheel. Its own format counter.
RELEASE_KIND = "release"


RELEASE_FORMATS = (1,)


AGENT_DISTRIBUTION = "skeleton-deployment-agent"
# The agent's own signed package (#1153): its version, the protocol it runs and per-target locks.
AGENT_KIND = "agent"
AGENT_FORMATS = (1,)
# The publisher's agent index (#1153), a signed document of its own beside the core index: an
# agent that predates it never reads it, so the core index keeps its formats.
AGENT_INDEX_VERSIONS = (1,)
AGENT_INDEX_ASSET = "skeleton-agent-index.json"
AGENT_TAG_PREFIX = "agent-v"
# The protocol library (#1152): a second wheel of the core package, bundled inside the agent wheel.
PROTOCOL_DISTRIBUTION = "skeleton-protocol"


TARGET_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}\Z")


TARGET_ENVIRONMENT_KEYS = ("implementation_name", "python_version", "platform_machine", "sys_platform")


MAX_RELEASE_TARGETS = 16
