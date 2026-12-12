import uuid
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any, ClassVar, Self

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections, models, router, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from .context import access_changed, is_app_global_table, is_tenant_model, record_written
from .exceptions import (
    ConcurrentUpdate,
    ImmutableRecord,
    LiveReferencesExist,
    MissingTenantContext,
    RecordSealed,
    SystemContextRequired,
    UnsafeBulkMutation,
)

# The field lists live in a Django-free module; re-exported here (#310).
from .field_names import ACCESS_FIELD_NAMES, SEAL_FIELD_NAMES, SYSTEM_FIELD_NAMES  # noqa: F401
from .querysets import (
    InfrastructureManager,
    OperationalInfrastructureManager,
    OperationalManager,
    RecordManager,
    context,
)

if TYPE_CHECKING:
    from django.db.models.fetch_modes import FetchMode


class SystemRecord(models.Model):
    sysid = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.UUIDField(null=True, blank=True, editable=False)
    updated_by = models.UUIDField(null=True, blank=True, editable=False)
    deleted_by = models.UUIDField(null=True, blank=True, editable=False)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    revision = models.PositiveBigIntegerField(default=1, editable=False)

    objects = RecordManager()
    all_objects = InfrastructureManager()
    immutable_fields: ClassVar[tuple[str, ...]] = ()
    # FK to the sealable record that governs this one (#528): no change while that parent is sealed.
    seal_parent: ClassVar[str | None] = None
    soft_delete_reference_policy: ClassVar[str] = "protect"
    append_only: ClassVar[bool] = False
    # A table that decides access (memberships, roles, groups, permissions, #1168): any write stops
    # the reuse of access decisions for the rest of the request (``skeleton.common.context``).
    invalidates_access_memo: ClassVar[bool] = False
    _loaded_values: dict[str, Any]

    class Meta:
        abstract = True
        base_manager_name = "all_objects"
        default_manager_name = "objects"
        constraints = [
            models.CheckConstraint(condition=Q(revision__gte=1), name="%(app_label)s_%(class)s_revision_positive"),
            models.CheckConstraint(
                condition=Q(deleted_by__isnull=True) | Q(deleted_at__isnull=False),
                name="%(app_label)s_%(class)s_deleted_actor",
            ),
        ]

    @classmethod
    def from_db(
        cls,
        db: str | None,
        field_names: Collection[str],
        values: Collection[Any],
        *,
        fetch_mode: "FetchMode | None" = None,
    ) -> Self:
        # Django 6.1 passes fetch_mode; Django 5.2 neither passes nor accepts it.
        if fetch_mode is None:
            instance = super().from_db(db, field_names, values)
        else:
            instance = super().from_db(db, field_names, values, fetch_mode=fetch_mode)
        instance._loaded_values = dict(zip(field_names, values, strict=True))
        return instance

    def refresh_from_db(
        self,
        using: str | None = None,
        fields: Iterable[str] | None = None,
        from_queryset: models.QuerySet[Self] | None = None,
    ) -> None:
        super().refresh_from_db(using=using, fields=fields, from_queryset=from_queryset)
        loaded = getattr(self, "_loaded_values", {}).copy()
        for field in self._meta.concrete_fields:
            if field.attname in self.__dict__ and (fields is None or field.name in fields or field.attname in fields):
                loaded[field.attname] = self.__dict__[field.attname]
        self._loaded_values = loaded

    def _seal_tracked(self) -> set[str]:
        """Snapshot columns the seal compares (#526); empty for a model that is not sealable."""
        if not isinstance(self, SealableMixin):
            return set()
        names = {*SEAL_FIELD_NAMES, *self.seal_attnames()}
        if not self.seal_allows_delete:
            names |= {"deleted_at", "deleted_by"}
        return names

    def _check_seal(self, original: dict[str, Any] | None) -> None:
        """Refuse what the database guard refuses, before the write (#526).

        ``original`` is the snapshot of an update, ``None`` for a create. The guard stays the barrier.
        """
        if not isinstance(self, SealableMixin):
            return
        frozen = self.seal_attnames()
        if original is not None and original["sealed_at"] is not None:
            names = [*SEAL_FIELD_NAMES, *frozen]
            if not self.seal_allows_delete:
                names += ["deleted_at", "deleted_by"]
            changed = [name for name in names if getattr(self, name) != original[name]]
            if changed:
                raise RecordSealed(f"Sealed record: {', '.join(changed)} cannot change.")
            return
        if self.sealed_at is None:
            if self.sealed_by is not None or self.seal_digest:
                raise RecordSealed("Invalid seal: sealed_by and seal_digest require sealed_at.")
            return
        if self.sealed_by is None or not is_seal_digest(self.seal_digest):
            raise RecordSealed("Invalid seal: sealed_by and a 64-character hexadecimal seal_digest are required.")
        if original is not None:
            changed = [name for name in frozen if getattr(self, name) != original[name]]
            if changed:
                raise RecordSealed(f"Invalid seal: {', '.join(changed)} changed in the sealing write.")

    def _parent_attname(self) -> str | None:
        if not self.seal_parent:
            return None
        field = self._meta.get_field(self.seal_parent)
        return field.attname if isinstance(field, models.Field) else None

    def _check_sealed_parent(self, using: str, original: dict[str, Any] | None) -> None:
        """No insert, change, deletion or restoration while the governing parent is sealed (#528).

        The guard reads the parent ``FOR SHARE``; this is the early, readable refusal.
        """
        attname = self._parent_attname()
        if attname is None:
            return
        parents = {getattr(self, attname)}
        if original is not None:
            parents.add(original.get(attname))
        parents.discard(None)
        field = self._meta.get_field(self.seal_parent or "")
        target = field.related_model if isinstance(field, models.ForeignKey) else None
        if not parents or not isinstance(target, type):
            return
        manager: Any = getattr(target, "all_objects", target._base_manager)  # RLS still applies
        if manager.using(using).filter(pk__in=parents, sealed_at__isnull=False).exists():
            raise RecordSealed("The parent record is sealed: its children cannot change.")

    def _ensure_snapshot(self, using: str) -> dict[str, Any]:
        if "revision" in self.get_deferred_fields():
            raise ConcurrentUpdate("Cannot save a record whose revision field was deferred.")
        tracked = {"sysid", "revision", "created_at", "created_by", *self.immutable_fields, *self._seal_tracked()}
        parent = self._parent_attname()
        if parent is not None:
            tracked.add(parent)
        if hasattr(self, "organization_id"):
            tracked.add("organization_id")
        loaded = getattr(self, "_loaded_values", {})
        if not tracked.issubset(loaded):
            persisted = (
                type(self).all_objects.using(using).filter(pk=loaded.get("sysid", self.pk)).values(*tracked).first()
            )
            if persisted is None:
                raise ConcurrentUpdate("The record no longer exists.")
            loaded = {**persisted, **loaded}
            self._loaded_values = loaded
        return loaded

    def _prepare_create(self) -> None:
        now = timezone.now()
        self.created_at = now
        self.updated_at = now
        self.created_by = context().actor
        self.updated_by = context().actor
        self.revision = 1
        self._validate_context()

    # hasattr() is deliberate here: it also covers a plain organization_id column (AuditEvent); see is_tenant_model.
    def _validate_context(self) -> None:
        if hasattr(self, "organization_id"):
            tenant = context().organization_id
            if tenant is None:
                raise MissingTenantContext("An organizational write requires tenant context.")
            if self.organization_id != tenant:
                raise ValidationError({"organization": "Organization does not match the current tenant."})
        elif is_app_global_table(type(self)):
            current = context()
            if not current.system or current.organization_id is not None:
                raise SystemContextRequired(
                    "A global table of an app is written only in a system context without organization "
                    "(command_context in a management command, or a global system job)."
                )

    def _read_parent_reference(
        self, target: type["SystemRecord"], pk: Any, *, using: str, has_organization: bool
    ) -> dict[str, Any] | None:
        if (
            getattr(self, "_locking_references", False)
            and target.soft_delete_reference_policy != "retain"
            and not target.append_only
            and connections[using].vendor == "postgresql"
            and transaction.get_connection(using).in_atomic_block
        ):
            conn = connections[using]
            q = conn.ops.quote_name
            cols = [q("deleted_at")]
            if has_organization:
                cols.append(q("organization_id"))
            pk_col = target._meta.pk.column or "sysid"
            with conn.cursor() as cursor:
                cursor.execute(
                    f"SELECT {', '.join(cols)} FROM {q(target._meta.db_table)} WHERE {q(pk_col)} = %s FOR SHARE",  # noqa: S608 - identifiers quoted via quote_name
                    [pk],
                )
                row = cursor.fetchone()
            if row is None:
                return None
            return {"deleted_at": row[0], "organization_id": row[1]} if has_organization else {"deleted_at": row[0]}
        return (
            target.all_objects.using(using)
            .filter(pk=pk)
            .values("deleted_at", *(("organization_id",) if has_organization else ()))
            .first()
        )

    def clean(self) -> None:
        super().clean()
        self._validate_context()
        using = self._state.db or "default"
        if self.deleted_at is not None and not self._state.adding and not getattr(self, "_skip_reference_check", False):
            qs = type(self).all_objects.using(using).filter(pk=self.pk, deleted_at__isnull=True)
            if (
                getattr(self, "_locking_references", False)
                and connections[using].vendor == "postgresql"
                and transaction.get_connection(using).in_atomic_block
            ):
                qs = qs.select_for_update(no_key=True)
            if qs.exists():
                self._check_live_references(using)
        if self.deleted_at is None:
            references: list[tuple[str, str, models.Field[Any, Any], type[SystemRecord], Any]] = []
            for field in self._meta.concrete_fields:
                if not field.is_relation:
                    continue
                pk = getattr(self, field.attname, None)
                if not pk:
                    continue
                target = field.remote_field.model if field.remote_field is not None else None
                if not isinstance(target, type) or not issubclass(target, SystemRecord):
                    continue
                references.append((target._meta.db_table, str(pk), field, target, pk))
            # Lock parents in deterministic (table, pk) order so multi-parent saves never deadlock.
            references.sort(key=lambda item: (item[0], item[1]))
            for _, _, field, target, pk in references:
                # Only the two columns the checks read, never the whole target row (#341).
                has_organization = hasattr(target, "organization_id")
                related = self._read_parent_reference(target, pk, using=using, has_organization=has_organization)
                if related is None:
                    continue  # The FK field validator supplies the missing-target error.
                if related["deleted_at"] is not None and target.soft_delete_reference_policy != "retain":
                    raise ValidationError({field.name: gettext("O registro referenciado foi excluído.")})
                if (
                    hasattr(self, "organization_id")
                    and has_organization
                    and self.organization_id != related["organization_id"]
                ):
                    raise ValidationError(
                        {field.name: gettext("O registro referenciado pertence a outra organização.")}
                    )

    def save(  # type: ignore[override]
        self,
        *args: Any,
        force_insert: bool = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        # *args is accepted only to reject positional save() arguments explicitly below.
        if args:
            raise TypeError("Use keyword arguments for record save().")
        if self.append_only:
            raise UnsafeBulkMutation("Audit records are written only by database triggers.")
        using = using or router.db_for_write(type(self), instance=self)
        self._state.db = using
        if update_fields is not None:
            update_fields = set(update_fields)
            if not update_fields:
                return
            valid_fields = {
                name
                for field in self._meta.concrete_fields
                if not field.primary_key
                for name in (field.name, field.attname)
            }
            if update_fields - valid_fields:
                raise ValueError("update_fields must contain existing non-primary-key concrete fields.")
        if self.invalidates_access_memo:
            access_changed()
        record_written()  # What the request memoized from reads is dropped (#1222).
        with transaction.atomic(using=using):
            if self._state.adding:
                if force_update:
                    raise ValueError("A new record cannot be force-updated.")
                self._prepare_create()
                self._check_seal(None)
                self._check_sealed_parent(using, None)
                self._locking_references = True
                try:
                    self.full_clean()
                finally:
                    self._locking_references = False
                super().save(force_insert=True, using=using)
            else:
                if force_insert:
                    raise ValueError("An existing record cannot be force-inserted.")
                original = self._ensure_snapshot(using)
                for field in (
                    "sysid",
                    *self.immutable_fields,
                    *(("organization_id",) if hasattr(self, "organization_id") else ()),
                ):
                    if getattr(self, field) != original[field]:
                        raise ImmutableRecord(f"{field} cannot be changed.")
                self._check_seal(original)
                self._check_sealed_parent(using, original)
                expected_revision = original["revision"]
                if self.revision != expected_revision:
                    raise ConcurrentUpdate("The supplied revision does not match the loaded record.")
                metadata = ("created_at", "created_by", "updated_at", "updated_by", "revision")
                before = {name: getattr(self, name) for name in metadata}
                try:
                    self.created_at = original["created_at"]
                    self.created_by = original["created_by"]
                    self.updated_at = timezone.now()
                    self.updated_by = context().actor
                    self.revision = expected_revision + 1
                    self._locking_references = True
                    try:
                        self.full_clean()
                    finally:
                        self._locking_references = False
                    fields = [field for field in self._meta.concrete_fields if not field.primary_key]
                    if update_fields is not None:
                        allowed = {"updated_at", "updated_by", "revision"} | update_fields
                        fields = [field for field in fields if field.name in allowed or field.attname in allowed]
                    values = {field.attname: getattr(self, field.attname) for field in fields}
                    queryset = type(self).all_objects.using(using).filter(pk=self.pk, revision=expected_revision)
                    if models.QuerySet.update(queryset, **values) != 1:
                        raise ConcurrentUpdate("Another writer changed this record.")
                except BaseException:
                    # A failed write leaves the instance as it was, so it can be fixed and saved again (#273).
                    for name, value in before.items():
                        setattr(self, name, value)
                    raise
            self._loaded_values = {field.attname: getattr(self, field.attname) for field in self._meta.concrete_fields}

    def _check_live_references(self, using: str) -> None:
        if self.soft_delete_reference_policy == "retain":
            return
        for relation in self._meta.related_objects:
            target = relation.related_model
            if isinstance(target, type) and issubclass(target, SystemRecord):
                if (
                    target.all_objects.using(using)
                    .filter(**{relation.field.attname: self.pk}, deleted_at__isnull=True)
                    .exists()
                ):
                    raise LiveReferencesExist(f"Live {target._meta.label} records still reference this record.")

    def _memory_state(self) -> dict[str, Any]:
        return {field.attname: getattr(self, field.attname) for field in self._meta.concrete_fields}

    def _restore_memory_state(self, state: dict[str, Any]) -> None:
        for name, value in state.items():
            setattr(self, name, value)

    def _prepare_soft_delete(self) -> set[str]:
        return set()

    def _prepare_restore(self) -> set[str]:
        return set()

    def delete(self, using: Any = None, keep_parents: bool = False) -> tuple[int, dict[str, int]]:
        if self.append_only:
            raise UnsafeBulkMutation("Append-only records cannot be deleted.")
        if self._state.adding:
            raise ValueError("An unsaved record cannot be deleted.")
        using = using or self._state.db or "default"
        if self.deleted_at is not None:
            return 0, {}
        state = self._memory_state()
        try:
            with transaction.atomic(using=using):
                # Lock self FOR NO KEY UPDATE before checking live children so concurrent child saves
                # (which lock PROTECT parents FOR SHARE) serialize and never leave a live child under a tombstone.
                type(self).all_objects.using(using).select_for_update(no_key=True).filter(pk=self.pk).values_list(
                    "pk", flat=True
                ).first()
                self._check_live_references(using)
                self.deleted_at = timezone.now()
                self.deleted_by = context().actor
                fields = self._prepare_soft_delete()
                self._skip_reference_check = True
                try:
                    self.save(using=using, update_fields={"deleted_at", "deleted_by"} | fields)
                finally:
                    self._skip_reference_check = False
        except BaseException:
            self._restore_memory_state(state)
            raise
        return 1, {self._meta.label: 1}

    def restore(self, using: str | None = None) -> Self:
        if self.append_only:
            raise UnsafeBulkMutation("Append-only records cannot be restored.")
        if self._state.adding:
            raise ValueError("An unsaved record cannot be restored.")
        if self.deleted_at is None:
            return self
        using = using or self._state.db or "default"
        state = self._memory_state()
        try:
            with transaction.atomic(using=using):
                self.deleted_at = None
                self.deleted_by = None
                fields = self._prepare_restore()
                self.save(using=using, update_fields={"deleted_at", "deleted_by"} | fields)
        except BaseException:
            self._restore_memory_state(state)
            raise
        return self


def is_seal_digest(value: Any) -> bool:
    """A SHA-256 digest in lowercase hexadecimal, as the guard accepts it."""
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


class SealableMixin(models.Model):
    """A record that becomes immutable after a business act (#526): signing, posting.

    ``seal_fields`` are the columns the seal freezes; the database guard installed by the frozen
    migration specification refuses any change to them, to the seal itself and (unless
    ``seal_allows_delete``) to the deletion columns once ``sealed_at`` is set, whoever writes.
    There is no unseal: a sealed record is corrected by an addendum, a new record that references it.
    """

    sealed_at = models.DateTimeField(null=True, blank=True, editable=False)
    sealed_by = models.UUIDField(null=True, blank=True, editable=False)
    seal_digest = models.CharField(max_length=64, blank=True, default="", editable=False)

    seal_fields: ClassVar[tuple[str, ...]] = ()
    seal_allows_delete: ClassVar[bool] = False
    # Optional boolean SQL expression over NEW, checked by the guard when the seal is set. Frozen
    # into the migration by record_infrastructure; never from the catalog or user data.
    seal_condition_sql: ClassVar[str] = ""

    class Meta:
        abstract = True

    @classmethod
    def seal_attnames(cls) -> list[str]:
        """Attribute names of ``seal_fields``; a foreign key may be named by field or by column."""
        names = []
        for name in cls.seal_fields:
            field = cls._meta.get_field(name)
            names.append(field.attname if isinstance(field, models.Field) else name)
        return names

    @property
    def is_sealed(self) -> bool:
        return self.sealed_at is not None

    def apply_seal(self, *, actor_id: Any, digest: str, at: Any) -> None:
        """Fill the three seal columns in memory; the caller authorizes and saves. Authorizes nothing."""
        if self.sealed_at is not None:
            raise RecordSealed("The record is already sealed.")
        if actor_id is None or not is_seal_digest(digest) or at is None:
            raise RecordSealed("Invalid seal: an actor, a SHA-256 digest and a time are required.")
        self.sealed_at = at
        self.sealed_by = actor_id
        self.seal_digest = digest


class OrganizationRecord(SystemRecord):
    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="%(app_label)s_%(class)s_records"
    )

    class Meta(SystemRecord.Meta):
        abstract = True
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "sysid"),
                name="%(app_label)s_%(class)s_org_sysid",
                violation_error_code="unique",
            ),
        ]


class SecuredRecord(OrganizationRecord):
    class Visibility(models.TextChoices):
        PRIVATE = "private", gettext_lazy("Privado")
        GROUP = "group", gettext_lazy("Grupo")
        ORGANIZATION = "organization", gettext_lazy("Organização")

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="%(app_label)s_%(class)s_owned"
    )
    visibility = models.CharField(max_length=16, choices=Visibility.choices, default=Visibility.PRIVATE)
    owning_group = models.ForeignKey(
        "sk_access.AccessGroup",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_owned",
    )
    owner_id: uuid.UUID
    owning_group_id: uuid.UUID | None

    class Meta(OrganizationRecord.Meta):
        abstract = True
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=(
                    Q(visibility="group", owning_group__isnull=False)
                    | Q(visibility__in=("private", "organization"), owning_group__isnull=True)
                ),
                name="%(app_label)s_%(class)s_visibility_group",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.deleted_at is None and self.owner_id and self.organization_id:
            from .membership import owner_has_active_membership

            # Registered by skeleton.tenancy (#976); without it this raises, never accepts the owner.
            if not owner_has_active_membership(
                using=self._state.db or "default", organization_id=self.organization_id, user_id=self.owner_id
            ):
                raise ValidationError({"owner": gettext("O responsável precisa ter vínculo ativo na organização.")})


class OperationalRecord(models.Model):
    """Pipeline state (queues, outbox, deliveries, read markers) without per-row audit.

    UUID identity and tenant isolation like the record bases, but no revision,
    tombstone or audit trigger: claims, heartbeats and reads would otherwise
    flood ``AuditEvent``. Physical deletion is allowed to the runtime only for
    the retention service declared in code. Business data never uses this base,
    and an operational table is never exposed in the generic gateway.
    """

    sysid = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now, editable=False)

    objects = OperationalManager()
    all_objects = OperationalInfrastructureManager()
    immutable_fields: ClassVar[tuple[str, ...]] = ()
    lifecycle: ClassVar[str] = "operational"
    _loaded_values: dict[str, Any]

    @classmethod
    def from_db(
        cls,
        db: str | None,
        field_names: Collection[str],
        values: Collection[Any],
        *,
        fetch_mode: "FetchMode | None" = None,
    ) -> Self:
        # Django 6.1 passes fetch_mode; Django 5.2 neither passes nor accepts it.
        if fetch_mode is None:
            instance = super().from_db(db, field_names, values)
        else:
            instance = super().from_db(db, field_names, values, fetch_mode=fetch_mode)
        instance._loaded_values = dict(zip(field_names, values, strict=True))
        return instance

    def _identity_names(self) -> tuple[str, ...]:
        names = ("sysid", "created_at", *self.immutable_fields)
        if is_tenant_model(type(self)):
            names = (*names, "organization_id")
        return names

    class Meta:
        abstract = True
        base_manager_name = "all_objects"
        default_manager_name = "objects"

    def _validate_context(self) -> None:
        if is_tenant_model(type(self)):
            tenant = context().organization_id
            if tenant is None:
                raise MissingTenantContext("An organizational write requires tenant context.")
            if self.organization_id != tenant:  # type: ignore[attr-defined]
                raise ValidationError({"organization": "Organization does not match the current tenant."})

    def save(self, *args: Any, **kwargs: Any) -> None:
        if args:
            raise TypeError("Use keyword arguments for record save().")
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        record_written()  # What the request memoized from reads is dropped (#1222).
        if self._state.adding:
            self._validate_context()
            self.created_at = self.updated_at = timezone.now()
            super().save(**kwargs)
        else:
            if kwargs.get("force_insert"):
                raise ValueError("An existing record cannot be force-inserted.")
            names = self._identity_names()
            loaded = getattr(self, "_loaded_values", {})
            # The identity read when the instance was loaded or saved; the database only without it (#341).
            if all(name in loaded for name in names):
                persisted: dict[str, Any] | None = loaded
            else:
                persisted = type(self).all_objects.using(using).filter(pk=self.pk).values(*names).first()
            if persisted is not None and any(getattr(self, name) != persisted[name] for name in names):
                raise ImmutableRecord("Operational identity cannot change.")
            self._validate_context()
            self.updated_at = timezone.now()
            update_fields = kwargs.get("update_fields")
            fields = [field for field in self._meta.concrete_fields if not field.primary_key]
            if update_fields is not None:
                allowed = {"updated_at"} | set(update_fields)
                fields = [field for field in fields if field.name in allowed or field.attname in allowed]
            values = {field.attname: getattr(self, field.attname) for field in fields}
            queryset = type(self).all_objects.using(using).filter(pk=self.pk)
            if models.QuerySet.update(queryset, **values) != 1:
                raise ConcurrentUpdate("The operational record no longer exists.")
        identity = {name: getattr(self, name) for name in self._identity_names()}
        self._loaded_values = {**getattr(self, "_loaded_values", {}), **identity}

    def delete(self, using: Any = None, keep_parents: bool = False) -> tuple[int, dict[str, int]]:
        record_written()  # What the request memoized from reads is dropped (#1222).
        return super().delete(using=using, keep_parents=keep_parents)
