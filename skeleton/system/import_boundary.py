"""Static import boundary between apps (docs/service-api.md, "Publicar só por ela").

An app may import from another app only the ``service_api`` module that app declares, and only
when the manifest lists that app in ``dependencies``. From the core it may import only the public
surfaces of the specification (and ``skeleton.testing`` only inside test modules). The analysis
parses source with ``ast``; it never imports app code, so the system check (E019/W019) and
``package doctor`` share it. It also resolves module-level aliases + attribute access, forbids
``from skeleton... import *``, catches keyword/chained ``get_model``/``get_app_config`` lookups,
anchors ``migrations/`` and ``management/commands/`` to the app root and refuses symlinked sources.
Dynamic imports by string (``importlib``, ``__import__``) remain a code-review concern.
"""

import ast
import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

# Public core surfaces an app may import (docs/service-api.md, "Superfícies públicas do núcleo").
PUBLIC_CORE_PACKAGES = ("skeleton.service_api",)
TESTING_CORE_PACKAGE = "skeleton.testing"
# The closed list of public names of each public core module (#300). None marks a module the
# specification publishes as a set of builders (schema, flow steps): any public name of it.
PUBLIC_CORE_NAMES: dict[str, frozenset[str] | None] = {
    "skeleton.common.models": frozenset({"SystemRecord", "OrganizationRecord", "SecuredRecord", "SealableMixin"}),
    # Sealed records (#527): the digest of the app's own parts and the in-process sealing of its models.
    "skeleton.common.sealing": frozenset({"canonical_bytes", "digest"}),
    # Money as integers of the minor unit (#541): shared by the billing and by apps that handle money.
    "skeleton.common.money": frozenset(
        {"CURRENCY_EXPONENTS", "exponent", "format_amount", "parse", "percent", "scale", "validate_currency"}
    ),
    # The IANA time zones read once per process (#1167): never ``available_timezones()`` per request.
    "skeleton.common.timezones": frozenset({"is_time_zone", "time_zone_choices", "time_zones"}),
    # Formatted text (#824): the closed Markdown dialect, rendered as escaped HTML by the server.
    "skeleton.common.markdown": frozenset(
        {
            "FEATURES",
            "MAX_SOURCE_LENGTH",
            "Heading",
            "MarkdownError",
            "MarkdownTooLong",
            "headings",
            "render_html",
            "to_plain_text",
            "validate_features",
        }
    ),
    "skeleton.records.sealing": frozenset({"seal_record", "seal_payload", "verify_seal"}),
    "skeleton.common.migration_operations": frozenset(
        {"InstallRecordInfrastructure", "InstallSearchIndex", "InstallSearchFragmentIndex", "UpgradeRecordGuards"}
    ),
    "skeleton.system.app_registry": frozenset({"AppManifest", "register_app"}),
    # Help (#1278): the articles apps declare (runtime.help) and the one help center of the instance.
    "skeleton.system.help": frozenset(
        {
            "HelpArticle",
            "HelpCategory",
            "HelpCatalog",
            "HelpCenter",
            "effective_help_catalog",
            "help_catalog",
            "person_help_catalog",
            "register_help_center",
        }
    ),
    "skeleton.system.registry": frozenset(
        {
            "TableSpec",
            "register",
            "AttachmentPolicy",
            "CommentPolicy",
            "DocumentPolicy",
            "GlobalSearchPolicy",
            "SealPolicy",
        }
    ),
    "skeleton.system.record_operations": frozenset({"RecordOperations", "register_record_operations"}),
    # The condition an organization custom screen may require (#1058) and the handler of a custom
    # screen, the platform's included (#1285): registration in AppConfig.ready().
    "skeleton.system.administration": frozenset({"register_admin_handler", "register_admin_requirement"}),
    # Widgets of the organization dashboard (#620): registration in AppConfig.ready().
    "skeleton.system.dashboard_widgets": frozenset(
        {"DashboardWidget", "HomeHeading", "register_dashboard_widget", "register_home_heading"}
    ),
    # Providers (#1245) and context signals (#1382) of the global search: registered in AppConfig.ready().
    "skeleton.system.search_providers": frozenset(
        {
            "HitBadge",
            "ProviderHit",
            "ProviderResults",
            "SearchProvider",
            "SearchSignal",
            "Signal",
            "register_search_provider",
            "register_search_signal",
        }
    ),
    # Whether an app's menu entries appear to a person (#1078): registration in AppConfig.ready().
    "skeleton.system.navigation_visibility": frozenset({"register_navigation_visibility"}),
    # The number of pending work beside a menu entry (#1483), also registered in AppConfig.ready().
    "skeleton.system.navigation_counts": frozenset({"register_navigation_count"}),
    # Interface slots (#1051): declare a slot of the app, contribute to another app's slot by name.
    "skeleton.system.slots": frozenset(
        {"Highlight", "Notice", "Slot", "SlotContribution", "SlotItem", "contribute", "declare_slot"}
    ),
    # Organization setup wizard steps (#1106): registration in AppConfig.ready().
    "skeleton.system.setup_wizard": frozenset({"SetupStep", "register_setup_step"}),
    "skeleton.access.policies": frozenset(
        {"authorized_queryset", "require_record_action", "require_parent_action", "has_table_permission"}
    ),
    # Derived tables (#561): whether a table is authorized directly or through its access_parent.
    "skeleton.access.derivation": frozenset({"is_authorizable", "is_derived"}),
    # command_context (#576): only in the app's management commands (COMMAND_ONLY_NAMES).
    "skeleton.tenancy.context": frozenset({"current_context", "command_context"}),
    # The page and the API view of the app's portal (#533, #1424), as docs/portal.md tells the apps.
    "skeleton.web.views": frozenset({"portal_page", "tenant_page"}),
    # The form widget of formatted text (#825), with the Markdown editor.
    "skeleton.web.markdown_widget": frozenset({"MarkdownTextarea"}),
    # Form controls of the interface (#944, #1107): radio cards, secrets, long lists, conditional fields, money, missing prerequisite.
    "skeleton.web.form_widgets": frozenset(
        {
            "ChoiceCards",
            "LiveChoiceField",
            "LiveMultipleChoiceField",
            "LiveSearch",
            "LiveSearchMultiple",
            "MissingPrerequisite",
            "MoneyField",
            "MoneyInput",
            "SearchSelect",
            "SearchSelectMultiple",
            "SecretInput",
            "require_prerequisite",
            "show_when",
        }
    ),
    # The answer of a live search route (#1348): the options a field searches on the server.
    "skeleton.web.live_search": frozenset({"LiveOption", "TERM_MAX_LENGTH", "live_search_response"}),
    # States and markers of an app in the visual vocabulary (#833): registration in AppConfig.ready().
    "skeleton.web.vocabulary": frozenset({"register_marker", "register_status"}),
    # The confirmation step of an irreversible action (#769): the same page and authorization as the core.
    "skeleton.web.confirm": frozenset({"Confirmation", "confirmation_step"}),
    # The notice with "Desfazer" after a reversible action (#1260).
    "skeleton.web.undo": frozenset({"undo_message"}),
    # The day timeline of the design library (#1279), built by the app's view for components/day-timeline.html (#1314).
    "skeleton.web.day_timeline": frozenset({"Block", "Resource", "day_timeline"}),
    # The QR code of a link as inline SVG (#1410); templates use {% qr_code %} of skeleton_qr.
    "skeleton.web.qr": frozenset({"qr_svg"}),
    # Interface slots drawn on the app's own screens (#1052), for a view that needs them in Python.
    "skeleton.web.slots": frozenset({"render_slot_html", "resolve_slot"}),
    # Deferred regions (#1162): the answer of a region's route, alone or inside the shell.
    "skeleton.web.fragments": frozenset(
        {"render_fragment", "is_fragment_request", "operation_status_response", "deferred_region_html"}
    ),
    # Organization setup wizard frame context helper for app step views (#1106).
    "skeleton.web.setup_wizard": frozenset({"setup_step_context"}),
    # Metrics of an app in the management figures of the instance (#710).
    "skeleton.service_api.insights": frozenset({"register_instance_metric"}),
    # External integrations of apps (#1200): the services, their DTOs and the registrations in ready();
    # never the transport seam of the outbound HTTP (tests replace it through skeleton.testing.outbound).
    "skeleton.service_api.outbound": frozenset({"OutboundService", "OutboundResponse", "ClientCertificate"}),
    "skeleton.service_api.app_secrets": frozenset({"AppSecretField", "AppSecretService", "SealedSecret"}),
    "skeleton.service_api.inbound_webhooks": frozenset(
        {
            "InboundDeliveryData",
            "InboundEvent",
            "InboundRejected",
            "InboundRequest",
            "InboundWebhookService",
            "register_inbound_webhook",
        }
    ),
    "skeleton.service_api.public_links": frozenset(
        {
            "IssuedLink",
            "PublicLinkDocument",
            "PublicLinkPage",
            "PublicLinkService",
            "PublicLinkVisit",
            "register_public_link",
        }
    ),
    "skeleton.service_api.mail": frozenset({"MailReceipt", "MailService"}),
    # A read kept for the time of one request (#1222).
    "skeleton.service_api.text_search": frozenset(
        {
            "TEXT_SEARCH_CORE_MINIMUM",
            "Match",
            "TextQuery",
            "fold",
            "match_text",
            "parse_query",
            "search_queryset",
            "stem",
            "trigrams",
        }
    ),
    "skeleton.service_api.memo": frozenset({"REQUEST_MEMO_CORE_MINIMUM", "request_memo"}),
    "skeleton.api.views": frozenset({"PortalAPI", "TenantAPI", "request_fields"}),
    # Operation and schema builders for the ``openapi`` attribute of an app's API views (#178).
    "skeleton.api.openapi": None,
    # Registration in AppConfig.ready() (#84): the documented way to declare types of an app.
    "skeleton.jobs.registry": frozenset({"JobType", "register_job_type"}),
    "skeleton.jobs.periodic": frozenset({"register_periodic"}),
    "skeleton.events.registry": frozenset({"EventType", "register_event_type", "register_consumer"}),
    "skeleton.notifications.registry": frozenset(
        {"NotificationField", "NotificationType", "register_notification_type"}
    ),
    "skeleton.sequences.registry": frozenset({"SequenceSpec", "register_sequence"}),
    # Flow declarations (docs/flows.md): specification builders and register_flow*.
    "skeleton.flows.registry": None,
    "skeleton.integrations.tokens.scopes": frozenset({"register_token_scope"}),
    "skeleton.tenancy.aggregate": frozenset({"aggregate_route", "for_each_organization", "user_context"}),
    # Transitional until ApplicationService (#105) replaces them.
    "skeleton.system.applications": frozenset({"application_state", "require_application_enabled"}),
}
PUBLIC_CORE_MODULES = frozenset(PUBLIC_CORE_NAMES)
# Public names an app may import only from ``management/commands/`` (#576): a service, view, job
# or consumer never opens a system context. The runtime refuses it inside any context as well.
COMMAND_ONLY_NAMES = frozenset({"skeleton.tenancy.context.command_context"})
COMMAND_DIRECTORY = ("management", "commands")
# Every importable directory is analysed (#300): only caches and dot-directories are not.
SKIPPED_DIRECTORIES = frozenset({"__pycache__"})
MAX_SOURCE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Provider:
    """Another app as seen by the analysis: its package names, declared service module and identity."""

    identity: str
    packages: tuple[str, ...]
    service_modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Violation:
    """``code`` is ``internal_import``, ``undeclared_dependency``, ``core_import``,
    ``command_only_import``, ``testing_import``, ``wildcard_import``, ``symlink_source``
    or ``unreadable_source``."""

    code: str
    path: str
    line: int
    module: str
    message: str
    provider: str | None = None

    @property
    def is_error(self) -> bool:
        return self.code != "core_import"


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def _module_name(relative: Path, package: str) -> tuple[str, bool]:
    """Dotted module of a source file and whether it is a package ``__init__``."""
    parts = list(relative.with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts.pop()
    return ".".join([package, *parts]), is_package


def _resolve_relative(node: ast.ImportFrom, module: str, is_package: bool) -> str | None:
    base = module.split(".") if is_package else module.split(".")[:-1]
    if node.level - 1 >= len(base):
        return None  # Beyond the top-level package: Python refuses it too.
    anchor = base[: len(base) - (node.level - 1)]
    return ".".join([*anchor, *([node.module] if node.module else [])]) or None


def imported_modules(tree: ast.AST, module: str, *, is_package: bool = False) -> Iterator[tuple[int, str, str]]:
    """(line, module, candidate submodule) for every import; relative imports resolved against module.

    ``from a.b import c`` yields ``("a.b", "a.b.c")`` because ``c`` may be a submodule; ``import a.b``
    yields ``("a.b", "a.b")``.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, alias.name
        elif isinstance(node, ast.ImportFrom):
            target = node.module if node.level == 0 else _resolve_relative(node, module, is_package)
            if target is None:
                continue
            for alias in node.names:
                yield node.lineno, target, target if alias.name == "*" else f"{target}.{alias.name}"


def _is_public_core(module: str, candidate: str, *, allow_testing: bool = False) -> bool:
    packages = (*PUBLIC_CORE_PACKAGES, TESTING_CORE_PACKAGE) if allow_testing else PUBLIC_CORE_PACKAGES
    for name in (candidate, module):
        if name in PUBLIC_CORE_MODULES or any(_within(name, package) for package in packages):
            return True
    return False


def _core_label_arg(node: ast.Call) -> str | None:
    """Return a literal ``sk_*`` app label passed positionally or via ``app_label=...``."""
    candidate = None
    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        candidate = node.args[0].value
    else:
        for keyword in node.keywords:
            if (
                keyword.arg == "app_label"
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ):
                candidate = keyword.value.value
                break
    if candidate is not None and candidate.split(".")[0].startswith("sk_"):
        return candidate
    return None


def core_model_lookups(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """(line, label) of every ``get_model`` / ``get_app_config`` call targeting a literal core label (#300, #893)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("get_model", "get_app_config"):
                label = _core_label_arg(node)
                if label is not None:
                    yield node.lineno, label


def wildcard_core_imports(tree: ast.AST, module: str, *, is_package: bool = False) -> Iterator[tuple[int, str]]:
    """(line, target) for every ``from skeleton... import *`` (#893)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            target = node.module if node.level == 0 else _resolve_relative(node, module, is_package)
            if target is not None and _within(target, "skeleton"):
                yield node.lineno, target


def _attribute_chain(node: ast.Attribute) -> tuple[str, list[str]] | None:
    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.reverse()
    return current.id, parts


def imported_attribute_references(
    tree: ast.AST, module: str, *, is_package: bool = False
) -> Iterator[tuple[int, str, str]]:
    """Resolve module-level import aliases followed by attribute access (e.g. ``ctx.system_context``) (#893)."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    aliases[alias.name.split(".", 1)[0]] = alias.name.split(".", 1)[0]
        elif isinstance(node, ast.ImportFrom):
            target = node.module if node.level == 0 else _resolve_relative(node, module, is_package)
            if target is None or target in PUBLIC_CORE_MODULES:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                if _within(target, "skeleton.service_api") and alias.name[:1].isupper():
                    continue
                bound = alias.asname or alias.name
                aliases[bound] = f"{target}.{alias.name}"
    if not aliases:
        return

    # Visit only outermost attribute chains so ``a.b.c`` is resolved once from its root name.
    inner_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
            inner_nodes.add(id(node.value))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or id(node) in inner_nodes:
            continue
        chain = _attribute_chain(node)
        if chain is None:
            continue
        root_name, attrs = chain
        base = aliases.get(root_name)
        if base is None:
            continue
        # Walk prefixes: stop at the first concrete public module and inspect its next attribute as symbol.
        current = base
        resolved = False
        for index, attr in enumerate(attrs):
            if current in PUBLIC_CORE_MODULES:
                yield node.lineno, current, f"{current}.{attr}"
                resolved = True
                break
            nxt = f"{current}.{attr}"
            if nxt in PUBLIC_CORE_MODULES:
                if index + 1 < len(attrs):
                    yield node.lineno, nxt, f"{nxt}.{attrs[index + 1]}"
                else:
                    yield node.lineno, current, nxt
                resolved = True
                break
            current = nxt
        if not resolved and _within(base, "skeleton"):
            parent = ".".join([base, *attrs[:-1]])
            yield node.lineno, parent, current


def _core_name_violation(
    module: str, candidate: str, *, allow_testing: bool = False
) -> tuple[str, str, Provider | None] | None:
    """The name rules of a core import (#300, #893): testing boundary, private names and closed list."""
    if not allow_testing and (_within(module, TESTING_CORE_PACKAGE) or _within(candidate, TESTING_CORE_PACKAGE)):
        return (
            "testing_import",
            f"{candidate} belongs to skeleton.testing; import it only inside tests/ or testing/ of the app.",
            None,
        )
    name = candidate[len(module) + 1 :] if candidate.startswith(module + ".") else ""
    if any(part.startswith("_") and not part.startswith("__") for part in candidate.split(".")):
        return ("core_import", f"{candidate} is private to the core; private names are not a contract.", None)
    if _is_public_core(module, candidate, allow_testing=allow_testing):
        allowed = PUBLIC_CORE_NAMES.get(module)
        if allowed is not None and name and name not in allowed:
            return (
                "core_import",
                f"{name} is not a public name of {module}; apps may import only {sorted(allowed)}.",
                None,
            )
        return None
    return (
        "core_import",
        f"{module} is not a public core surface for apps; use skeleton.service_api or the listed surfaces.",
        None,
    )


def classify_import(
    module: str,
    candidate: str,
    *,
    own_packages: Iterable[str],
    providers: Iterable[Provider],
    dependencies: Iterable[str],
    allow_testing: bool = False,
) -> tuple[str, str, Provider | None] | None:
    """(code, message, provider) when one import crosses the boundary, else None."""
    own = tuple(own_packages)
    providers = tuple(providers)
    packages = [package for provider in providers for package in provider.packages]
    if module == "applications" or any(
        _within(candidate, package) and not _within(module, package) for package in packages
    ):
        module = candidate  # from applications import tasks / from examples import notes
    if any(_within(module, package) for package in own):
        return None
    # Providers first (#300): a first-party app under skeleton.contrib follows the app rules.
    for provider in providers:
        if not any(_within(module, package) for package in provider.packages):
            continue
        allowed = any(_within(name, service) for service in provider.service_modules for name in (candidate, module))
        if not allowed:
            return (
                "internal_import",
                f"{module} is internal to {provider.identity}; import only its declared service_api.",
                provider,
            )
        if provider.identity not in set(dependencies):
            return (
                "undeclared_dependency",
                f"{module} belongs to {provider.identity}, which the manifest does not declare in dependencies.",
                provider,
            )
        return None
    parts = module.split(".")
    if parts[:2] == ["skeleton", "contrib"] and len(parts) > 2:
        # A first-party app this analysis does not know (package doctor): only its service_api.
        package = ".".join(parts[:3])
        if not any(_within(name, package + ".service_api") for name in (candidate, module)):
            return (
                "internal_import",
                f"{module} is internal to {package}; import only its service_api.",
                Provider(identity=package, packages=(package,), service_modules=(package + ".service_api",)),
            )
        return None
    if _within(module, "skeleton"):
        return _core_name_violation(module, candidate, allow_testing=allow_testing)
    if parts[0] == "applications" and len(parts) > 1:
        # An app this analysis does not know (package doctor without inventory): the conventional
        # applications.<package>.service_api is the only module it could publish.
        package = ".".join(parts[:2])
        if not any(_within(name, package + ".service_api") for name in (candidate, module)):
            return (
                "internal_import",
                f"{module} is internal to {package}; import only its service_api.",
                Provider(identity=package, packages=(package,), service_modules=(package + ".service_api",)),
            )
    return None


def in_management_command(relative: Path) -> bool:
    """Whether ``relative`` is directly under the app root's ``management/commands/`` (#893)."""
    return relative.parts[:2] == COMMAND_DIRECTORY and len(relative.parts) >= 3


def in_migrations(relative: Path) -> bool:
    """Whether ``relative`` is directly under the app root's ``migrations/`` (#893)."""
    return len(relative.parts) >= 2 and relative.parts[0] == "migrations"


def in_test_code(relative: Path) -> bool:
    """Whether ``relative`` is a test module of the app (``tests/``, ``testing/``, ``testing.py`` or ``test_*.py``)."""
    return (
        relative.parts[0] in ("tests", "testing")
        or relative.parts == ("testing.py",)
        or relative.name.startswith("test_")
    )


def iter_sources(root: Path) -> Iterator[Path]:
    """Python sources of an app root in a stable order, without following links."""
    for current, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if name not in SKIPPED_DIRECTORIES and not name.startswith(".") and not (Path(current) / name).is_symlink()
        )
        for name in sorted(filenames):
            path = Path(current) / name
            if name.endswith(".py") and not path.is_symlink():
                yield path


def _iter_symlinks(root: Path) -> Iterator[Path]:
    """Python files or directories under ``root`` that are symlinks (forbidden in apps, #893)."""
    for current, directories, filenames in os.walk(root, followlinks=False):
        kept = []
        for name in sorted(directories):
            if name in SKIPPED_DIRECTORIES or name.startswith("."):
                continue
            path = Path(current) / name
            if path.is_symlink():
                yield path
            else:
                kept.append(name)
        directories[:] = kept
        for name in sorted(filenames):
            path = Path(current) / name
            if name.endswith(".py") and path.is_symlink():
                yield path


def scan_application(
    root: Path | str,
    *,
    package: str,
    aliases: Iterable[str] = (),
    providers: Iterable[Provider],
    dependencies: Iterable[str],
) -> list[Violation]:
    """Every boundary violation in the sources under root, whose import name is package.

    aliases are other names of the same package (``applications.<package_name>`` for an app
    loaded from another location). Unparsable files and symlinks are reported, never skipped silently.
    """
    root = Path(root).resolve()
    own = (package, *aliases)
    provider_list = [item for item in providers if not any(_within(name, p) for name in item.packages for p in own)]
    declared = tuple(dependencies)
    violations: list[Violation] = []
    for link in _iter_symlinks(root):
        display = link.relative_to(root).as_posix()
        violations.append(
            Violation("symlink_source", display, 0, "", "Symbolic links are forbidden inside app packages.")
        )
    for path in iter_sources(root):
        relative = path.relative_to(root)
        display = relative.as_posix()
        try:
            if path.stat().st_size > MAX_SOURCE_BYTES:
                raise ValueError("source too large")
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=display)
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError) as exc:
            violations.append(
                Violation("unreadable_source", display, 0, "", f"Source cannot be analysed ({type(exc).__name__}).")
            )
            continue
        module, is_package = _module_name(relative, package)
        allow_testing = in_test_code(relative)
        for line, target in wildcard_core_imports(tree, module, is_package=is_package):
            violations.append(
                Violation(
                    "wildcard_import",
                    display,
                    line,
                    target,
                    f"Wildcard import from {target} is forbidden; import explicit public names.",
                )
            )
        seen_checks: set[tuple[int, str, str]] = set()
        refs = [
            *imported_modules(tree, module, is_package=is_package),
            *imported_attribute_references(tree, module, is_package=is_package),
        ]
        for line, imported, candidate in refs:
            key = (line, imported, candidate)
            if key in seen_checks:
                continue
            seen_checks.add(key)
            result = classify_import(
                imported,
                candidate,
                own_packages=own,
                providers=provider_list,
                dependencies=declared,
                allow_testing=allow_testing,
            )
            if result is not None:
                code, message, provider = result
                violations.append(
                    Violation(code, display, line, imported, message, provider.identity if provider else None)
                )
            elif candidate in COMMAND_ONLY_NAMES and not in_management_command(relative):
                violations.append(
                    Violation(
                        "command_only_import",
                        display,
                        line,
                        imported,
                        f"{candidate} opens a system context: import it only in management/commands/ of the app.",
                    )
                )
        if not in_migrations(relative):  # Historical models are mandatory only in root migrations/.
            for line, label in core_model_lookups(tree):
                violations.append(
                    Violation(
                        "core_import",
                        display,
                        line,
                        f"get_model({label!r})",
                        "apps.get_model/get_app_config reaches a core model; use skeleton.service_api instead.",
                    )
                )
    return violations


def providers_from_manifests(manifests: Mapping[str, Mapping[str, object]]) -> list[Provider]:
    """Providers from canonical app manifests (app_id -> manifest), as package doctor sees them."""
    result = []
    for identity, manifest in sorted(manifests.items()):
        package = manifest.get("package_name")
        if not isinstance(package, str):
            continue
        runtime = manifest.get("runtime")
        declared = runtime.get("service_api") if isinstance(runtime, Mapping) else None
        service = declared.get("module") if isinstance(declared, Mapping) else None
        result.append(
            Provider(
                identity=identity,
                packages=(f"applications.{package}",),
                service_modules=(service,) if isinstance(service, str) else (),
            )
        )
    return result
