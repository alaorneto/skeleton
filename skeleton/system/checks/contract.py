"""Record contract checks of the TableSpecs and models (E001–E013, E017, E020, E031, E042, E044) and identifier length (E033)."""

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Warning, register
from django.db import models

from skeleton.common.migration_operations import SENSITIVE

from ..app_registry import CORE_APP_LABELS, all_apps, dependency_problems, validate_documentation
from ..presentation import navigation_configuration_warnings, validate_presentation
from ..registry import all_specs


@register()
def record_contract_checks(app_configs=None, **kwargs):
    from skeleton.common.models import OperationalRecord, SystemRecord

    registry = kwargs.get("apps_registry", apps)
    specs = {spec.model._meta.label_lower: spec for spec in all_specs()}
    manifests = tuple(all_apps())
    own_labels = CORE_APP_LABELS | {manifest.app_label for manifest in manifests}
    errors = []
    for model in registry.get_models():
        if model._meta.proxy:
            continue
        if model._meta.app_label not in own_labels and not issubclass(model, SystemRecord | OperationalRecord):
            continue
        spec = specs.get(model._meta.label_lower)
        errors.extend(_identity_errors(model, spec))
        if spec is None:
            continue
        fields = {field.name: field for field in model._meta.concrete_fields}
        errors.extend(_field_errors(model, spec, fields.keys()))
        errors.extend(_access_errors(model, spec))
        errors.extend(_relation_errors(model))
        errors.extend(_sensitive_errors(model, spec, fields))
        errors.extend(_search_errors(model, spec, fields))
    errors.extend(_application_errors(manifests))
    errors.extend(_middleware_errors(list(settings.MIDDLEWARE), getattr(settings, "SKELETON_SETUP_MODE", False)))
    errors.extend(_transaction_errors(settings.DATABASES))
    return errors


def _identity_errors(model, spec):
    from skeleton.common.models import OperationalRecord, OrganizationRecord, SystemRecord

    errors = []
    if (
        not issubclass(model, SystemRecord | OperationalRecord)
        or not isinstance(model._meta.pk, models.UUIDField)
        or model._meta.pk.name != "sysid"
    ):
        errors.append(
            Error(
                f"{model._meta.label}: own models require SystemRecord and UUID sysid PK.",
                hint="Derive the model from SystemRecord, OrganizationRecord, SecuredRecord or "
                "OperationalRecord (skeleton.common.models) and do not declare another primary key. See "
                "docs/checks.md.",
                id="skeleton.E001",
            )
        )
    if (
        issubclass(model, SystemRecord)
        and not issubclass(model, OrganizationRecord)
        and "organization" in {field.name for field in model._meta.fields}
    ):
        # The name turns on tenant filtering in querysets and tenant DDL in migrations.
        errors.append(
            Error(
                f"{model._meta.label}: a SystemRecord cannot declare a field named organization; "
                "use another name such as granted_organization.",
                id="skeleton.E017",
            )
        )
    if spec is None:
        errors.append(
            Error(
                f"{model._meta.label}: missing TableSpec.",
                hint="Register a TableSpec for the model in the app's AppConfig.ready() with "
                "skeleton.system.registry.register(). See docs/extending.md and docs/checks.md.",
                id="skeleton.E002",
            )
        )
    return errors


def _field_errors(model, spec, concrete):
    from skeleton.common.models import ACCESS_FIELD_NAMES, SYSTEM_FIELD_NAMES

    errors = []
    system_fields = {*SYSTEM_FIELD_NAMES, *ACCESS_FIELD_NAMES, "organization"}
    if (
        set(spec.read_fields) | set(spec.write_fields) | set(spec.sensitive_fields)
    ) - concrete or "__all__" in spec.read_fields + spec.write_fields:
        errors.append(
            Error(
                f"{model._meta.label}: field allowlists require concrete model fields.",
                hint="List only concrete field names of this model in read_fields, write_fields and "
                'sensitive_fields; "__all__" and related paths are not accepted. See docs/checks.md.',
                id="skeleton.E003",
            )
        )
    if set(spec.write_fields) & system_fields:
        errors.append(
            Error(
                f"{model._meta.label}: system/access fields are not externally writable.",
                hint="Remove sysid, organization, created_*/updated_*/deleted_*, revision, owner, visibility "
                "and owning_group from write_fields; access fields change only through the manage_access "
                "service. See docs/checks.md.",
                id="skeleton.E004",
            )
        )
    return errors


def _access_errors(model, spec):
    from skeleton.common.models import OperationalRecord, SecuredRecord

    errors = []
    if spec.expose_api and not issubclass(model, SecuredRecord):
        errors.append(
            Error(
                f"{model._meta.label}: generic API requires SecuredRecord.",
                hint="Set expose_api=False in the TableSpec, or derive the model from SecuredRecord if it is "
                "organization business data. See docs/checks.md.",
                id="skeleton.E005",
            )
        )
    if issubclass(model, OperationalRecord) and (spec.expose_api or spec.write_fields):
        errors.append(
            Error(
                f"{model._meta.label}: operational tables are pipeline state; never exposed or externally writable.",
                id="skeleton.E020",
            )
        )
    if getattr(spec, "admin_reads", True) is False and (
        not spec.expose_api or not issubclass(model, SecuredRecord) or getattr(spec, "access_parent", None)
    ):
        errors.append(
            Error(
                f"{model._meta.label}: admin_reads=False is only for an exposed SecuredRecord container.",
                hint="Set admin_reads=False only on an exposed SecuredRecord (a container); derived tables "
                "inherit the restriction from their anchor. See docs/access-control.md and docs/checks.md.",
                id="skeleton.E058",
            )
        )
    if getattr(spec, "access_parent", None):
        from skeleton.access.derivation import access_parent_problems

        for problem in access_parent_problems(model, spec):
            errors.append(
                Error(
                    problem,
                    hint="A derived table is an unexposed OrganizationRecord whose access_parent names a "
                    "non-null PROTECT foreign key, listed in immutable_fields, to a table of the same app that "
                    "is an exposed SecuredRecord or another derived table, with no cycle and at most 3 hops. "
                    "See docs/access-control.md and docs/checks.md.",
                    id="skeleton.E042",
                )
            )
    return errors


def _relation_errors(model):
    from skeleton.common.models import OrganizationRecord

    errors = []
    if issubclass(model, OrganizationRecord) and model._meta.get_field("organization").null:
        errors.append(
            Error(
                f"{model._meta.label}: tenant is mandatory.",
                hint="Do not override the organization field of OrganizationRecord with null=True. See "
                "docs/data-model.md and docs/checks.md.",
                id="skeleton.E006",
            )
        )
    for field in model._meta.local_many_to_many:
        if field.remote_field.through._meta.auto_created:
            errors.append(
                Error(
                    f"{model._meta.label}.{field.name}: own relations require explicit UUID through models.",
                    hint="Replace the implicit ManyToManyField with an explicit link model derived from "
                    "OrganizationRecord, with two PROTECT foreign keys. See docs/checks.md.",
                    id="skeleton.E007",
                )
            )
    return errors


def _sensitive_errors(model, spec, fields_by_name):
    errors = []
    for name in sorted(SENSITIVE):
        field = fields_by_name.get(name)
        if field is not None and not field.is_relation and name not in spec.sensitive_fields:
            errors.append(
                Error(
                    f"{model._meta.label}.{name}: missing sensitive declaration.",
                    hint="Add the field to TableSpec.sensitive_fields and install the record infrastructure again "
                    "in a new migration with the updated frozen specification. See docs/checks.md.",
                    id="skeleton.E008",
                )
            )
    return errors


def _search_errors(model, spec, fields):
    from skeleton.common.models import SecuredRecord

    errors = []
    for name in getattr(spec, "search_fields", ()) or ():
        field = fields.get(name)
        if (
            field is None
            or name not in spec.read_fields
            or name in spec.sensitive_fields
            or not isinstance(field, models.CharField | models.TextField)
        ):
            errors.append(
                Error(
                    f"{model._meta.label}.{name}: search_fields must be readable, non-sensitive text fields.",
                    id="skeleton.E031",
                )
            )
    policy = getattr(spec, "global_search", None)
    if policy is not None:
        from ..registry import GlobalSearchPolicy
        from ..search import title_field

        if (
            not isinstance(policy, GlobalSearchPolicy)
            or type(policy.order) is not int
            or not 0 <= policy.order <= 9999
            or not spec.expose_api
            or not issubclass(model, SecuredRecord)
            or not spec.search_fields
            or title_field(spec) is None
        ):
            errors.append(
                Error(
                    f"{model._meta.label}: global_search requires an exposed SecuredRecord with search_fields, "
                    "a readable title field and a GlobalSearchPolicy with order from 0 to 9999.",
                    hint="Set expose_api=True and search_fields, keep a readable title field (model_ui "
                    "list.title_field, or title, name or code in read_fields) and use "
                    "GlobalSearchPolicy(order=...). See docs/checks.md.",
                    id="skeleton.E044",
                )
            )
    return errors


def _application_errors(manifests):
    from django.core.exceptions import ValidationError

    errors = []
    for problem in dependency_problems():
        errors.append(Error(f"Application dependency problem: {problem}.", id="skeleton.E011"))
    for manifest in manifests:
        try:
            validate_documentation(manifest)
        except ValidationError as exc:
            errors.append(
                Error(
                    f"{manifest.app_label}: missing application spec/ADR/service API contract "
                    f"({'; '.join(exc.messages)}).",
                    id="skeleton.E012",
                )
            )
        try:
            validate_presentation(manifest)
        except ValidationError as exc:
            errors.append(Error(f"{manifest.app_label}: {'; '.join(exc.messages)}", id="skeleton.E013"))
        for message in navigation_configuration_warnings(manifest):
            errors.append(
                Warning(
                    message,
                    hint="Keep runtime.navigation for routine pages only; declare configuration screens in "
                    "runtime.administration.screens and link from routine pages with an explicit 'Configurar ...' "
                    "link (icon 'configuration'). See docs/extending.md and docs/checks.md.",
                    id="skeleton.W059",
                )
            )
    return errors


def _middleware_errors(middleware, setup):
    errors = []
    tenant = "skeleton.tenancy.middleware.TenantContextMiddleware"
    auth = "django.contrib.auth.middleware.AuthenticationMiddleware"
    account = "allauth.account.middleware.AccountMiddleware"
    messages = "django.contrib.messages.middleware.MessageMiddleware"
    token = "skeleton.integrations.tokens.middleware.ApiTokenMiddleware"  # noqa: S105 - middleware import path, not a secret
    mfa = "skeleton.accounts.mfa_middleware.MFAEnrollmentMiddleware"
    if not setup and (
        tenant not in middleware
        or any(item not in middleware or middleware.index(item) > middleware.index(tenant) for item in (auth, messages))
        or (account in middleware and middleware.index(account) < middleware.index(tenant))
        # Bearer tokens (#46) replace request.user after authentication and before the tenant context.
        or (token in middleware and not middleware.index(auth) < middleware.index(token) < middleware.index(tenant))
        # The MFA enrolment gate (#740) reads the organization of the validated context.
        or mfa not in middleware
        or middleware.index(mfa) < middleware.index(tenant)
    ):
        errors.append(
            Error(
                "Tenant middleware must follow authentication/messages and precede allauth and the MFA gate.",
                hint="In MIDDLEWARE, keep the order: AuthenticationMiddleware, MessageMiddleware, "
                "ApiTokenMiddleware (if present), TenantContextMiddleware, "
                "then allauth AccountMiddleware and, after the tenant, MFAEnrollmentMiddleware. "
                "Use the list in skeleton/conf/base.py. See docs/checks.md.",
                id="skeleton.E009",
            )
        )
    return errors


def _transaction_errors(databases):
    errors = []
    if any(db.get("ATOMIC_REQUESTS") for db in databases.values()):
        errors.append(
            Error(
                "ATOMIC_REQUESTS must be False; tenant middleware owns transactions.",
                hint="Remove ATOMIC_REQUESTS from every DATABASES entry; TenantContextMiddleware opens the "
                "request transaction. See docs/architecture.md and docs/checks.md.",
                id="skeleton.E010",
            )
        )
    return errors


@register()
def infrastructure_identifier_checks(app_configs=None, **kwargs):
    """skeleton.E033: no infrastructure identifier above PostgreSQL's 63 bytes (#238)."""
    from skeleton.common.migration_operations import MAX_IDENTIFIER_BYTES, oversized_identifiers
    from skeleton.common.models import OperationalRecord, SystemRecord

    errors = []
    for model in kwargs.get("apps_registry", apps).get_models():
        if model._meta.proxy or not issubclass(model, SystemRecord | OperationalRecord):
            continue
        for name, size in oversized_identifiers(model):
            errors.append(
                Error(
                    f"{model._meta.label}: infrastructure identifier {name} has {size} bytes; PostgreSQL "
                    f"truncates above {MAX_IDENTIFIER_BYTES}.",
                    hint="Shorten db_table or the db_column of the foreign key. See docs/checks.md.",
                    id="skeleton.E033",
                )
            )
    return errors
