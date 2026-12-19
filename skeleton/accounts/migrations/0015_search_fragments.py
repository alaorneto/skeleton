from django.db import migrations

from skeleton.common.migration_operations import InstallSearchFragmentIndex


class Migration(migrations.Migration):
    dependencies = [("sk_accounts", "0014_upgrade_record_guards_v2"), ("sk_system", "0025_require_pg_trgm")]

    operations = [
        InstallSearchFragmentIndex("sk_accounts", "user", ["email", "first_name", "last_name"], individual=True),
        InstallSearchFragmentIndex("sk_accounts", "userprofile", ["display_name"], individual=True),
    ]
