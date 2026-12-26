"""Code-owned extension contracts. Registration never queries the database or runs DDL."""

import re
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from .presentation import (
    AdministrationSpec,
    ModelUISpec,
    presentation_from_runtime,
    register_presentation,
    unregister_presentation,
)


@dataclass(frozen=True)
class ConfigField:
    name: str
    value_type: type
    default: object
    max_length: int = 200
    label: str | None = None
    help_text: str = ""
    section_id: str | None = None
    # "platform": only the platform administrator writes it, per organization (#702).
    managed_by: str = "organization"


@dataclass(frozen=True)
class MenuVariant:
    """How a menu entry looks to whoever passes ``capability`` and ``permission`` (#1483).

    An empty field keeps what the entry declares; ``order`` ``None`` too. The first variant that
    fits the person wins. It changes only the menu: the route still authorizes on the server.
    """

    capability: str = ""
    permission: str = ""
    label: str = ""
    url_name: str = ""
    subject: str = ""
    order: int | None = None


@dataclass(frozen=True)
class MenuEntry:
    label: str
    url_name: str
    table_key: str
    action: str = "read"
    # The icon of the entry in the menu (#842): a concept of skeleton.common.icons.CONCEPT_ICONS
    # or the path, inside the app, of a stroke icon it ships. Resolved by skeleton.system.app_icons.
    icon: str = ""
    icon_svg: str = ""
    # The subject the entry is grouped under in the organization's rail (#1276): a short label
    # shared by the apps of one domain ("Financeiro"), never a suite name. Empty: no subject.
    subject: str = ""
    # Position in the rail (#1483): entries by order, then by the order of the apps; a subject stands
    # where its first entry does. The default keeps the order of the apps.
    order: int = 100
    # Gates besides ``table_key``/``action`` (#1483): a capability and a ``<table_key>:<action>`` pair.
    # They only hide the entry from whom does not use the screen; they never grant or refuse access.
    capability: str = ""
    permission: str = ""
    variants: tuple[MenuVariant, ...] = ()


@dataclass(frozen=True)
class SecretField:
    """A secret written for the app (runtime.secret_fields, #1202) and read only by it.

    With ``scope="organization"`` (the default) each organization's administrator writes it and the
    value lives encrypted in ``sk_system.AppSecret``; with ``scope="instance"`` (#1208) the platform
    operator writes one value for the whole instance, in ``sk_system.InstanceAppSecret``. Only the
    app reads it, in a job, consumer or webhook verifier (``AppSecretService``).
    """

    name: str
    label: str
    help_text: str = ""
    scope: str = "organization"


@dataclass(frozen=True)
class InboundWebhookDeclaration:
    """A webhook a provider calls on the app (runtime.inbound_webhooks, #1203); its verifier is registered in code."""

    code: str
    label: str


@dataclass(frozen=True)
class ConnectionStep:
    """One step to connect the app to its provider (runtime.connection_steps, #1486), shown on its page.

    ``webhook`` is the code of the inbound webhook whose address the step shows; ``secret`` is the
    name of the organization's secret whose state the step tells (set or not, never the value).
    """

    title: str
    detail: str = ""
    webhook: str = ""
    secret: str = ""


@dataclass(frozen=True)
class InstanceRequirement:
    """What the app needs from the instance (runtime.requirements, #1546); the agent checks it before it starts.

    ``kind`` is ``setting`` (the catalog of the instance), ``environment`` (a variable of the app) or
    ``secret`` (one of its ``secret_fields`` of the instance); ``name`` never comes with a value.
    """

    kind: str
    name: str
    level: str
    reason: str


@dataclass(frozen=True)
class ServiceAPIDeclaration:
    """Module and class names an app publishes to other apps (runtime.service_api)."""

    module: str
    classes: tuple[str, ...]


@dataclass(frozen=True)
class AppDocumentTemplateDeclaration:
    """One document template the app ships (runtime.document_templates, #1189): its slug and directory."""

    slug: str
    path: str  # Absolute and resolved, inside the app root; never shown, logged or put in a URL.


@dataclass(frozen=True)
class AppThemeDeclaration:
    """One instance theme the app ships (runtime.instance_themes, #642): its slug and directory."""

    slug: str
    path: str  # Absolute and resolved, inside the app root; never shown, logged or put in a URL.


@dataclass(frozen=True)
class AppLandingDeclaration:
    """One landing page the app ships (runtime.landing_pages, #1471): its slug and directory."""

    slug: str
    path: str  # Absolute and resolved, inside the app root; never shown, logged or put in a URL.


@dataclass(frozen=True)
class ProfilePermission:
    """Table actions an access profile gives on one table of the declaring app (#1059)."""

    table_key: str
    actions: tuple[str, ...]


@dataclass(frozen=True)
class AccessProfile:
    """A role and group an app offers (runtime.access_profiles, #1059): table permissions only."""

    id: str
    label: str
    description: str = ""
    table_permissions: tuple[ProfilePermission, ...] = ()


@dataclass(frozen=True)
class ProfileContribution:
    """Table permissions of this app added to another app's profile (#1059); inert without it."""

    profile: str
    table_permissions: tuple[ProfilePermission, ...] = ()


def _profile_permissions(entries):
    return tuple(ProfilePermission(entry["table_key"], tuple(entry["actions"])) for entry in entries)


@dataclass(frozen=True)
class AppManifest:
    app_label: str
    label: str
    description: str
    dependencies: tuple[str, ...] = ()
    configuration_fields: tuple[ConfigField, ...] = ()
    navigation: tuple[MenuEntry, ...] = ()
    urls: str | None = None
    api_urls: str | None = None
    # Obsolete since #22: parsed only so upgrade_app_activation can preserve the old default.
    default_enabled: bool = True
    documentation_root: str | None = None
    app_id: str | None = None
    version: str = "0.1.0"
    package_name: str | None = None
    origin: str = "project-local"
    dependency_versions: tuple[tuple[str, str], ...] = ()
    canonical: dict | None = None
    administration: AdministrationSpec = AdministrationSpec()
    model_ui: tuple[ModelUISpec, ...] = ()
    service_api: ServiceAPIDeclaration | None = None
    # First-party app shipped inside the core wheel (#66) and its global user routes (/me/apps/<label>/).
    bundled: bool = False
    user_urls: str | None = None
    # First-party library (#792): no availability nor activation of its own; effective in an
    # organization while an effective app depends on it. Always bundled.
    library: bool = False
    # A first-party app that comes on in every organization that never switched it (#1327),
    # through skeleton.system.default_apps; the administrator may still turn it off.
    default_on: bool = False
    # The portal of external people (#533): /portal/<org>/apps/<label>/ and its API twin.
    portal_urls: str | None = None
    portal_api_urls: str | None = None
    # Instance themes shipped with the app (#642); read by skeleton.appearance.app_themes, never here.
    instance_themes: tuple[AppThemeDeclaration, ...] = ()
    # Landing pages shipped with the app (#1471); read by skeleton.appearance.landings, never here.
    landing_pages: tuple[AppLandingDeclaration, ...] = ()
    # Templates of printable documents shipped with the app (#1189); read by skeleton.documents.app_templates.
    document_templates: tuple[AppDocumentTemplateDeclaration, ...] = ()
    # The help articles directory of the app (#1278): absolute and resolved, inside the app root; read
    # by skeleton.system.help, never shown, logged or put in a URL.
    help_root: str | None = None
    # Access profiles the app offers and its permissions on other apps' profiles (#1059).
    access_profiles: tuple[AccessProfile, ...] = ()
    access_profile_contributions: tuple[ProfileContribution, ...] = ()
    # External integrations (#1200): the exact (host, port) pairs the app may call (#1201), the
    # secrets its administrator writes (#1202), the webhooks providers call (#1203) and the scopes
    # of its single-use public links (#1204).
    outbound_hosts: tuple[tuple[str, int], ...] = ()
    secret_fields: tuple[SecretField, ...] = ()
    inbound_webhooks: tuple[InboundWebhookDeclaration, ...] = ()
    public_links: tuple[str, ...] = ()
    # Of those, the permanent scopes and the query parameters each scope reads (#1404).
    permanent_public_links: frozenset[str] = frozenset()
    public_link_query: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Of the permanent scopes, those that take a POST and their refused answers an hour (#1453).
    posting_public_links: tuple[tuple[str, int], ...] = ()
    # What who manages the apps does to connect this one to its provider, in order (#1486).
    connection_steps: tuple[ConnectionStep, ...] = ()
    # What the instance must have for the app to work, the implied keyring included (#1546).
    requirements: tuple[InstanceRequirement, ...] = ()
    # Absolute and resolved package directory of the app; never shown, logged or put in a URL.
    root: str | None = None

    @classmethod
    def from_json(cls, path, *, app_config):
        """Load one canonical contract, resolving runtime modules relative to AppConfig."""
        from skeleton.system.packages import (
            BUNDLED_KINDS,
            BUNDLED_LIBRARY_KIND,
            BUNDLED_PACKAGE,
            PackageError,
            load_manifest,
        )
        from skeleton.system.packaging.manifest import outbound_host_port
        from skeleton.system.packaging.requirements import declared as declared_requirements

        contract = load_manifest(path)
        if contract["kind"] not in ("app", *BUNDLED_KINDS):
            raise PackageError("AppManifest requires an application contract.")
        bundled = contract["kind"] in BUNDLED_KINDS
        expected = contract["app_config"].rsplit(".", 1)[1]
        if app_config.label != contract["app_label"] or app_config.__class__.__name__ != expected:
            raise PackageError("AppConfig identity differs from its canonical manifest.")
        managed = f"applications.{contract['package_name']}"
        if bundled:
            _require_bundled(contract, app_config, path)
            managed = f"{BUNDLED_PACKAGE}.{contract['package_name']}"
        elif app_config.name.startswith(BUNDLED_PACKAGE + ".") or app_config.label.startswith("skeleton_"):
            raise PackageError("Only first-party manifests may live in the core contrib namespace.")
        if app_config.name.startswith("applications.") and app_config.name != managed:
            raise PackageError("Managed application package identity mismatch.")
        runtime = contract["runtime"]
        root = Path(app_config.path).resolve()
        documentation = (root / runtime["documentation_root"]).resolve()
        if not documentation.is_relative_to(root):
            raise PackageError("Application documentation escapes its root.")
        themes = []
        for entry in runtime.get("instance_themes", ()):
            directory = (root / entry["path"]).resolve()  # A symbolic link out of the root is refused.
            if not directory.is_relative_to(root):
                raise PackageError("Application instance theme escapes its root.")
            themes.append(AppThemeDeclaration(entry["slug"], str(directory)))
        landing_pages = []
        for entry in runtime.get("landing_pages", ()):
            directory = (root / entry["path"]).resolve()  # A symbolic link out of the root is refused.
            if not directory.is_relative_to(root):
                raise PackageError("Application landing page escapes its root.")
            landing_pages.append(AppLandingDeclaration(entry["slug"], str(directory)))
        document_templates = []
        for entry in runtime.get("document_templates", ()):
            directory = (root / entry["path"]).resolve()  # A symbolic link out of the root is refused.
            if not directory.is_relative_to(root):
                raise PackageError("Application document template escapes its root.")
            document_templates.append(AppDocumentTemplateDeclaration(entry["slug"], str(directory)))
        help_root = None
        if runtime.get("help") is not None:
            help_directory = (root / runtime["help"]["root"]).resolve()  # A symbolic link out of the root is refused.
            if not help_directory.is_relative_to(root):
                raise PackageError("Application help articles escape its root.")
            help_root = str(help_directory)

        def module(name):
            return app_config.name + name[len(managed) :] if name else None

        origin, default_enabled = ("bundled" if bundled else "project-local"), runtime["default_enabled"]
        from django.conf import settings

        inventory = getattr(settings, "SKELETON_DEPLOYMENT_STATE", None)
        for entry in () if bundled else getattr(inventory, "apps", ()):
            data = entry.get("manifest", {})
            if data.get("app_id") == contract["app_id"] and entry.get("state") in {"installed", "project-local"}:
                if data != contract or Path(entry["path"]).resolve() != root:
                    raise PackageError("Application contract differs from active deployment inventory.")
                origin = entry["state"]
                if origin == "installed" and entry.get("activation_policy") == "explicit":
                    default_enabled = False
        administration, model_ui = presentation_from_runtime(runtime)
        declared = runtime.get("service_api")
        service_api = (
            ServiceAPIDeclaration(module(declared["module"]), tuple(declared["classes"])) if declared else None
        )
        return cls(
            app_label=contract["app_label"],
            label=contract["name"],
            description=contract["description"],
            configuration_fields=tuple(
                ConfigField(
                    field["name"],
                    {"str": str, "int": int, "bool": bool}[field["type"]],
                    field["default"],
                    field.get("max_length", 200),
                    field.get("label"),
                    field.get("help_text", ""),
                    field.get("section_id"),
                    field.get("managed_by", "organization"),
                )
                for field in runtime["configuration_fields"]
            ),
            navigation=tuple(
                MenuEntry(
                    **{key: value for key, value in entry.items() if key != "variants"},
                    variants=tuple(MenuVariant(**variant) for variant in entry.get("variants", ())),
                )
                for entry in runtime["navigation"]
            ),
            urls=module(runtime.get("urls")),
            api_urls=module(runtime.get("api_urls")),
            default_enabled=default_enabled,
            documentation_root=str(documentation),
            app_id=contract["app_id"],
            version=contract["version"],
            package_name=contract["package_name"],
            origin=origin,
            dependency_versions=tuple(contract["dependencies"].items()),
            canonical=contract,
            administration=administration,
            model_ui=model_ui,
            service_api=service_api,
            bundled=bundled,
            library=contract["kind"] == BUNDLED_LIBRARY_KIND,
            default_on=bundled and runtime.get("activation") == "default_on",
            user_urls=module(runtime.get("user_urls")),
            portal_urls=module(runtime.get("portal_urls")),
            portal_api_urls=module(runtime.get("portal_api_urls")),
            instance_themes=tuple(themes),
            landing_pages=tuple(landing_pages),
            document_templates=tuple(document_templates),
            help_root=help_root,
            access_profiles=tuple(
                AccessProfile(
                    profile["id"],
                    profile["label"],
                    profile.get("description", ""),
                    _profile_permissions(profile["table_permissions"]),
                )
                for profile in runtime.get("access_profiles", ())
            ),
            access_profile_contributions=tuple(
                ProfileContribution(entry["profile"], _profile_permissions(entry["table_permissions"]))
                for entry in runtime.get("access_profile_contributions", ())
            ),
            outbound_hosts=tuple(outbound_host_port(entry) for entry in runtime.get("outbound_hosts", ())),
            secret_fields=tuple(
                SecretField(
                    entry["name"], entry["label"], entry.get("help_text", ""), entry.get("scope", "organization")
                )
                for entry in runtime.get("secret_fields", ())
            ),
            inbound_webhooks=tuple(
                InboundWebhookDeclaration(entry["code"], entry["label"])
                for entry in runtime.get("inbound_webhooks", ())
            ),
            public_links=tuple(entry["scope"] for entry in runtime.get("public_links", ())),
            permanent_public_links=frozenset(
                entry["scope"] for entry in runtime.get("public_links", ()) if entry.get("permanent") is True
            ),
            public_link_query=tuple(
                (entry["scope"], tuple(entry["query"]))
                for entry in runtime.get("public_links", ())
                if entry.get("query")
            ),
            posting_public_links=tuple(
                (entry["scope"], int(entry.get("failure_limit", 10)))
                for entry in runtime.get("public_links", ())
                if entry.get("permanent") is True and entry.get("accepts_post") is True
            ),
            connection_steps=tuple(
                ConnectionStep(step["title"], step.get("detail", ""), step.get("webhook", ""), step.get("secret", ""))
                for step in runtime.get("connection_steps", ())
            ),
            requirements=tuple(
                InstanceRequirement(entry["kind"], entry["setting"], entry["level"], entry["reason"])
                for entry in declared_requirements(contract)
            ),
            root=str(root),
        )


def core_package_root():
    import skeleton

    return Path(skeleton.__file__).resolve().parent


def _require_bundled(contract, app_config, path):
    """A first-party manifest is valid only inside the installed core, at the core's version."""
    from django.core.exceptions import ImproperlyConfigured

    from skeleton.system.packages import BUNDLED_PACKAGE, PackageError
    from skeleton.versioning import core_version, normalize_version

    root = core_package_root()
    if (
        app_config.name != f"{BUNDLED_PACKAGE}.{contract['package_name']}"
        or not Path(app_config.path).resolve().is_relative_to(root / "contrib")
        or not Path(path).resolve().is_relative_to(root / "contrib")
    ):
        raise PackageError("A first-party app must live inside the installed core package.")
    version = core_version()["version"]
    if version is None or normalize_version(contract["version"]) != version:
        # Same release train as the core: a stale manifest stops the startup.
        raise ImproperlyConfigured(f"{contract['app_label']} {contract['version']} differs from the core {version}.")


_manifests = {}
CORE_APP_LABELS = frozenset(
    {
        "sk_accounts",
        "sk_tenancy",
        "sk_access",
        "sk_system",
        "sk_audit",
        "sk_jobs",
        "sk_events",
        "sk_notifications",
        "sk_files",
        "sk_integrations",
        "sk_sequences",
        "sk_flows",
        "sk_comments",
        "sk_billing",
        "sk_appearance",
    }
)


def register_app(manifest):
    if not isinstance(manifest, AppManifest) or not re.fullmatch(r"[a-z][a-z0-9_]*", manifest.app_label):
        raise ValidationError("Application requires a stable app label.")
    if len(set(manifest.dependencies)) != len(manifest.dependencies) or manifest.app_label in manifest.dependencies:
        raise ValidationError("Application dependencies must be unique and nonrecursive.")
    _validate_service_declaration(manifest)
    names = [field.name for field in manifest.configuration_fields]
    if len(names) != len(set(names)):
        raise ValidationError("Duplicate application configuration field.")
    for field in manifest.configuration_fields:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", field.name) or field.value_type not in (str, bool, int):
            raise ValidationError("Application configuration supports named scalar fields only.")
        if any(part in field.name.lower() for part in ("secret", "password", "token", "private_key")):
            raise ValidationError("Application secrets belong in deployment configuration.")
        if field.name in {"enabled", "revision", "csrfmiddlewaretoken"}:
            raise ValidationError("Reserved application configuration control name.")
        if (
            type(field.default) is not field.value_type
            or type(field.max_length) is not int
            or not 1 <= field.max_length <= 10000
            or (isinstance(field.default, str) and len(field.default) > field.max_length)
        ):
            raise ValidationError("Invalid scalar configuration default/limit.")
    from skeleton.versioning import normalize_version

    try:
        normalize_version(manifest.version)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    identity = manifest.app_id or manifest.app_label
    for existing in _manifests.values():
        if existing.app_label != manifest.app_label and (
            (existing.app_id or existing.app_label) == identity
            or (manifest.package_name and existing.package_name == manifest.package_name)
        ):
            raise ValidationError("Duplicate application identity or package namespace.")
    if manifest.app_label in _manifests and _manifests[manifest.app_label] != manifest:
        raise ValidationError("Duplicate application manifest.")
    register_presentation(manifest)
    _manifests[manifest.app_label] = manifest
    return manifest


def _validate_service_declaration(manifest):
    declaration = manifest.service_api
    if declaration is None:
        return
    if not isinstance(declaration, ServiceAPIDeclaration) or not declaration.classes:
        raise ValidationError("runtime.service_api requires a module and at least one class.")
    if not re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+", declaration.module):
        raise ValidationError("runtime.service_api.module must be a dotted module path.")
    if len(set(declaration.classes)) != len(declaration.classes) or any(
        not isinstance(name, str) or not re.fullmatch(r"[A-Z][A-Za-z0-9_]{0,99}", name) for name in declaration.classes
    ):
        raise ValidationError("runtime.service_api.classes requires unique simple class names.")


def unregister_app(app_label):
    """Remove registry metadata only; never drops tables or tenant state."""
    _manifests.pop(app_label, None)
    unregister_presentation(app_label)


def get_app(app_label):
    manifest = _manifests[app_label]
    if manifest.dependency_versions:
        from dataclasses import replace

        by_id = {item.app_id or item.app_label: item.app_label for item in _manifests.values()}
        return replace(
            manifest, dependencies=tuple(by_id.get(identity, identity) for identity, _ in manifest.dependency_versions)
        )
    return manifest


def all_apps():
    return tuple(get_app(key) for key in sorted(_manifests))


def validate_configuration(manifest, values):
    if not isinstance(values, dict):
        raise ValidationError({"configuration": gettext("Use um objeto com os campos declarados.")})
    fields = {field.name: field for field in manifest.configuration_fields}
    if set(values) - fields.keys():
        raise ValidationError({"configuration": gettext("Campo de configuração desconhecido.")})
    result = {}
    for name, field in fields.items():
        value = values.get(name, field.default)
        if type(value) is not field.value_type or (isinstance(value, str) and len(value) > field.max_length):
            raise ValidationError({"configuration": gettext("Valor inválido para %(name)s.") % {"name": name}})
        result[name] = value
    return result


def dependency_problems():
    """Every dependency problem among registered apps, as one-line summaries."""
    from skeleton.system.dependencies import resolve_dependencies
    from skeleton.system.packages import PackageError

    problems = []
    canonical = [item.canonical for item in _manifests.values() if item.canonical is not None]
    if canonical:
        try:
            problems.extend(problem.summary for problem in resolve_dependencies(canonical).problems)
        except PackageError as exc:
            problems.append(f"invalid_manifest: {exc}")
    reported = set()

    def visit(label, stack):
        if label in stack:
            cycle = (*stack[stack.index(label) :], label)
            if frozenset(cycle) not in reported:
                reported.add(frozenset(cycle))
                problems.append("dependency_cycle: " + " -> ".join(cycle))
            return
        manifest = get_app(label)
        for dependency in manifest.dependencies:
            if dependency not in _manifests:
                if (label, dependency) not in reported:
                    reported.add((label, dependency))
                    problems.append(f"missing_dependency: {label} -> {dependency}")
                continue
            if manifest.library and not _manifests[dependency].library and (label, dependency) not in reported:
                # A library follows the apps that use it; an app it required would need its own activation (#792).
                reported.add((label, dependency))
                problems.append(f"library_dependency: {label} -> {dependency}")
            visit(dependency, (*stack, label))

    for manifest in all_apps():
        visit(manifest.app_label, ())
    return list(dict.fromkeys(problems))


def validate_dependencies():
    problems = dependency_problems()
    if problems:
        raise ValidationError(problems)


def required_labels(app_label):
    """Registered apps app_label transitively requires, dependency-first."""
    order, seen = [], {app_label}

    def visit(label):
        for dependency in get_app(label).dependencies if label in _manifests else ():
            if dependency not in seen:
                seen.add(dependency)
                visit(dependency)
                order.append(dependency)

    visit(app_label)
    return order


def dependent_labels(app_label):
    """Registered apps that transitively require app_label."""
    return [other for other in sorted(_manifests) if other != app_label and app_label in required_labels(other)]


def is_library(app_label):
    """Whether app_label is a registered first-party library (#792); an unknown label is not."""
    manifest = _manifests.get(app_label)
    return manifest is not None and manifest.library


def default_on_labels():
    """The first-party apps that come on by themselves in the organizations (#1327), sorted."""
    return tuple(sorted(label for label, manifest in _manifests.items() if manifest.default_on))


def library_labels():
    """Labels of the registered first-party libraries, sorted."""
    return tuple(sorted(label for label, manifest in _manifests.items() if manifest.library))


def require_not_library(app_label, *, field="app_label"):
    """Refuse a first-party library where only an app has a row of its own (#792).

    Availability, grants, limits, activation, configuration and bundles; ``code="library"``.
    """
    if is_library(app_label):
        message = gettext(
            "Uma biblioteca segue as apps que dependem dela; não tem disponibilidade nem ativação próprias."
        )
        raise ValidationError({field: ValidationError(message, code="library")})


def effective_map(open_gate):
    """Effective state of every registered app and library from the open gate of the apps (#792).

    ``open_gate`` maps each app label (libraries are ignored) to whether it is available,
    enabled and configured in the organization. An app is effective when its gate and those of
    the apps it requires are open; a library, while an effective app requires it.
    """
    result = {}
    for manifest in all_apps():
        if manifest.library:
            continue
        label = manifest.app_label
        result[label] = bool(open_gate.get(label)) and all(
            open_gate.get(dependency, False) for dependency in required_app_labels(label)
        )
    for label in library_labels():
        result[label] = any(result.get(dependent, False) for dependent in dependent_app_labels(label))
    return result


def required_app_labels(app_label):
    """required_labels without the libraries: the dependencies with an availability and an activation."""
    return [label for label in required_labels(app_label) if not is_library(label)]


def dependent_app_labels(app_label):
    """dependent_labels without the libraries: the apps whose activation can make app_label effective."""
    return [label for label in dependent_labels(app_label) if not is_library(label)]


def validate_documentation(manifest):
    """spec.md and adr.md always; docs/service-api.md once the app declares runtime.service_api."""
    from .packages import DOCUMENT_HEADINGS, SERVICE_API_DOCUMENT, SERVICE_API_HEADINGS

    if not manifest.documentation_root:
        raise ValidationError("Application requires a documentation root.")
    root = Path(manifest.documentation_root)
    requirements = dict(DOCUMENT_HEADINGS)
    if getattr(manifest, "service_api", None) is not None:
        requirements[SERVICE_API_DOCUMENT] = SERVICE_API_HEADINGS
    for filename, headings in requirements.items():
        path = root / filename
        if not path.is_file():
            raise ValidationError(f"Application requires {filename}.")
        text = path.read_text(encoding="utf-8")
        if any(heading not in text for heading in headings):
            raise ValidationError(f"Application {filename} is missing required sections.")


def registered_app_of_module(module):
    """The label of the registered app (with a manifest) that contains ``module``, or None."""
    from django.apps import apps

    config = apps.get_containing_app_config(module)
    return config.label if config is not None and config.label in _manifests else None


@dataclass(frozen=True)
class SuiteManifest:
    """A suite installed as one unit (#1149), read from the deployment inventory once per process.

    Members are ``app_id`` values in the order of the suite manifest: ``required`` are always
    installed with the suite, ``optional`` only those chosen at installation. ``icon`` is the
    geometry the agent rebuilt from the signed package (never the original file) and
    ``documentation_root`` the directory declared inside the package, never a path of this host.
    """

    suite_id: str
    name: str
    description: str
    version: str
    publisher: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    configuration_fields: tuple[ConfigField, ...] = ()
    documentation_root: str = ""
    icon: str | None = None
    origin: str = "installed"

    @property
    def members(self):
        return (*self.required, *self.optional)

    @classmethod
    def from_inventory(cls, suite_id, record):
        """The suite of one record of the ``suites`` section, already checked by the startup."""
        from skeleton.system.packaging.errors import PackageError
        from skeleton.system.packaging.manifest import _validate_configuration_fields

        configuration = list(record.get("configuration") or [])
        try:
            _validate_configuration_fields(
                {"manifest_version": 2, "compatibility": record.get("compatibility") or {"skeleton": ">=0"}},
                {"configuration_fields": configuration},
            )
        except (PackageError, KeyError, TypeError, ValueError) as exc:
            raise ValidationError("Invalid suite configuration in the deployment inventory.") from exc
        members = record["members"]
        return cls(
            suite_id=suite_id,
            name=record.get("name") or suite_id,
            description=record.get("description", ""),
            version=record["version"],
            publisher=record.get("publisher", ""),
            required=tuple(members["required"]),
            optional=tuple(members["optional"]),
            configuration_fields=tuple(
                ConfigField(
                    field["name"],
                    {"str": str, "int": int, "bool": bool}[field["type"]],
                    field["default"],
                    field.get("max_length", 200),
                    field.get("label"),
                    field.get("help_text", ""),
                    None,
                    field.get("managed_by", "organization"),
                )
                for field in configuration
            ),
            documentation_root=record.get("documentation_root", ""),
            icon=_suite_icon(record.get("icon")),
            origin=record.get("origin", "installed"),
        )


_suites = {}


def _suite_icon(markup):
    """The suite icon of the inventory rebuilt again by the core (#1141), safe to draw, or None.

    The agent stores only rebuilt geometry; the core never trusts that text as HTML: it is parsed
    and rebuilt by the same stroke-icon rules, and anything else is dropped (no icon).
    """
    from django.utils.safestring import mark_safe

    from skeleton.common.stroke_icons import StrokeIconError, stroke_icon_markup

    if not isinstance(markup, str) or not markup:
        return None
    document = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{markup}</svg>'
    try:
        return mark_safe(stroke_icon_markup(document.encode("utf-8")))  # noqa: S308 - rebuilt geometry.
    except StrokeIconError:
        return None


def register_suite(suite):
    """Register one installed suite; a different suite under the same id is refused."""
    if not isinstance(suite, SuiteManifest) or not re.fullmatch(r"[a-z][a-z0-9._-]{1,99}", suite.suite_id):
        raise ValidationError("Suite requires a stable suite id.")
    if not suite.required or len(set(suite.members)) != len(suite.members):
        raise ValidationError("Suite members must be unique, with at least one required member.")
    if suite.suite_id in suite.members:
        raise ValidationError("A suite id cannot be the app_id of one of its members.")
    if suite.suite_id in _suites and _suites[suite.suite_id] != suite:
        raise ValidationError("Duplicate suite manifest.")
    owners = {member: other.suite_id for other in _suites.values() for member in other.members}
    if any(owners.get(member, suite.suite_id) != suite.suite_id for member in suite.members):
        raise ValidationError("An app belongs to one suite only.")
    _suites[suite.suite_id] = suite
    return suite


def unregister_suite(suite_id):
    """Remove registry metadata only; the members stay registered as apps."""
    _suites.pop(suite_id, None)


def load_suites(inventory, development=None):
    """Register the suites of the deployment inventory (``DeploymentInventory.suites``).

    ``development`` holds the suites of the checkouts of ``SKELETON_DEV_APPS`` (#1192), records of
    the same shape read from their ``suite.json``; one of them never replaces an installed suite.
    """
    installed = getattr(inventory, "suites", None) or {}
    for suite_id, record in sorted(installed.items()):
        register_suite(SuiteManifest.from_inventory(suite_id, record))
    for suite_id, record in sorted((development or {}).items()):
        if suite_id in installed:
            from django.core.exceptions import ImproperlyConfigured

            raise ImproperlyConfigured(
                f"SKELETON_DEV_APPS: a suíte {suite_id} já está instalada; remova-a do inventário para desenvolvê-la."
            )
        register_suite(SuiteManifest.from_inventory(suite_id, record))


def get_suite(suite_id):
    return _suites[suite_id]


def all_suites():
    return tuple(_suites[key] for key in sorted(_suites))


def suite_of(app_label):
    """The installed suite of a registered app, or None for a standalone app (or one not registered)."""
    manifest = _manifests.get(app_label)
    if manifest is None:
        return None
    identity = manifest.app_id or manifest.app_label
    return next((suite for suite in _suites.values() if identity in suite.members), None)


def suite_member_labels(suite):
    """``app_id -> app_label`` of the members of ``suite`` that are registered, in manifest order."""
    labels = {item.app_id or item.app_label: item.app_label for item in _manifests.values()}
    return {member: labels[member] for member in suite.members if member in labels}
