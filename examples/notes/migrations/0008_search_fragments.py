from django.db import migrations

from skeleton.common.migration_operations import InstallSearchFragmentIndex


class Migration(migrations.Migration):
    dependencies = [("example_notes", "0007_record_infrastructure"), ("sk_system", "0025_require_pg_trgm")]

    operations = [
        InstallSearchFragmentIndex("example_notes", "note", ["code", "title"], individual=False),
    ]
