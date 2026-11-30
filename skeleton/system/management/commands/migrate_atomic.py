"""``migrate`` with every pending migration in one transaction (#1000).

Django gives each migration its own transaction on PostgreSQL: when the k-th fails, the k-1 before
it stay applied and the database is half migrated. Here the whole ``migrate`` runs inside one
``transaction.atomic()``: each migration becomes a savepoint, and a failure anywhere rolls back every
schema change, every data change and every row of ``django_migrations``, leaving the database
exactly as it was. The deployment agent uses it when every pending migration is atomic.

Between two migrations the command puts back what one migration could leak into the next, as the
commit of its own transaction would have:

- the context settings (``skeleton.system``, ``skeleton.tenant_id``...) a migration set with ``SET
  LOCAL`` (they survive ``RELEASE SAVEPOINT``), so the system context of one never widens another;
- the deferred constraints: their pending checks run (``SET CONSTRAINTS ALL IMMEDIATE``, as the
  commit would), so a later ``ALTER TABLE`` never meets "pending trigger events", and they are
  deferred again afterwards.
"""

from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as MigrateCommand
from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor

from skeleton.tenancy.context import CONTEXT_SETTINGS

LOCK_TIMEOUT_S = 60
# Held for the whole transaction: a new primary of a cluster never decides about a lost primary's
# update while these migrations may still run (#1001). The same value is in deployment_agent.coordination.
MIGRATION_LOCK_KEY = 0x736B5F6D69677261  # "sk_migra"


def blocking_migrations(connection) -> list[str]:
    """The pending migrations that cannot run inside one transaction (``atomic = False``)."""
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    if any(backwards for _, backwards in plan):
        raise CommandError("backwards_migration_forbidden")
    return [f"{migration.app_label}.{migration.name}" for migration, _ in plan if not migration.atomic]


def session_settings(cursor) -> dict[str, str]:
    """The context settings as they are now (custom settings never show in ``pg_settings``)."""
    cursor.execute("SELECT " + ", ".join("current_setting(%s, true)" for _ in CONTEXT_SETTINGS), CONTEXT_SETTINGS)
    return {name: value or "" for name, value in zip(CONTEXT_SETTINGS, cursor.fetchone(), strict=True)}


class Command(MigrateCommand):
    help = "Apply every pending migration in one transaction: a failure leaves the database as it was."

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument(
            "--lock-timeout",
            type=int,
            default=LOCK_TIMEOUT_S,
            help="Seconds a migration waits for a lock before the whole run fails and rolls back.",
        )

    def handle(self, *args, **options):
        if options.get("app_label") or options.get("migration_name"):
            raise CommandError("migrate_atomic applies every pending migration; it takes no target.")
        if options.get("fake") or options.get("fake_initial") or options.get("prune") or options.get("plan"):
            raise CommandError("migrate_atomic does not fake, prune or only plan migrations.")
        if options["lock_timeout"] <= 0:
            raise CommandError("--lock-timeout must be positive.")
        connection = connections[options["database"]]
        blocking = blocking_migrations(connection)
        if blocking:
            raise CommandError(f"non_atomic_migration: {', '.join(blocking)}")
        with transaction.atomic(using=connection.alias):
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('lock_timeout', %s, true)", [f"{options['lock_timeout']}s"])
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [MIGRATION_LOCK_KEY])
                self._settings = session_settings(cursor)
            self._connection = connection
            super().handle(*args, **options)

    def migration_progress_callback(self, action, migration=None, fake=False):
        if action == "apply_success" and not fake:
            self._between_migrations()
        super().migration_progress_callback(action, migration, fake)

    def _between_migrations(self) -> None:
        """What the commit of the migration's own transaction would have left (see the module)."""
        with self._connection.cursor() as cursor:
            for name, setting in session_settings(cursor).items():
                start = self._settings[name]
                if setting != start:
                    cursor.execute("SELECT set_config(%s, %s, true)", [name, start])
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
            # Deferrable constraints that start immediate go back to immediate; the rest stay deferred.
            cursor.execute(
                "SELECT quote_ident(n.nspname) || '.' || quote_ident(c.conname) FROM pg_constraint c "
                "JOIN pg_namespace n ON n.oid = c.connamespace "
                "WHERE c.condeferrable AND NOT c.condeferred AND n.nspname = ANY(current_schemas(false))"
            )
            immediate = [row[0] for row in cursor.fetchall()]
            if immediate:
                cursor.execute(f"SET CONSTRAINTS {', '.join(immediate)} IMMEDIATE")  # noqa: S608 - quote_ident'ed names
