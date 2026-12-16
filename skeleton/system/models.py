import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.common.crypto import EncryptedTextField
from skeleton.common.models import OperationalRecord, OrganizationRecord, SystemRecord


class TableDefinition(SystemRecord):
    invalidates_access_memo = True  # Decides access: a write stops the request's access memo (#1168).
    database_alias = models.CharField(max_length=64)
    schema_name = models.CharField(max_length=64)
    db_table = models.CharField(max_length=128)
    model_label = models.CharField(max_length=128, null=True, blank=True)  # noqa: DJ001 - semântica NULL já persistida; mudar exige migration
    label = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    origin = models.CharField(max_length=24)
    scope = models.CharField(max_length=24)
    base_class = models.CharField(max_length=128, blank=True)
    uuid_managed = models.BooleanField(default=False)
    soft_delete = models.BooleanField(default=False)
    audit_mode = models.CharField(max_length=32, default="none")
    api_exposed = models.BooleanField(default=False)
    available = models.BooleanField(default=True)

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("database_alias", "schema_name", "db_table"), name="sk_system_table_physical_unique"
            )
        ]

    def __str__(self):
        return self.label


class FieldDefinition(SystemRecord):
    table = models.ForeignKey(TableDefinition, on_delete=models.PROTECT, related_name="fields")
    name = models.CharField(max_length=128)
    column = models.CharField(max_length=128)
    label = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    type_name = models.CharField(max_length=128)
    nullable = models.BooleanField(default=False)
    primary_key = models.BooleanField(default=False)
    relation_target = models.CharField(max_length=128, null=True, blank=True)  # noqa: DJ001 - semântica NULL já persistida; mudar exige migration
    sensitive = models.BooleanField(default=False)
    available = models.BooleanField(default=True)

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("table", "column"), name="sk_system_field_column_unique")
        ]


class AppInstallation(OrganizationRecord):
    app_label = models.CharField(max_length=100)
    enabled = models.BooleanField(default=False)  # Closed by default (#283).
    configuration = models.JSONField(default=dict, blank=True)
    immutable_fields = ("app_label",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("organization", "app_label"), name="sk_system_appinstallation_unique"),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        from .app_registry import get_app, validate_configuration

        try:
            manifest = get_app(self.app_label)
        except KeyError:
            loaded = getattr(self, "_loaded_values", {})
            retained = ComponentInstallation.objects.filter(app_label=self.app_label, state="schema_retained").exists()
            if (
                retained
                and not self._state.adding
                and not self.enabled
                and self.configuration == loaded.get("configuration")
            ):
                # Retention can disable existing state, never edit or reactivate it.
                return
            raise ValidationError({"app_label": gettext("Aplicativo não instalado.")}) from None
        self.configuration = validate_configuration(manifest, self.configuration)


class SuiteConfiguration(OrganizationRecord):
    """The configuration of an installed suite in one organization (#1141).

    Separate from each member's ``AppInstallation``: fields declared in ``configuration`` of the
    suite manifest, read by the members through ``SuiteService.configuration``. Without a row the
    declared defaults apply. Written only by ``skeleton.system.suites.configure_suite_settings``
    (``apps.manage``, CAS) and by the platform's locks ``suite.<suite_id>.<field>``.
    """

    suite_id = models.CharField(max_length=100)
    configuration = models.JSONField(default=dict, blank=True)
    immutable_fields = ("suite_id",)

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(fields=("organization", "suite_id"), name="sk_system_suiteconfiguration_unique"),
        ]


APP_SECRET_KEYS = "APP_SECRET_ENCRYPTION_KEYS"  # noqa: S105 - the name of a keyring setting


class AppSecret(OrganizationRecord):
    """A secret one organization keeps for an app (#1202): a provider token, a signing secret.

    The app declares it in ``runtime.secret_fields``; the organization administrator writes it on the
    app's configuration screen and never sees it again. ``value`` is encrypted with
    ``APP_SECRET_ENCRYPTION_KEYS`` and redacted from the audit, which records only that the row
    changed; only the owning app reads it, in a job or consumer (``AppSecretService``). Written
    only by ``skeleton.system.app_secrets``.
    """

    app_label = models.CharField(max_length=100)
    name = models.CharField(max_length=40)
    value = EncryptedTextField(keyring=APP_SECRET_KEYS, blank=True, default="")
    immutable_fields = ("app_label", "name")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "app_label", "name"),
                condition=models.Q(deleted_at__isnull=True),
                name="sk_system_appsecret_unique",
                violation_error_code="unique",
            ),
        ]

    def __str__(self):
        return f"{self.app_label}.{self.name}"


class InstanceAppSecret(SystemRecord):
    """A secret of the whole instance an app declares with ``"scope": "instance"`` (#1208).

    The signing secret of a provider app shared by every organization, such as the app secret of a
    messaging platform. No organization owns it: the platform operator writes it on the app's
    platform page and never sees it again. ``value`` is encrypted with ``APP_SECRET_ENCRYPTION_KEYS``
    and redacted from the audit; only the owning app reads it (``AppSecretService``). Written only
    by ``skeleton.system.app_secrets.write_instance_secrets``.
    """

    app_label = models.CharField(max_length=100)
    name = models.CharField(max_length=40)
    value = EncryptedTextField(keyring=APP_SECRET_KEYS, blank=True, default="")
    immutable_fields = ("app_label", "name")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("app_label", "name"),
                condition=models.Q(deleted_at__isnull=True),
                name="sk_system_instanceappsecret_unique",
                violation_error_code="unique",
            ),
        ]

    def __str__(self):
        return f"{self.app_label}.{self.name}"


class ComponentInstallation(SystemRecord):
    """Global deployment state; unrelated to an organization's activation."""

    component_id = models.CharField(max_length=100, unique=True)
    kind = models.CharField(
        max_length=8,
        choices=(("core", "Core"), ("app", "App"), ("bundled", "First-party"), ("suite", gettext_lazy("Suíte"))),
    )
    app_label = models.CharField(max_length=100, blank=True)
    # The installed suite an app belongs to (#1149): its suite_id, the stable id of the suite row.
    suite_id = models.CharField(max_length=100, blank=True, default="")
    package_name = models.CharField(max_length=200, blank=True)
    version = models.CharField(max_length=64)
    digest = models.CharField(max_length=64, blank=True)
    publisher = models.CharField(max_length=100, blank=True)
    generation = models.PositiveBigIntegerField(default=0)
    state = models.CharField(
        max_length=24,
        choices=(
            ("installed", gettext_lazy("Instalado")),
            ("project-local", gettext_lazy("Local")),
            ("bundled", "First-party"),
            ("schema_retained", gettext_lazy("Dados preservados")),
            # A suite no longer in the inventory (#1149); its members follow their own state.
            ("removed", gettext_lazy("Removida")),
        ),
    )
    inventory_reference = models.CharField(max_length=200, blank=True)
    immutable_fields = ("component_id", "kind", "app_label", "package_name")

    def __str__(self):
        return f"{self.component_id} {self.version}"


class DeploymentOperation(SystemRecord):
    """Approval and journal mirror; result retains submission identity until ACK."""

    operation = models.CharField(
        max_length=16,
        choices=(
            ("install", gettext_lazy("Instalação")),
            ("update", gettext_lazy("Atualização")),
            ("uninstall", gettext_lazy("Desinstalação")),
            ("reinstall", gettext_lazy("Reinstalação")),
            ("core_update", gettext_lazy("Atualização do núcleo")),
        ),
    )
    state = models.CharField(max_length=24, default="preview")
    stage = models.CharField(max_length=64, default="preview")
    expected_generation = models.PositiveBigIntegerField()
    plan_digest = models.CharField(max_length=64)
    plan = models.JSONField(default=dict)
    result = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    immutable_fields = ("operation", "expected_generation", "plan_digest", "plan")

    def __str__(self):
        return f"{self.operation}: {self.state}"


class AppAvailability(SystemRecord):
    """Platform gate: whether an installed app may be used by every organization or only by grants."""

    class Mode(models.TextChoices):
        ALL = "all", gettext_lazy("Todas as organizações")
        SELECTED = "selected", gettext_lazy("Organizações selecionadas")

    app_label = models.CharField(max_length=100, unique=True)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.SELECTED)
    # "" marks a row written before #22 that upgrade_app_activation has not processed yet;
    # "pending" is mid-upgrade and "done" is final. New code always writes "done".
    upgrade_state = models.CharField(max_length=24, blank=True, default="")
    # What the app adds to each organization limit where it is effective (#696): {"members": 2}.
    # A commercial decision of this instance, never of the manifest; written by set_app_limits.
    limits = models.JSONField(default=dict, blank=True)
    immutable_fields = ("app_label",)
    UPGRADE_PENDING = "pending"
    UPGRADE_DONE = "done"

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=models.Q(mode__in=("all", "selected")), name="sk_system_appavailability_mode"
            ),
        ]

    def __str__(self):
        return f"{self.app_label}: {self.mode}"


class AppOrganizationGrant(SystemRecord):
    """One organization admitted to a ``selected`` app; revoking is a soft delete restored on re-grant."""

    availability = models.ForeignKey(AppAvailability, on_delete=models.PROTECT, related_name="grants")
    # Not named ``organization``: that name turns on tenant semantics for SystemRecord models (E017).
    granted_organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="app_grants"
    )
    immutable_fields = ("availability_id", "granted_organization_id")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("availability", "granted_organization"),
                name="sk_system_apporganizationgrant_unique",
                violation_error_code="unique",
            ),
        ]


class OrganizationLimitOverride(SystemRecord):
    """The platform's adjustment of one organization limit (#697): a bonus or a fixed limit.

    A bonus adds ``value`` to the calculated limit; a fixed limit replaces it (``value`` NULL:
    unlimited). One row per organization and metric: removing is a soft delete and setting it
    again restores the same row. An expired row is ignored without any job.
    """

    class Mode(models.TextChoices):
        BONUS = "bonus", gettext_lazy("Bônus")
        FIXED = "fixed", gettext_lazy("Limite fixo")

    # Not named ``organization``: that name turns on tenant semantics for SystemRecord models (E017).
    limited_organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="limit_overrides"
    )
    metric = models.CharField(max_length=100)
    mode = models.CharField(max_length=8, choices=Mode.choices)
    value = models.PositiveIntegerField(null=True, blank=True)  # NULL only for FIXED: unlimited.
    reason = models.CharField(max_length=500)
    expires_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("limited_organization_id", "metric")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("limited_organization", "metric"),
                name="sk_system_organizationlimitoverride_unique",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=models.Q(mode__in=("bonus", "fixed")), name="sk_system_organizationlimitoverride_mode"
            ),
            models.CheckConstraint(
                condition=models.Q(mode="fixed") | models.Q(value__gte=1),
                name="sk_system_organizationlimitoverride_bonus_value",
            ),
        ]

    def __str__(self):
        return f"{self.limited_organization_id} {self.metric}: {self.mode} {self.value}"


class InstanceIdentity(SystemRecord):
    """The identity of this database (#708): one row, created by migration, never deleted.

    ``instance_id`` is generated once and never changes; the platform API (#711) and the
    connections of a central instance (#712) recognize the instance by it.
    """

    instance_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, blank=True)
    purpose = models.CharField(max_length=500, blank=True)
    # Always true and unique: a second row is refused by the database.
    singleton = models.BooleanField(default=True, unique=True, editable=False)
    immutable_fields = ("instance_id", "singleton")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.CheckConstraint(condition=models.Q(singleton=True), name="sk_system_instanceidentity_singleton"),
        ]

    def __str__(self):
        return str(self.instance_id)


class AppBundle(SystemRecord):
    """A package of the product (#714, #1032): a base package or an add-on.

    Written only by the platform administrator (``skeleton.system.packages``). ``apps`` are
    installed app labels, sorted and unique. A **base** package is the tier of an organization
    (exactly one per organization); an **add-on** adds apps, members and storage on top of it.
    ``included_members`` and ``included_storage_bytes`` are the allowance: for a base package,
    ``None`` means it does not limit members (or leaves storage to the instance default); for an
    add-on, ``None`` adds nothing. At most one live base package is the default, an add-on never
    is, and only ``signup_visible`` ones are offered at the self-service signup (#715).
    """

    class Kind(models.TextChoices):
        BASE = "base", gettext_lazy("Pacote base")
        ADDON = "addon", gettext_lazy("Add-on")

    code = models.SlugField(max_length=64, unique=True)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.BASE)
    label = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    apps = models.JSONField(default=list, blank=True)
    # Installed suites the package cites (#1142): [{"suite_id", "optional": [app_id, ...]}], a live
    # reference resolved against the installed suite (its required members, plus the optional
    # ones listed), never a copy of its apps.
    suites = models.JSONField(default=list, blank=True)
    position = models.PositiveIntegerField(default=0)
    # Base: the members of the package; add-on: members on top of it. None: no limit / adds nothing.
    included_members = models.PositiveIntegerField(null=True, blank=True)
    # Bytes (the interface speaks MB, 1 MB = 1_048_576 bytes). None: instance default / adds nothing.
    included_storage_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    is_default = models.BooleanField(default=False)
    signup_visible = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    immutable_fields = ("code", "kind")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("is_default",),
                condition=models.Q(is_default=True, deleted_at__isnull=True),
                name="sk_system_appbundle_one_default",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind="addon") | models.Q(is_default=False),
                name="sk_system_appbundle_default_is_base",
            ),
            models.CheckConstraint(condition=models.Q(kind__in=("base", "addon")), name="sk_system_appbundle_kind"),
        ]

    def __str__(self):
        return self.label


class OrganizationBundle(SystemRecord):
    """The base package (tier) of one organization (#714), with a change scheduled by the policy (#1032)."""

    # Not named ``organization``: that name turns on tenant semantics for SystemRecord models (E017).
    bundled_organization = models.OneToOneField("sk_tenancy.Organization", on_delete=models.PROTECT, related_name="+")
    bundle = models.ForeignKey(AppBundle, on_delete=models.PROTECT, related_name="organizations")
    # The base package that replaces ``bundle`` at ``scheduled_for`` (system.packages_due applies it).
    scheduled_bundle = models.ForeignKey(AppBundle, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("bundled_organization_id",)

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=models.Q(scheduled_bundle__isnull=True, scheduled_for__isnull=True)
                | models.Q(scheduled_bundle__isnull=False, scheduled_for__isnull=False),
                name="sk_system_orgbundle_schedule",
            ),
        ]

    def __str__(self):
        return f"{self.bundled_organization_id} → {self.bundle_id}"


class OrganizationAddon(SystemRecord):
    """An add-on of one organization (#1032); ``ends_at`` set when it leaves at the period end.

    Removing it is a soft delete at ``ends_at``; contracting it again later creates another row.
    """

    # Not named ``organization``: that name turns on tenant semantics for SystemRecord models (E017).
    addon_organization = models.ForeignKey("sk_tenancy.Organization", on_delete=models.PROTECT, related_name="+")
    bundle = models.ForeignKey(AppBundle, on_delete=models.PROTECT, related_name="organization_addons")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("addon_organization_id", "bundle_id", "starts_at")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("addon_organization", "bundle"),
                condition=models.Q(deleted_at__isnull=True),
                name="sk_system_orgaddon_live",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=models.Q(ends_at__isnull=True) | models.Q(ends_at__gte=models.F("starts_at")),
                name="sk_system_orgaddon_dates",
            ),
        ]

    def __str__(self):
        return f"{self.addon_organization_id} + {self.bundle_id}"


class HelpScope(OperationalRecord):
    """What one member's Ajuda may show from one organization (#1328): only app labels and a flag.

    One row per active member of an organization, written only by the ``system.help_scope`` job
    (``skeleton.system.help_scope``). ``apps`` are the labels of the apps effective there and
    ``admin`` whether the member holds an administrative capability (``apps.manage`` or
    ``members.manage``). A person reads her own rows of every organization (self-discovery by
    ``user``), so the help catalog of one person needs no read of another tenant in the request;
    no name, identifier or data of an organization other than its key ever leaves the row.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_system_help_scopes"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    apps = models.JSONField(default=list)
    admin = models.BooleanField(default=False)
    immutable_fields = ("user_id",)
    # Frozen as self_discovery_column: a person lists her own rows of every organization.
    self_discovery_field = "user"

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(fields=("organization", "user"), name="sk_system_helpscope_once"),
        ]
        indexes = [models.Index(fields=("user",), name="sk_system_helpscope_user")]

    def __str__(self):
        return f"{self.user_id} {self.organization_id}"


class RecentAccess(OperationalRecord):
    """Records a person recently opened inside one organization (#1384): identifiers and timestamps only.

    Holds no title, detail or URL: when listed, the owning app's ``SearchProvider.resolve`` (or the
    core for marked tables) redraws each item under the person's current authorization. Clearing an
    item or the list marks ``cleared_at`` instead of deleting by HTTP; physical deletion happens
    only through the declared retention job ``system.recent_access_retention`` (former members, rows
    older than ``SKELETON_RECENT_ACCESS_RETENTION_DAYS`` and excess beyond 50 per person) or during
    identity erasure.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_system_recent_accesses"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    concept = models.CharField(max_length=128)
    ref = models.UUIDField()
    accessed_at = models.DateTimeField(default=timezone.now)
    cleared_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("user_id", "concept", "ref")
    # Recorded on GET in on_commit (#1384): side-effect telemetry never invalidates business request_memo.
    invalidates_request_memo = False

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "user", "concept", "ref"), name="sk_system_recent_access_once"
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "user", "-accessed_at"), name="sk_system_recent_user_time"),
        ]

    def __str__(self):
        return f"{self.concept}:{self.ref}"


# Native client distribution (#606): defined next to their services, registered in this app.
from .native_clients.models import NativeClientChannel, NativeClientRelease, NativeClientSync  # noqa: E402, F401
