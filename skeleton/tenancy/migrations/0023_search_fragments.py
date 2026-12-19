from django.db import migrations

from skeleton.common.migration_operations import InstallSearchFragmentIndex


class Migration(migrations.Migration):
    dependencies = [("sk_tenancy", "0022_invitation_name"), ("sk_system", "0025_require_pg_trgm")]

    operations = [
        InstallSearchFragmentIndex("sk_tenancy", "organization", ["name", "slug"], individual=True),
    ]
