"""A instalação da extensão é responsabilidade do operador (#1360)."""

from django.db import migrations


def require_pg_trgm(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm' AND extnamespace = 'public'::regnamespace")
        if not cursor.fetchone():
            raise RuntimeError(
                "pg_trgm ausente em public. Rode o bloco do pg_trgm de deploy/postgres/bootstrap.sql "
                "como operador e repita migrate."
            )


class Migration(migrations.Migration):
    dependencies = [("sk_system", "0024_recent_access")]
    operations = [migrations.RunPython(require_pg_trgm, migrations.RunPython.noop)]
