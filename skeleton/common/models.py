import uuid
import weakref
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any, ClassVar, Self

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections, models, router, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from . import validation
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

# Per model: its foreign keys to other records, as (field, target, existence answered by the parent read).
_REFERENCE_FIELDS: weakref.WeakKeyDictionary[type, tuple[tuple[Any, type, bool], ...]] = weakref.WeakKeyDictionary()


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
    # Only during full_clean(): the parents clean_fields() read, by field name, as (key, row or None).
    _reference_rows: dict[str, tuple[Any, dict[str, Any] | None]]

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

    @classmethod
    def _reference_fields(cls) -> tuple[tuple[Any, type["SystemRecord"], bool], ...]:
        found = _REFERENCE_FIELDS.get(cls)
        if found is None:
            found = tuple(
                (field, field.remote_field.model, validation.plain_reference(field))
                for field in cls._meta.concrete_fields
                if field.is_relation
                and field.remote_field is not None
                and isinstance(field.remote_field.model, type)
                and issubclass(field.remote_field.model, SystemRecord)
            )
            _REFERENCE_FIELDS[cls] = found
        return found

    def _live_snapshot(self) -> dict[str, Any] | None:
        """The loaded values of a live row that stays live; ``None`` for a new, deleted or restored one.

        Only such a write validates just what it changes (#1220): the stored row already satisfies
        every constraint and holds live parents, and the revision refuses the write if another
        writer changed the row since it was loaded.
        """
        if self._state.adding or self.deleted_at is not None:
            return None
        loaded = getattr(self, "_loaded_values", None)
        if not loaded or loaded.get("deleted_at", True) is not None:
            return None
        return loaded

    def _kept(self, snapshot: dict[str, Any], attname: str) -> bool:
        """Whether a column still holds the value it was loaded with."""
        return (
            attname in snapshot
            and attname in self.__dict__
            and validation.unchanged(snapshot[attname], self.__dict__[attname])
        )

    def _references(self) -> list[tuple[Any, type["SystemRecord"], Any]]:
        """The parents a validation reads, as (field, target, key) in the order they are locked.

        None for a deleted record, as before. A live row that stays live does not read again a
        parent it already references (#1220): the foreign key holds its existence, the parent's
        deletion is refused while a live row references it and neither side changes organization.
        A new or restored row, and any reference that changed, reads the parent.
        """
        if self.deleted_at is not None:
            return []
        snapshot = self._live_snapshot()
        found: list[tuple[str, str, Any, type[SystemRecord], Any]] = []
        for field, target, _ in self._reference_fields():
            pk = getattr(self, field.attname, None)
            if not pk:
                continue
            if snapshot is not None and self._kept(snapshot, field.attname):
                continue
            found.append((target._meta.db_table, str(pk), field, target, pk))
        # Lock parents in deterministic (table, pk) order so multi-parent saves never deadlock.
        found.sort(key=lambda item: (item[0], item[1]))
        return [(field, target, pk) for _, _, field, target, pk in found]

    def full_clean(
        self,
        exclude: Iterable[str] | None = None,
        validate_unique: bool = True,
        validate_constraints: bool = True,
    ) -> None:
        # Within one validation, clean_fields() reads each parent once and clean() reuses the row (#1220).
        self._reference_rows = {}
        try:
            super().full_clean(
                exclude=exclude, validate_unique=validate_unique, validate_constraints=validate_constraints
            )
        finally:
            self.__dict__.pop("_reference_rows", None)

    def clean_fields(self, exclude: Collection[str] | None = None) -> None:
        """Field validation with the existence of each parent answered by the read ``clean()`` needs (#1220).

        Django asks ``EXISTS`` for every foreign key and ``clean()`` then reads the same row again
        for its deletion and organization. Inside ``full_clean()`` the parents are read here, once
        and in lock order, and a missing one gets the error of the field validator on the same
        field. A reference that did not change since the row was loaded asks nothing: the foreign
        key of the stored row holds it. Foreign keys with ``limit_choices_to`` or a validation of
        their own, and a call outside ``full_clean()``, keep Django's validator.
        """
        rows = self.__dict__.get("_reference_rows")
        if rows is None:
            super().clean_fields(exclude=exclude)
            return
        excluded = set(exclude) if exclude else set()
        stored = None if self._state.adding else getattr(self, "_loaded_values", None)
        answered: set[str] = set()
        errors: dict[str, list[ValidationError]] = {}
        for field, _, plain in self._reference_fields():
            if not plain or field.name in excluded or not getattr(self, field.attname, None):
                continue
            if self.deleted_at is not None and not (stored is not None and self._kept(stored, field.attname)):
                continue  # A deleted record reads no parent: Django's validator answers for a new reference.
            answered.add(field.name)
            try:
                validation.clean_reference(field, self)
            except ValidationError as error:
                errors[field.name] = error.error_list
        using = self._state.db or "default"
        for field, target, pk in self._references():
            if field.name in errors:
                continue
            # Only the two columns the checks read, never the whole target row (#341).
            row = self._read_parent_reference(
                target, pk, using=using, has_organization=hasattr(target, "organization_id")
            )
            rows[field.name] = (pk, row)
            if row is None and field.name in answered:
                errors[field.name] = validation.missing_reference(field, pk).error_list
        try:
            super().clean_fields(exclude=excluded | answered)
        except ValidationError as error:
            errors = error.update_error_dict(errors)
        if errors:
            order = {field.name: position for position, field in enumerate(self._meta.fields)}
            raise ValidationError(dict(sorted(errors.items(), key=lambda item: order.get(item[0], len(order)))))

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
        rows = self.__dict__.get("_reference_rows") or {}
        for field, target, pk in self._references():
            has_organization = hasattr(target, "organization_id")
            read = rows.get(field.name)
            if read is not None and read[0] == pk:
                related = read[1]  # clean_fields() read it in this same validation.
            else:
                # Only the two columns the checks read, never the whole target row (#341).
                related = self._read_parent_reference(target, pk, using=using, has_organization=has_organization)
            if related is None:
                continue  # The field validation supplies the missing-target error.
            if related["deleted_at"] is not None and target.soft_delete_reference_policy != "retain":
                raise ValidationError({field.name: gettext("O registro referenciado foi excluído.")})
            if (
                hasattr(self, "organization_id")
                and has_organization
                and self.organization_id != related["organization_id"]
            ):
                raise ValidationError({field.name: gettext("O registro referenciado pertence a outra organização.")})

    def validate_unique(self, exclude: Collection[str] | None = None) -> None:
        """Django's uniqueness validation without the statements whose answer is known (#1220).

        The primary key is a new UUID or the row's own, and the table's key holds it. A live row
        that stays live asks only for the uniqueness of what it changed; a new, deleted or
        restored row asks for all of them.
        """
        django: Any = self  # Django's own helpers of validate_unique(), which its type stubs do not declare.
        unique_checks, date_checks = django._get_unique_checks(exclude=exclude)
        snapshot = self._live_snapshot()
        key = (self._meta.pk.name,)
        asked = []
        for model_class, names in unique_checks:
            if tuple(names) == key:
                continue
            if snapshot is not None and all(
                self._kept(snapshot, django._meta.get_field(name).attname) for name in names
            ):
                continue
            asked.append((model_class, names))
        errors = django._perform_unique_checks(asked)
        for name, messages in django._perform_date_checks(date_checks).items():
            errors.setdefault(name, []).extend(messages)
        if errors:
            raise ValidationError(errors)

    def validate_constraints(self, exclude: Collection[str] | None = None) -> None:
        """Django's constraint validation with fewer statements and the same answers (#1220).

        Django spends one statement on every uniqueness and three on every condition, changed or
        not. Here a condition of simple comparisons is computed on the values in memory
        (``skeleton.common.validation``), a uniqueness that contains the primary key is skipped,
        a live row that stays live validates only the constraints over a column it changed, and
        the conditions left for the database go in one statement. Errors keep Django's messages,
        codes, fields and order; every constraint stays in the database.
        """
        using = router.db_for_write(type(self), instance=self)
        if not validation.answers_in_memory(using):
            super().validate_constraints(exclude=exclude)
            return
        snapshot = self._live_snapshot()
        excluded = None if exclude is None else set(exclude)
        outcomes: list[list[Any]] = []  # [constraint, its error or None], in the order Django validates
        asked: dict[type, list[int]] = {}  # per model, the conditions the database must compute
        for model_class, model_constraints in self.get_constraints():
            for constraint in model_constraints:
                plan = validation.constraint_plan(model_class, constraint)
                if plan.identity:
                    continue
                if (
                    snapshot is not None
                    and plan.columns is not None
                    and all(self._kept(snapshot, name) for name in plan.columns)
                ):
                    continue
                error = None
                try:
                    if plan.kind == "check":
                        violated = validation.check_violated(constraint, model_class, self, excluded)
                        if violated is validation.UNSUPPORTED:
                            asked.setdefault(model_class, []).append(len(outcomes))
                            violated = False
                    elif plan.kind == "unique":
                        violated = validation.unique_among_violated(constraint, model_class, self, excluded, using)
                        if violated is validation.UNSUPPORTED:
                            constraint.validate(model_class, self, exclude=excluded, using=using)
                            violated = False
                    else:
                        constraint.validate(model_class, self, exclude=excluded, using=using)
                        violated = False
                    if violated:
                        error = ValidationError(
                            constraint.get_violation_error_message(), code=constraint.violation_error_code
                        )
                except ValidationError as raised:
                    error = raised
                outcomes.append([constraint, error])
        for model_class, positions in asked.items():
            constraints = [outcomes[position][0] for position in positions]
            verdicts = (
                validation.check_violations(constraints, model_class, self, excluded, using)
                if len(constraints) > 1
                else None
            )
            for index, position in enumerate(positions):
                constraint = outcomes[position][0]
                if verdicts is None:  # A single condition, or the database refused them together: Django's way.
                    try:
                        constraint.validate(model_class, self, exclude=excluded, using=using)
                    except ValidationError as raised:
                        outcomes[position][1] = raised
                elif verdicts[index]:
                    outcomes[position][1] = ValidationError(
                        constraint.get_violation_error_message(), code=constraint.violation_error_code
                    )
        errors: dict[str, Any] = {}
        for constraint, error in outcomes:
            if error is None:
                continue
            if getattr(error, "code", None) == "unique" and len(getattr(constraint, "fields", ())) == 1:
                errors.setdefault(constraint.fields[0], []).append(error)
            else:
                errors = error.update_error_dict(errors)
        if errors:
            raise ValidationError(errors)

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
    # Operational tables written as a side effect of a read page (``RecentAccess``, #1384) opt out so
    # they do not invalidate the caller's ``request_memo``; all other operational writes drop it (#1222).
    invalidates_request_memo: ClassVar[bool] = True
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
        if self.invalidates_request_memo:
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
        if self.invalidates_request_memo:
            record_written()  # What the request memoized from reads is dropped (#1222).
        return super().delete(using=using, keep_parents=keep_parents)
