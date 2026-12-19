"""Migration-owned guards, tenant policies and transactional row auditing.

Only historical migration models and the frozen specification determine DDL.
"""

from django.db.migrations.operations.base import Operation

from .context import is_app_global_table, is_tenant_model

MECHANICAL = {"sysid", "created_at", "updated_at", "created_by", "updated_by", "deleted_by", "revision"}
POLICY_NAMES = (
    "skeleton_tenant",
    "skeleton_membership_select",
    "skeleton_membership_insert",
    "skeleton_membership_update",
    "skeleton_membership_delete",
    "skeleton_self_select",
    "skeleton_self_insert",
    "skeleton_self_update",
    "skeleton_self_delete",
    "skeleton_audit_select",
    "skeleton_audit_insert",
)
TENANT_PREDICATE = "organization_id = NULLIF(current_setting('skeleton.tenant_id',true),'')::uuid"


def self_discovery_mode(model, specification):
    """How a tenant table lets a person read their own rows of other tenants.

    ``("self", column)`` for a frozen ``self_discovery_column``; ``("membership",
    "user_id")`` for the historical Membership specification installed before
    the key existed; ``(None, None)`` otherwise. Writes always check only the tenant.
    """
    column = specification.get("self_discovery_column")
    if column is not None:
        columns = {field.column for field in model._meta.concrete_fields}
        if column not in columns or column == "organization_id":
            raise ValueError(f"{model._meta.label}: self_discovery_column must be a concrete user column.")
        return "self", column
    if model._meta.label_lower == "sk_tenancy.membership":
        return "membership", "user_id"
    return None, None


def self_discovery_policies(prefix, column):
    """(command, roles, USING, WITH CHECK) per policy, shared by the DDL and the schema check."""
    tenant = TENANT_PREDICATE
    user = f"{column} = NULLIF(current_setting('skeleton.user_id',true),'')::uuid"
    return {
        f"{prefix}_select": ("r", ["skeleton_runtime"], f"{tenant} OR {user}", None),
        f"{prefix}_insert": ("a", ["skeleton_runtime"], None, tenant),
        f"{prefix}_update": ("w", ["skeleton_runtime"], tenant, tenant),
        f"{prefix}_delete": ("d", ["skeleton_runtime"], tenant, None),
    }


SENSITIVE = {"password", "token", "token_digest", "secret", "private_key", "recovery_codes"}


def _lit(value):
    return "'" + str(value).replace("'", "''") + "'"


def infrastructure_names(table, *, operational=False):
    """Trigger names of a table; operational tables have the identity guard only (no audit)."""
    suffixes = ("guard",) if operational else ("guard", "audit")
    return tuple(table + "_sk_" + suffix for suffix in suffixes)


MAX_IDENTIFIER_BYTES = 63  # PostgreSQL NAMEDATALEN - 1; longer names are truncated silently.
# Installed before the limit was checked (#238). PostgreSQL stores them truncated, the schema
# check compares through the same truncation and the truncated names stay unique; renaming them
# would need a data migration. Nominal and closed: never add a name here.
LEGACY_LONG_IDENTIFIERS = frozenset(
    {
        "sk_tenancy_organizationadmissionpolicy_sk_org_request_default_role_id",
        "sk_tenancy_organizationadmissionpolicy_sk_idx_request_default_role_id",
    }
)


def organization_references(model):
    """Concrete FKs to tenant tables other than ``organization``, ordered by column."""
    return sorted(
        (
            field
            for field in model._meta.concrete_fields
            if field.is_relation
            and field.name != "organization"
            and any(f.name == "organization" for f in field.related_model._meta.concrete_fields)
        ),
        key=lambda field: field.column,
    )


def infrastructure_identifiers(model):
    """Every database identifier InstallRecordInfrastructure may create for ``model``."""
    table = model._meta.db_table
    names = [
        table + "_sk_guard",
        table + "_sk_audit",
        table + "_sk_guard_fn",
        table + "_sk_audit_fn",
        list_index_name(table),
    ]
    for field in organization_references(model):
        names.append(table + "_sk_org_" + field.column)
        names.append(table + "_sk_idx_" + field.column)
    return names


def oversized_identifiers(model):
    """The generated identifiers PostgreSQL would truncate, as (name, bytes) (#238)."""
    return [
        (name, len(name.encode()))
        for name in infrastructure_identifiers(model)
        if len(name.encode()) > MAX_IDENTIFIER_BYTES and name not in LEGACY_LONG_IDENTIFIERS
    ]


def require_postgresql(connection):
    """Every data table lives in PostgreSQL (#144); any other backend is refused explicitly."""
    if connection.vendor != "postgresql":
        from django.core.exceptions import ImproperlyConfigured

        raise ImproperlyConfigured(
            "Record infrastructure requires PostgreSQL: the data layer has no other backend "
            f"(got {connection.vendor}). The instance SQLite stores configuration only."
        )


def is_operational(specification):
    return specification.get("lifecycle") == "operational"


def field_internal_type(field):
    """Django internal type of a concrete field; a relation reports its target's type.

    Shared by the frozen specification below and the OpenAPI generator (#178).
    """
    return field.target_field.get_internal_type() if field.is_relation else field.get_internal_type()


SEAL_COLUMNS = ("sealed_at", "sealed_by", "seal_digest")
CURRENT_GUARD_VERSION = 2
# A seal condition is a single boolean expression written in the app's migration: no statement
# separator, comment or dollar sign (which could close the guard's $guard$ quoting).
_FORBIDDEN_CONDITION = (";", "--", "/*", "*/", "$")


def validate_seal_specification(specification):
    """Refuse a malformed ``seal``/``seal_parent`` of a frozen specification before any DDL (#526, #528)."""
    seal = specification.get("seal")
    if seal is not None:
        if not isinstance(seal, dict) or set(seal) - {"fields", "allow_delete", "condition_sql"}:
            raise ValueError("seal must be a mapping of fields, allow_delete and condition_sql.")
        fields = seal.get("fields")
        if not isinstance(fields, list) or not fields or not all(isinstance(name, str) and name for name in fields):
            raise ValueError("seal.fields must list at least one column name.")
        if set(fields) & set(SEAL_COLUMNS):
            raise ValueError("seal.fields cannot name the seal columns.")
        if not isinstance(seal.get("allow_delete", False), bool):
            raise ValueError("seal.allow_delete must be a boolean.")
        condition = seal.get("condition_sql", "")
        if not isinstance(condition, str) or any(token in condition for token in _FORBIDDEN_CONDITION):
            raise ValueError("seal.condition_sql must be one SQL expression without ';', comments or '$'.")
    parent = specification.get("seal_parent")
    if parent is not None:
        if (
            not isinstance(parent, dict)
            or set(parent) != {"column", "table"}
            or not all(isinstance(parent[key], str) and parent[key] for key in ("column", "table"))
        ):
            raise ValueError("seal_parent must name the foreign key column and the parent table.")
    if (seal is not None or parent is not None) and is_operational(specification):
        raise ValueError("Operational tables cannot be sealed.")


def list_index_name(table):
    """The listing index of an exposed table (#1224)."""
    return table + "_sk_list"


def list_index_sql(table, quote):
    """The partial index the generic lists walk in order: live rows of one organization by
    ``created_at, sysid`` (#1224), so a page reads its rows instead of sorting the whole table."""
    return (
        f"CREATE INDEX IF NOT EXISTS {quote(list_index_name(table))} ON skeleton.{quote(table)} "
        "(organization_id,created_at,sysid) WHERE deleted_at IS NULL"
    )


def validate_list_index_specification(specification):
    """``list_index`` is ``True`` or absent, and only on a tenant table that is not operational (#1224)."""
    if "list_index" not in specification:
        return
    if specification["list_index"] is not True:
        raise ValueError("list_index, when present, must be true.")
    if is_operational(specification) or specification.get("scope") != "organization":
        raise ValueError("list_index applies only to exposed organization tables.")


def build_infrastructure_specification(model, spec):
    """Return the frozen specification to paste into a new migration.

    Authoring aid only: the result is written once into a migration and never
    recomputed from current models or the editable catalog when DDL runs.
    Column order follows ``concrete_fields``; relations report the target type.
    """
    sensitive = set(spec.sensitive_fields)
    personal = set(getattr(spec, "personal_fields", ()) or ())
    columns = []
    for field in model._meta.concrete_fields:
        kind = field_internal_type(field)
        column = {
            "name": field.column,
            "type": kind,
            "sensitive": field.name in sensitive or field.column in sensitive,
        }
        if field.name in personal or field.column in personal:
            column["personal"] = True
        columns.append(column)
    specification = {"scope": spec.scope, "sensitive_fields": list(spec.sensitive_fields)}
    if personal:
        specification["personal_fields"] = list(spec.personal_fields)
    if getattr(model, "lifecycle", None) == "operational":
        specification["lifecycle"] = "operational"
    elif is_app_global_table(model):
        # A global table of an app (#576): the guard refuses writes outside a system context.
        specification["writes"] = "system"
    discovery = getattr(model, "self_discovery_field", None)
    if discovery:
        specification["self_discovery_column"] = model._meta.get_field(discovery).column
    immutable = tuple(getattr(model, "immutable_fields", ()))
    if immutable:
        specification["immutable_fields"] = list(immutable)
    if _is_sealable(model):
        # The seal (#526): frozen columns, deletion policy and the optional database condition.
        specification["seal"] = {
            "fields": [model._meta.get_field(name).column for name in model.seal_fields],
            "allow_delete": bool(model.seal_allows_delete),
            "condition_sql": model.seal_condition_sql or "",
        }
    parent = getattr(model, "seal_parent", None)
    if parent:
        field = model._meta.get_field(parent)
        specification["seal_parent"] = {"column": field.column, "table": field.related_model._meta.db_table}
    if getattr(spec, "expose_api", False) and spec.scope == "organization" and "lifecycle" not in specification:
        # The generic lists page exposed tables by created_at, sysid (#1224).
        specification["list_index"] = True
    specification["guard_version"] = CURRENT_GUARD_VERSION
    specification["columns"] = columns
    return specification


def _is_sealable(model):
    from .models import SealableMixin

    return isinstance(model, type) and issubclass(model, SealableMixin)


class InstallRecordInfrastructure(Operation):
    reversible = True
    reduces_to_sql = True

    def __init__(self, app_label, model_name, specification, replaces=None):
        validate_seal_specification(specification)
        validate_list_index_specification(specification)
        if specification.get("writes", "system") != "system":
            raise ValueError('writes, when present, must be "system" (#576).')
        guard_version = specification.get("guard_version", 1)
        if type(guard_version) is not int or guard_version not in (1, CURRENT_GUARD_VERSION):
            raise ValueError(f"guard_version must be 1 or {CURRENT_GUARD_VERSION}.")
        self.app_label = app_label
        self.model_name = model_name
        self.specification = specification
        # The frozen specification this operation supersedes; backwards reinstalls it.
        self.replaces = replaces

    def guard_version(self) -> int:
        return int(self.specification.get("guard_version", 1))

    def with_guard_version(self, version: int):
        specification = dict(self.specification)
        if version == 1:
            specification.pop("guard_version", None)
        else:
            specification["guard_version"] = version
        return InstallRecordInfrastructure(self.app_label, self.model_name, specification)

    def deconstruct(self):
        kwargs = {"app_label": self.app_label, "model_name": self.model_name, "specification": self.specification}
        if self.replaces is not None:
            kwargs["replaces"] = self.replaces
        return (self.__class__.__name__, [], kwargs)

    def state_forwards(self, app_label, state):
        pass

    def describe(self):
        return f"Install record security for {self.app_label}.{self.model_name}"

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(self.app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        require_postgresql(schema_editor.connection)
        oversized = oversized_identifiers(model)
        if oversized:
            details = ", ".join(f"{name} ({size} bytes)" for name, size in oversized)
            raise ValueError(
                f"{model._meta.label}: infrastructure identifiers longer than {MAX_IDENTIFIER_BYTES} bytes "
                f"would be truncated by PostgreSQL: {details}. Shorten db_table or the db_column of the foreign key."
            )
        self._postgres(schema_editor, model)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if self.replaces is not None:
            # Superseding operation: restore the previous frozen infrastructure, never drop it.
            # Replacing this specification: the listing index goes if only this one had it (#1224).
            previous = InstallRecordInfrastructure(
                self.app_label, self.model_name, self.replaces, replaces=self.specification
            )
            # A column added earlier in this same migration still exists until its AddField is undone,
            # right after: the previous specification may lack it (sk_flows.0009, #1011).
            previous.columns_may_exceed = True
            previous.database_forwards(app_label, schema_editor, from_state, to_state)
            return
        require_postgresql(schema_editor.connection)
        model = from_state.apps.get_model(self.app_label, self.model_name)
        self._postgres_backwards(schema_editor, model)

    def _postgres_backwards(self, editor, model):
        """Remove the infrastructure and leave the table closed to the runtime (fail closed, #306)."""
        table, q = model._meta.db_table, editor.quote_name
        # First, so a failure further down never leaves an unprotected table open.
        editor.execute(f"REVOKE ALL ON skeleton.{q(table)} FROM PUBLIC, skeleton_runtime, skeleton_audit_writer")
        for name in infrastructure_names(table):
            editor.execute(f"DROP TRIGGER IF EXISTS {q(name)} ON skeleton.{q(table)}")
        for kind in ("guard", "audit"):
            editor.execute(f"DROP FUNCTION IF EXISTS skeleton.{q(table + '_sk_' + kind + '_fn')}()")
        for name in POLICY_NAMES:
            editor.execute(f"DROP POLICY IF EXISTS {q(name)} ON skeleton.{q(table)}")
        editor.execute(f"ALTER TABLE skeleton.{q(table)} DISABLE ROW LEVEL SECURITY")
        for field in self._org_refs(model):
            editor.execute(
                f"ALTER TABLE skeleton.{q(table)} DROP CONSTRAINT IF EXISTS {q(table + '_sk_org_' + field.column)}"
            )
            editor.execute(f"DROP INDEX IF EXISTS skeleton.{q(table + '_sk_idx_' + field.column)}")
        editor.execute(f"DROP INDEX IF EXISTS skeleton.{q(list_index_name(table))}")

    def operational(self):
        return is_operational(self.specification)

    def runtime_privileges(self, model):
        if self._append_only(model):
            return {"SELECT"}
        if self.operational():
            return {"SELECT", "INSERT", "UPDATE", "DELETE"}
        return {"SELECT", "INSERT", "UPDATE"}

    def policy_names(self, model):
        """RLS policies this frozen specification installs on ``model``."""
        if self._append_only(model):
            return ("skeleton_audit_select", "skeleton_audit_insert")
        if not is_tenant_model(model):
            return ()
        mode, column = self_discovery_mode(model, self.specification)
        if mode is None:
            return ("skeleton_tenant",)
        return tuple(self_discovery_policies(f"skeleton_{mode}", column))

    def _append_only(self, model):
        return self.specification.get("append_only", model._meta.label_lower == "sk_audit.auditevent")

    def _org_refs(self, model):
        return organization_references(model)

    def _immutable(self, model):
        names = {"sysid"} | set(self.specification.get("immutable_fields", getattr(model, "immutable_fields", ())))
        if is_tenant_model(model):
            names.add("organization_id")
        # The organization slug was frozen here until #765: its frozen specifications list it when immutable.
        if model._meta.label_lower == "sk_tenancy.membership":
            names.add("user_id")
        if self.guard_version() >= 2:
            columns = {field.column for field in model._meta.concrete_fields}
            if "created_at" in columns:
                names.add("created_at")
            if not self.operational() and "created_by" in columns:
                names.add("created_by")
        return sorted(names)

    def _audit_fields(self, model):
        # Personal fields (#189) are redacted in the audit like secrets.
        sensitive = (
            set(self.specification.get("sensitive_fields", ()))
            | set(self.specification.get("personal_fields", ()))
            | SENSITIVE
        )
        declared = self.specification.get("columns")
        fields = {field.column: field for field in model._meta.concrete_fields}
        if declared is not None:
            names = {column["name"] for column in declared}
            if names != set(fields) and not (getattr(self, "columns_may_exceed", False) and names <= set(fields)):
                raise ValueError(
                    f"{model._meta.label}: frozen infrastructure columns must exactly match the historical model."
                )
            return [
                (
                    column["name"],
                    column.get("sensitive", False)
                    or column.get("personal", False)
                    or fields[column["name"]].name in sensitive
                    or column["name"] in sensitive,
                )
                for column in declared
                if fields[column["name"]].name not in MECHANICAL
            ]
        return [
            (field.column, field.name in sensitive or field.column in sensitive)
            for field in model._meta.concrete_fields
            if field.name not in MECHANICAL
        ]

    def _postgres(self, editor, model):
        """Install the frozen protection of one table, in a fixed order (decomposed in #316)."""
        self._drop_audited_triggers_of_operational(editor, model)
        self._install_tenant_foreign_keys(editor, model)
        self._install_list_index(editor, model)
        self._install_guard(editor, model)
        self._install_row_security(editor, model)
        if self._install_grants(editor, model):
            self._install_audit(editor, model)

    def _drop_audited_triggers_of_operational(self, editor, model):
        """Operational tables keep no audit or row trigger of an older specification."""
        q, table = editor.quote_name, model._meta.db_table
        if self.operational():
            for kind in ("guard", "audit"):
                editor.execute(f"DROP TRIGGER IF EXISTS {q(table + '_sk_' + kind)} ON skeleton.{q(table)}")

    def _install_tenant_foreign_keys(self, editor, model):
        """Composite same-organization foreign keys and their indexes."""
        q, table = editor.quote_name, model._meta.db_table
        for field in self._org_refs(model):
            constraint = q(table + "_sk_org_" + field.column)
            target = q(field.related_model._meta.db_table)
            editor.execute(f"ALTER TABLE skeleton.{q(table)} DROP CONSTRAINT IF EXISTS {constraint}")
            editor.execute(
                f"ALTER TABLE skeleton.{q(table)} ADD CONSTRAINT {constraint} FOREIGN KEY (organization_id,{q(field.column)}) REFERENCES skeleton.{target}(organization_id,sysid)"
            )
            editor.execute(
                f"CREATE INDEX IF NOT EXISTS {q(table + '_sk_idx_' + field.column)} ON skeleton.{q(table)} (organization_id,{q(field.column)})"
            )

    def _install_list_index(self, editor, model):
        """The listing index of an exposed table (#1224); it goes away when the specification this one
        replaces had it and this one has not (the table stopped being exposed)."""
        q, table = editor.quote_name, model._meta.db_table
        if self.specification.get("list_index"):
            editor.execute(list_index_sql(table, q))
        elif (self.replaces or {}).get("list_index"):
            editor.execute(f"DROP INDEX IF EXISTS skeleton.{q(list_index_name(table))}")

    def _guard_body(self, editor, model) -> str:
        """The PL/pgSQL body of the identity/revision guard for this kind of table."""
        q = editor.quote_name
        append = self._append_only(model)
        operational = self.operational()
        immutable = " OR ".join(f"NEW.{q(name)} IS DISTINCT FROM OLD.{q(name)}" for name in self._immutable(model))
        tenant_column = self.specification.get("tenant_column") if operational else None
        tenant_guc = "NULLIF(current_setting('skeleton.tenant_id',true),'')"
        operational_guard = (
            f"IF {immutable} THEN RAISE EXCEPTION 'immutable record identity' USING ERRCODE='23514'; END IF;"
        )
        if tenant_column:
            # Global operational table: an INSERT made inside a tenant must target that tenant.
            operational_guard = (
                f"IF TG_OP='INSERT' THEN IF {tenant_guc} IS NOT NULL AND NEW.{q(tenant_column)} IS DISTINCT FROM {tenant_guc}::uuid "
                f"THEN RAISE EXCEPTION 'cross-tenant insert' USING ERRCODE='42501'; END IF; ELSE {operational_guard} END IF;"
            )
        if operational or append:
            guard = (
                operational_guard
                if operational
                else "IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'audit is append only' USING ERRCODE='23514'; END IF; IF NEW.revision <> 1 OR NEW.deleted_at IS NOT NULL OR NEW.deleted_by IS NOT NULL THEN RAISE EXCEPTION 'invalid audit metadata' USING ERRCODE='23514'; END IF;"
            )
            return guard
        # Seal and sealed parent (#526, #528): empty, and the body byte for byte the historical
        # one, for every table whose specification declares neither.
        insert_seal, update_seal = self._seal_guard(editor, model)
        # Empty, and the body byte for byte the historical one, without ``writes: "system"`` (#576).
        system_writes = (
            "IF current_setting('skeleton.system',true) IS DISTINCT FROM 'on' OR "
            f"{tenant_guc} IS NOT NULL THEN RAISE EXCEPTION 'global table requires a system context' "
            "USING ERRCODE='42501'; END IF; "
            if self.specification.get("writes") == "system"
            else ""
        )
        return f"{system_writes}IF TG_OP='DELETE' THEN RAISE EXCEPTION 'physical delete prohibited' USING ERRCODE='23514'; ELSIF TG_OP='INSERT' THEN IF NEW.revision <> 1 THEN RAISE EXCEPTION 'initial revision must be one' USING ERRCODE='23514'; END IF;{insert_seal} ELSE IF {immutable} THEN RAISE EXCEPTION 'immutable record identity' USING ERRCODE='23514'; END IF;{update_seal} IF NEW.revision <> OLD.revision+1 THEN RAISE EXCEPTION 'revision must increment' USING ERRCODE='23514'; END IF; END IF;"

    def _seal_columns(self, model):
        """Validate the frozen seal against the historical model; the frozen column names."""
        seal = self.specification.get("seal")
        if seal is None:
            return None
        columns = {field.column for field in model._meta.concrete_fields}
        missing = [name for name in (*SEAL_COLUMNS, *seal["fields"]) if name not in columns]
        if missing:
            raise ValueError(f"{model._meta.label}: seal columns missing from the historical model: {missing}.")
        return list(seal["fields"])

    def _seal_guard(self, editor, model):
        """PL/pgSQL fragments of the INSERT and UPDATE branches; both empty without a seal or parent."""
        q = editor.quote_name

        def raise_(message):
            return f"RAISE EXCEPTION '{message}' USING ERRCODE='23514';"

        def distinct(columns):
            return " OR ".join(f"NEW.{q(name)} IS DISTINCT FROM OLD.{q(name)}" for name in columns)

        insert_seal = update_seal = ""
        fields = self._seal_columns(model)
        if fields is not None:
            seal = self.specification["seal"]
            invalid = (
                "NEW.sealed_by IS NULL OR NEW.seal_digest IS NULL OR length(NEW.seal_digest) <> 64 "
                "OR NEW.seal_digest ~ '[^0-9a-f]'"
            )
            orphan = (
                f"ELSIF NEW.sealed_by IS NOT NULL OR COALESCE(NEW.seal_digest,'') <> '' THEN {raise_('invalid seal')}"
            )
            condition = seal.get("condition_sql", "")
            check = (
                f" IF NOT COALESCE(({condition}), false) THEN {raise_('seal condition failed')} END IF;"
                if condition
                else ""
            )
            frozen = [*SEAL_COLUMNS, *fields]
            if not seal.get("allow_delete", False):
                frozen += ["deleted_at", "deleted_by"]
            insert_seal = (
                f" IF NEW.sealed_at IS NOT NULL THEN IF {invalid} THEN {raise_('invalid seal')} END IF;{check} "
                f"{orphan} END IF;"
            )
            update_seal = (
                f" IF OLD.sealed_at IS NOT NULL THEN IF {distinct(frozen)} THEN {raise_('sealed record')} END IF; "
                f"ELSIF NEW.sealed_at IS NOT NULL THEN IF {invalid} OR {distinct(fields)} THEN {raise_('invalid seal')} "
                f"END IF;{check} {orphan} END IF;"
            )
        parent = self.specification.get("seal_parent")
        if parent is not None:
            # FOR SHARE: the sealing transaction locks the parent FOR UPDATE, so a child write either
            # waits for the seal and is refused, or commits first and is read by the seal (#528).
            def sealed(alias):
                return (
                    f"(SELECT p.sealed_at FROM skeleton.{q(parent['table'])} p "  # noqa: S608 - DDL from the frozen spec, quoted identifiers
                    f"WHERE p.sysid = {alias}.{q(parent['column'])} FOR SHARE) IS NOT NULL"
                )

            insert_seal += f" IF {sealed('NEW')} THEN {raise_('sealed parent')} END IF;"
            update_seal += f" IF {sealed('NEW')} OR {sealed('OLD')} THEN {raise_('sealed parent')} END IF;"
        return insert_seal, update_seal

    def _install_guard(self, editor, model):
        """The guard function and its BEFORE trigger."""
        q, table = editor.quote_name, model._meta.db_table
        guard = self._guard_body(editor, model)
        operational = self.operational()
        tenant_column = self.specification.get("tenant_column") if operational else None
        function = q(table + "_sk_guard_fn")
        editor.execute(
            f"CREATE OR REPLACE FUNCTION skeleton.{function}() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,skeleton AS $guard$ BEGIN {guard} RETURN NEW; END $guard$"
        )
        editor.execute(f"DROP TRIGGER IF EXISTS {q(table + '_sk_guard')} ON skeleton.{q(table)}")
        events = ("INSERT OR UPDATE" if tenant_column else "UPDATE") if operational else "INSERT OR UPDATE OR DELETE"
        editor.execute(
            f"CREATE TRIGGER {q(table + '_sk_guard')} BEFORE {events} ON skeleton.{q(table)} FOR EACH ROW EXECUTE FUNCTION skeleton.{function}()"
        )
        editor.execute(f"REVOKE ALL ON FUNCTION skeleton.{function}() FROM PUBLIC")

    def _install_row_security(self, editor, model):
        """ENABLE/FORCE RLS and the policies of the table's variant."""
        q, table = editor.quote_name, model._meta.db_table
        append = self._append_only(model)
        tenant = TENANT_PREDICATE
        if append or is_tenant_model(model):
            editor.execute(f"ALTER TABLE skeleton.{q(table)} ENABLE ROW LEVEL SECURITY")
            editor.execute(f"ALTER TABLE skeleton.{q(table)} FORCE ROW LEVEL SECURITY")
            for name in POLICY_NAMES:
                editor.execute(f"DROP POLICY IF EXISTS {q(name)} ON skeleton.{q(table)}")
            mode, column = (None, None) if append else self_discovery_mode(model, self.specification)
            if append:
                editor.execute(
                    f"CREATE POLICY skeleton_audit_select ON skeleton.{q(table)} FOR SELECT TO skeleton_runtime USING ({tenant} OR (organization_id IS NULL AND (current_setting('skeleton.platform_admin',true)='on' OR current_setting('skeleton.platform_auditor',true)='on')))"
                )
                editor.execute(
                    f"CREATE POLICY skeleton_audit_insert ON skeleton.{q(table)} FOR INSERT TO skeleton_audit_writer WITH CHECK ({tenant} OR organization_id IS NULL)"
                )
            elif mode is not None:
                # Self-discovery: read own rows of other tenants; every write checks only the tenant.
                commands = {"r": "SELECT", "a": "INSERT", "w": "UPDATE", "d": "DELETE"}
                for name, (command, _, using, check) in self_discovery_policies(f"skeleton_{mode}", column).items():
                    clauses = []
                    if using:
                        clauses.append(f"USING ({using})")
                    if check:
                        clauses.append(f"WITH CHECK ({check})")
                    editor.execute(
                        f"CREATE POLICY {name} ON skeleton.{q(table)} FOR {commands[command]} TO skeleton_runtime "
                        + " ".join(clauses)
                    )
            else:
                editor.execute(
                    f"CREATE POLICY skeleton_tenant ON skeleton.{q(table)} FOR ALL TO skeleton_runtime USING ({tenant}) WITH CHECK ({tenant})"
                )

    def _install_grants(self, editor, model) -> bool:
        """Runtime privileges; False when the table carries no row audit."""
        q, table = editor.quote_name, model._meta.db_table
        append = self._append_only(model)
        operational = self.operational()
        editor.execute(f"REVOKE ALL ON skeleton.{q(table)} FROM PUBLIC, skeleton_runtime")
        privileges = "SELECT" if append else "SELECT,INSERT,UPDATE,DELETE" if operational else "SELECT,INSERT,UPDATE"
        editor.execute(f"GRANT {privileges} ON skeleton.{q(table)} TO skeleton_runtime")
        if append:
            editor.execute(f"GRANT INSERT ON skeleton.{q(table)} TO skeleton_audit_writer")
            return False
        if operational:
            editor.execute(f"DROP FUNCTION IF EXISTS skeleton.{q(table + '_sk_audit_fn')}()")
            return False
        return True

    def _install_audit(self, editor, model):
        """The audit function owned by the audit writer and its AFTER trigger."""
        q, table = editor.quote_name, model._meta.db_table
        fields = self._audit_fields(model)
        build = []
        for column, sensitive in fields:
            old = "to_jsonb('[REDACTED]'::text)" if sensitive else f"old_data->{_lit(column)}"
            new = "to_jsonb('[REDACTED]'::text)" if sensitive else f"new_data->{_lit(column)}"
            build.append(
                f"IF TG_OP <> 'UPDATE' OR (old_data->{_lit(column)}) IS DISTINCT FROM (new_data->{_lit(column)}) THEN changes := changes || jsonb_build_object({_lit(column)},jsonb_build_object('old',CASE WHEN TG_OP='INSERT' THEN NULL ELSE {old} END,'new',CASE WHEN TG_OP='DELETE' THEN NULL ELSE {new} END,'redacted',{'true' if sensitive else 'false'})); END IF;"
            )
        org = "(record_data->>'organization_id')::uuid" if is_tenant_model(model) else "NULL"
        pk_expression = (
            "gen_random_uuid()" if self.guard_version() >= 2 else "md5(random()::text || clock_timestamp()::text)::uuid"
        )
        function = q(table + "_sk_audit_fn")
        editor.execute(f"""CREATE OR REPLACE FUNCTION skeleton.{function}() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,skeleton AS $audit$
            DECLARE old_data jsonb; new_data jsonb; record_data jsonb; changes jsonb := '{{}}'::jsonb; operation text;
            BEGIN
            IF TG_OP <> 'INSERT' THEN old_data := to_jsonb(OLD); END IF;
            IF TG_OP <> 'DELETE' THEN new_data := to_jsonb(NEW); END IF;
            record_data := COALESCE(new_data,old_data);
            {" ".join(build)}
            IF TG_OP='UPDATE' AND changes='{{}}'::jsonb THEN RETURN NEW; END IF;
            operation := CASE WHEN TG_OP='INSERT' THEN 'create' WHEN TG_OP='DELETE' THEN 'hard_delete'
                WHEN old_data->>'deleted_at' IS NULL AND new_data->>'deleted_at' IS NOT NULL THEN 'soft_delete'
                WHEN old_data->>'deleted_at' IS NOT NULL AND new_data->>'deleted_at' IS NULL THEN 'restore' ELSE 'update' END;
            INSERT INTO skeleton.sk_audit_auditevent
            (sysid,created_at,updated_at,created_by,updated_by,deleted_by,deleted_at,revision,organization_id,table_name,model_label,record_sysid,record_revision,operation,actor_sysid,request_id,source,db_principal,changes)
            VALUES ({pk_expression},clock_timestamp(),clock_timestamp(),
            NULLIF(current_setting('skeleton.user_id',true),'')::uuid,NULLIF(current_setting('skeleton.user_id',true),'')::uuid,NULL,NULL,1,
            {org},{_lit(table)},{_lit(model._meta.label_lower)},(record_data->>'sysid')::uuid,(record_data->>'revision')::bigint,operation,
            NULLIF(current_setting('skeleton.user_id',true),'')::uuid,NULLIF(current_setting('skeleton.request_id',true),'')::uuid,
            COALESCE(NULLIF(current_setting('skeleton.source',true),''),'sql:unattributed'),session_user,changes);
            RETURN COALESCE(NEW,OLD); END $audit$""")  # noqa: S608 - DDL from the frozen spec, identifiers quoted by quote_name
        # Ownership transfer requires schema CREATE briefly; owner is an offline privileged role.
        editor.execute("GRANT CREATE ON SCHEMA skeleton TO skeleton_audit_writer")
        editor.execute(f"ALTER FUNCTION skeleton.{function}() OWNER TO skeleton_audit_writer")
        editor.execute("REVOKE CREATE ON SCHEMA skeleton FROM skeleton_audit_writer")
        editor.execute(f"REVOKE ALL ON FUNCTION skeleton.{function}() FROM PUBLIC, skeleton_runtime")
        editor.execute(f"DROP TRIGGER IF EXISTS {q(table + '_sk_audit')} ON skeleton.{q(table)}")
        editor.execute(
            f"CREATE TRIGGER {q(table + '_sk_audit')} AFTER INSERT OR UPDATE OR DELETE ON skeleton.{q(table)} FOR EACH ROW EXECUTE FUNCTION skeleton.{function}()"
        )


class UpgradeRecordGuards(Operation):
    """Reinstall the guard and audit functions of frozen tables at a newer ``guard_version`` (#880).

    Reads only the historical ``InstallRecordInfrastructure`` from each model's explicit
    ``source_migration`` and the migration's historical model state; never inspects live models
    or the editable catalog.
    """

    reversible = True
    reduces_to_sql = True

    def __init__(self, app_label, models, *, guard_version=CURRENT_GUARD_VERSION, previous_version=1):
        if type(guard_version) is not int or guard_version not in (1, CURRENT_GUARD_VERSION):
            raise ValueError(f"guard_version must be 1 or {CURRENT_GUARD_VERSION}.")
        if type(previous_version) is not int or previous_version not in (1, CURRENT_GUARD_VERSION):
            raise ValueError(f"previous_version must be 1 or {CURRENT_GUARD_VERSION}.")
        self.app_label = app_label
        self.models = [(model_name, tuple(source)) for model_name, source in models]
        self.guard_version = guard_version
        self.previous_version = previous_version

    def deconstruct(self):
        kwargs = {
            "app_label": self.app_label,
            "models": [(model_name, source) for model_name, source in self.models],
            "guard_version": self.guard_version,
        }
        if self.previous_version != 1:
            kwargs["previous_version"] = self.previous_version
        return (self.__class__.__name__, [], kwargs)

    def state_forwards(self, app_label, state):
        pass

    def describe(self):
        return f"Upgrade record guards for {self.app_label} to version {self.guard_version}"

    def _source_operation(self, loader, model_name, source_node):
        migration = loader.disk_migrations[source_node]
        target = (self.app_label, model_name.lower())
        found = None
        for operation in migration.operations:
            if (
                isinstance(operation, InstallRecordInfrastructure)
                and (operation.app_label, operation.model_name.lower()) == target
            ):
                found = operation
        if found is None:
            raise ValueError(f"{self.app_label}.{model_name}: InstallRecordInfrastructure not found in {source_node}.")
        return found

    def _apply(self, schema_editor, state, version):
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        for model_name, source_node in self.models:
            model = state.apps.get_model(self.app_label, model_name)
            if not self.allow_migrate_model(schema_editor.connection.alias, model):
                continue
            require_postgresql(schema_editor.connection)
            operation = self._source_operation(loader, model_name, source_node).with_guard_version(version)
            operation._install_guard(schema_editor, model)
            if not (operation._append_only(model) or operation.operational()):
                operation._install_audit(schema_editor, model)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        self._apply(schema_editor, to_state, self.guard_version)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        self._apply(schema_editor, from_state, self.previous_version)


class RemoveRecordInfrastructure(Operation):
    """Remove a table's record infrastructure right before its ``DeleteModel`` (#1034).

    ``DROP TABLE`` takes the triggers and policies with it but would leave the guard and audit
    functions, which the schema check reports as unclassified. ``specification`` is the frozen
    one of the table (with its ``guard_version``): backwards reinstalls it after the table is
    recreated, and ``frozen_operations`` forgets the table from this migration on.
    """

    reversible = True
    reduces_to_sql = True

    def __init__(self, app_label, model_name, specification):
        self.app_label = app_label
        self.model_name = model_name
        self.specification = specification
        self.install = InstallRecordInfrastructure(app_label, model_name, specification)

    def deconstruct(self):
        kwargs = {"app_label": self.app_label, "model_name": self.model_name, "specification": self.specification}
        return (self.__class__.__name__, [], kwargs)

    def state_forwards(self, app_label, state):
        pass

    def describe(self):
        return f"Remove record security of {self.app_label}.{self.model_name}"

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(self.app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        # Triggers, guard and audit functions, policies and tenant constraints (fail closed first).
        self.install.database_backwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        self.install.database_forwards(app_label, schema_editor, from_state, to_state)


class InstallSearchIndex(Operation):
    """Full-text index of ``fields`` and the picker index of ``label`` (#180, #181).

    The fields are frozen in the migration; the deployment check compares the installed index
    with the current ``TableSpec.search_fields``. The label index is trigram (``gin_trgm_ops``)
    when ``pg_trgm`` is installed and ``text_pattern_ops`` (prefix) otherwise.
    """

    reversible = True
    reduces_to_sql = True

    def __init__(self, app_label, model_name, fields, label=None):
        self.app_label = app_label
        self.model_name = model_name
        self.fields = tuple(fields)
        self.label = label

    def deconstruct(self):
        kwargs = {"app_label": self.app_label, "model_name": self.model_name, "fields": list(self.fields)}
        if self.label is not None:
            kwargs["label"] = self.label
        return (self.__class__.__name__, [], kwargs)

    def state_forwards(self, app_label, state):
        pass

    def describe(self):
        return f"Install the search index of {self.app_label}.{self.model_name}"

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        from skeleton.common.search_sql import label_sql, vector_sql

        model = to_state.apps.get_model(self.app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        require_postgresql(schema_editor.connection)
        table, q = model._meta.db_table, schema_editor.quote_name
        schema_editor.execute(
            f"CREATE INDEX IF NOT EXISTS {q(table + '_sk_search')} ON skeleton.{q(table)} "
            f"USING gin ({vector_sql(model, self.fields, qualified=False)})"
        )
        if self.label is None:
            return
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
            trigram = cursor.fetchone() is not None
        expression = label_sql(model, self.label, qualified=False)
        method = f"gin ({expression} gin_trgm_ops)" if trigram else f"btree ({expression} text_pattern_ops)"
        schema_editor.execute(
            f"CREATE INDEX IF NOT EXISTS {q(table + '_sk_label')} ON skeleton.{q(table)} USING {method}"
        )

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(self.app_label, self.model_name)
        require_postgresql(schema_editor.connection)
        table, q = model._meta.db_table, schema_editor.quote_name
        for suffix in ("_sk_search", "_sk_label"):
            schema_editor.execute(f"DROP INDEX IF EXISTS skeleton.{q(table + suffix)}")


class InstallSearchFragmentIndex(Operation):
    """Índice GIN de fragmentos sobre campos congelados, separado do vetor histórico (#1361)."""

    reversible = True
    reduces_to_sql = True

    def __init__(self, app_label, model_name, fields, *, individual=False):
        self.app_label = app_label
        self.model_name = model_name
        self.fields = tuple(fields)
        self.individual = individual

    def state_forwards(self, app_label, state):
        pass

    def describe(self):
        return f"Install fragment search on {self.app_label}.{self.model_name}"

    def _indexes(self, state):
        from skeleton.common.search_sql import fragment_sql, label_sql

        model = state.apps.get_model(self.app_label, self.model_name)
        table = model._meta.db_table
        if self.individual:
            for field in self.fields:
                yield model, f"{table}_{field}_sk_trgm", label_sql(model, field, qualified=False)
        else:
            yield model, f"{table}_sk_fragment", fragment_sql(model, self.fields, qualified=False)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        require_postgresql(schema_editor.connection)
        q = schema_editor.quote_name
        for model, name, expression in self._indexes(to_state):
            if self.allow_migrate_model(schema_editor.connection.alias, model):
                schema_editor.execute(
                    f"CREATE INDEX {q(name)} ON skeleton.{q(model._meta.db_table)} "
                    f"USING gin ({expression} public.gin_trgm_ops)"
                )

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        require_postgresql(schema_editor.connection)
        for model, name, _ in self._indexes(from_state):
            if self.allow_migrate_model(schema_editor.connection.alias, model):
                schema_editor.execute(f"DROP INDEX IF EXISTS skeleton.{schema_editor.quote_name(name)}")
