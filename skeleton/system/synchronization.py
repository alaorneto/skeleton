import json
from pathlib import Path

from django.apps import apps
from django.db import connections, router, transaction
from django.utils.translation import gettext

from skeleton.tenancy.context import system_context

from .app_registry import CORE_APP_LABELS
from .registry import all_specs


def technical_manifest():
    return json.loads(Path(__file__).with_name("technical_tables.json").read_text())


def physical_tables(connection):
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='skeleton' ORDER BY tablename")
        return [row[0] for row in cursor.fetchall()]


# Same columns as Django's PostgreSQL get_table_description(), for every table of the schema at
# once. The type comes from pg_attribute instead of a "SELECT * ... LIMIT 1" per table; like the
# result description of that SELECT, a domain resolves to its base type, through nested domains.
_COLUMNS = """
    SELECT c.relname, a.attname,
           CASE WHEN t.typtype <> 'd' THEN a.atttypid ELSE (
               WITH RECURSIVE chain (oid, typtype, typbasetype) AS (
                   SELECT t.oid, t.typtype, t.typbasetype
                   UNION ALL
                   SELECT b.oid, b.typtype, b.typbasetype FROM pg_type b JOIN chain ON b.oid = chain.typbasetype
                   WHERE chain.typtype = 'd'
               )
               SELECT oid FROM chain WHERE typtype <> 'd'
           ) END,
           NOT (a.attnotnull OR (t.typtype = 'd' AND t.typnotnull)),
           pg_get_expr(ad.adbin, ad.adrelid),
           CASE WHEN co.collname = 'default' THEN NULL ELSE co.collname END,
           a.attidentity != '',
           col_description(a.attrelid, a.attnum)
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_type t ON t.oid = a.atttypid
    LEFT JOIN pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
    LEFT JOIN pg_collation co ON co.oid = a.attcollation
    WHERE c.relnamespace = %s::regnamespace AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY c.relname, a.attnum
"""
_PRIMARY_KEYS = """
    SELECT c.relname, a.attname
    FROM pg_constraint k
    JOIN pg_class c ON c.oid = k.conrelid
    JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey)
    WHERE k.contype = 'p' AND c.relnamespace = %s::regnamespace
"""


def describe_tables(connection, schema="skeleton"):
    """Columns (Django ``FieldInfo``, in column order) and primary key columns of every table.

    Two catalog queries for the whole schema, where ``get_table_description()`` and
    ``get_constraints()`` take about four per table. ``tests/integration/test_table_catalog_sync.py``
    compares both on every table of the schema.
    """
    from django.db.backends.postgresql.introspection import FieldInfo

    columns, primary = {}, {}
    with connection.cursor() as cursor:
        cursor.execute(_COLUMNS, [schema])
        for table, name, type_code, null_ok, default, collation, is_autofield, comment in cursor.fetchall():
            columns.setdefault(table, []).append(
                FieldInfo(name, type_code, None, None, None, None, null_ok, default, collation, is_autofield, comment)
            )
        cursor.execute(_PRIMARY_KEYS, [schema])
        for table, name in cursor.fetchall():
            primary.setdefault(table, set()).add(name)
    return {table: (columns.get(table, []), primary.get(table, set())) for table in columns}


def _reconcile(model, record, lookup, physical, defaults, using):
    """Create the catalog row or update its physical attributes; human texts are kept.

    ``record`` is the existing row for ``lookup`` (None when there is none), read once per
    synchronization by ``_existing`` instead of one query per table and per column.
    """
    if record is None:
        record = model(**lookup, **defaults, **physical)
        record.save(using=using)
    else:
        changed = set()
        for name, value in physical.items():
            if getattr(record, name) != value:
                setattr(record, name, value)
                changed.add(name)
        if changed:
            record.save(using=using, update_fields=changed)
    return record


def _existing(queryset, key):
    """Rows of the catalog by ``key``, in the order ``.first()`` would pick them."""
    rows = {}
    for record in queryset if queryset.ordered else queryset.order_by("pk"):
        rows.setdefault(key(record), []).append(record)
    return rows


def _installed_model(model):
    try:
        return apps.get_model(model._meta.app_label, model._meta.model_name)
    except LookupError:
        return None


def sync_table_catalog(*, using="default", apps_registry=None):
    from skeleton.tenancy.models import Organization

    from .models import FieldDefinition, TableDefinition

    registry = apps_registry or apps
    connection = connections[using]
    if connection.vendor != "postgresql":
        raise ValueError("The table catalog requires PostgreSQL (skeleton.E025).")
    if not router.allow_migrate_model(using, TableDefinition):
        return {"tables": 0, "fields": 0}
    names = physical_tables(connection)
    if TableDefinition._meta.db_table not in names or FieldDefinition._meta.db_table not in names:
        return {"tables": 0, "fields": 0}
    schema = "skeleton"
    specs = {spec.model._meta.db_table: spec for spec in all_specs()}
    from .retained_schema import load_retained_contracts

    retained_specs, _ = load_retained_contracts()
    for spec in retained_specs:
        if spec.model._meta.db_table in specs:
            raise ValueError("Retained schema overlaps an installed model.")
        specs[spec.model._meta.db_table] = spec
    technical = technical_manifest()
    known = {}
    for model in registry.get_models(include_auto_created=True):
        if not model._meta.proxy and not model._meta.swapped:
            if registry is not apps and model._meta.auto_created:
                # Historical m2m tables take DEFAULT_AUTO_FIELD, not their app's default_auto_field
                # (auth uses AutoField): describe them with the installed model when it exists.
                model = _installed_model(model) or model
            known.setdefault(model._meta.db_table, model)
    for spec in retained_specs:
        known[spec.model._meta.db_table] = spec.model
    field_count = 0
    layout = describe_tables(connection, schema)
    with system_context(reason="migrate:catalog", using=using):
        # Two reads for the whole catalog; the loop below only writes what changed.
        existing_tables = _existing(
            TableDefinition.all_objects.using(using).filter(database_alias=using, schema_name=schema),
            lambda record: record.db_table,
        )
        existing_fields = _existing(
            FieldDefinition.all_objects.using(using).filter(table__database_alias=using, table__schema_name=schema),
            lambda record: record.table_id,
        )
        for name in names:
            model, spec = known.get(name), specs.get(name)
            is_owned = spec is not None
            origin = (
                "core"
                if is_owned and model and model._meta.app_label in CORE_APP_LABELS
                else "application"
                if is_owned
                else "framework"
                if name in technical and (name.startswith("django_") or name.startswith("auth_"))
                else "third_party"
                if name in technical
                else "unclassified"
            )
            scope = spec.scope if spec else "technical"
            fields = {field.column: field for field in model._meta.concrete_fields} if model else {}
            uuid_managed = bool(
                model and model._meta.pk.get_internal_type() == "UUIDField" and model._meta.pk.name == "sysid"
            )
            # From the spec's model: historical models (post_migrate) do not keep class attributes.
            operational = bool(spec and getattr(spec.model, "lifecycle", None) == "operational")
            base_class = (
                "OperationalRecord"
                if is_owned and operational
                else "SecuredRecord"
                if is_owned and any(f.name == "visibility" for f in model._meta.fields)
                else "OrganizationRecord"
                if is_owned and scope == "organization"
                else "SystemRecord"
                if is_owned
                else ""
            )
            table = _reconcile(
                TableDefinition,
                next(iter(existing_tables.get(name, ())), None),
                {"database_alias": using, "schema_name": schema, "db_table": name},
                {
                    "model_label": model._meta.label_lower if model else None,
                    "origin": origin,
                    "scope": scope,
                    "base_class": base_class,
                    "uuid_managed": uuid_managed,
                    "soft_delete": is_owned and not operational,
                    "audit_mode": "append_only"
                    if model and model._meta.label_lower == "sk_audit.auditevent"
                    else "operational"
                    if is_owned and operational
                    else "trigger"
                    if is_owned
                    else "library"
                    if name in technical
                    else "none",
                    "api_exposed": bool(spec and spec.expose_api),
                    "available": True,
                },
                {
                    "label": spec.label or str(model._meta.verbose_name)
                    if spec
                    else str(model._meta.verbose_name)
                    if model
                    else name,
                    "description": spec.description
                    if spec
                    else technical.get(name, gettext("Tabela física sem classificação; requer revisão.")),
                },
                using,
            )
            description, primary_columns = layout.get(name, ([], set()))
            seen = []
            table_fields = existing_fields.get(table.pk, [])
            by_column = {}
            for record in table_fields:
                by_column.setdefault(record.column, record)
            for column in description:
                field = fields.get(column.name)
                seen.append(column.name)
                type_name = (
                    field.get_internal_type()
                    if field
                    else connection.introspection.get_field_type(column.type_code, column)
                )
                sensitive = bool(spec and field and field.name in spec.sensitive_fields)
                _reconcile(
                    FieldDefinition,
                    by_column.get(column.name),
                    {"table": table, "column": column.name},
                    {
                        "name": field.name if field else column.name,
                        "type_name": type_name,
                        "nullable": column.null_ok,
                        "primary_key": column.name in primary_columns,
                        "relation_target": field.related_model._meta.label_lower
                        if field and field.is_relation
                        else None,
                        "sensitive": sensitive,
                        "available": True,
                    },
                    {"label": str(field.verbose_name) if field else column.name, "description": ""},
                    using,
                )
                field_count += 1
            for missing in table_fields:
                if missing.available and missing.column not in seen:
                    missing.available = False
                    missing.save(using=using, update_fields={"available"})
        for db_table, records in existing_tables.items():
            if db_table in names:
                continue
            for missing in records:
                if not missing.available:
                    continue
                missing.available = False
                missing.save(using=using, update_fields={"available"})
                for field in existing_fields.get(missing.pk, []):
                    if field.available:
                        field.available = False
                        field.save(using=using, update_fields={"available"})
        organization_ids = (
            list(
                Organization.all_objects.using(using)
                .filter(is_active=True, deleted_at__isnull=True)
                .values_list("sysid", flat=True)
            )
            if Organization._meta.db_table in names
            else []
        )

        def reconcile():
            from skeleton.access.profiles import reconcile_app_profiles
            from skeleton.access.services import reconcile_builtin_roles

            for organization_id in organization_ids:
                reconcile_builtin_roles(organization_id=organization_id, using=using)
                # An updated app may have changed its profiles (#1059): one transaction per organization.
                reconcile_app_profiles(organization_id=organization_id, using=using)

        transaction.on_commit(reconcile, using=using)
    return {"tables": len(names), "fields": field_count}


def post_migrate_catalog(sender, using, apps, **kwargs):
    if sender.label == "sk_system":
        sync_table_catalog(using=using, apps_registry=apps)
        from .bundled import sync_bundled_components
        from .models import ComponentInstallation

        tables = physical_tables(connections[using])
        if ComponentInstallation._meta.db_table in tables:
            sync_bundled_components(using=using)
        from .models import InstanceIdentity

        if InstanceIdentity._meta.db_table in tables:
            from .instance_identity import ensure_instance_identity

            ensure_instance_identity(using=using)  # The single identity row of this base (#708).
