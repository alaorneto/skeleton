from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_insights', '0001_initial'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_insights',
            models=[
                ('instancemetric', ('sk_insights', '0001_initial')),
                ('organizationsnapshot', ('sk_insights', '0001_initial')),
            ],
            guard_version=2,
        ),
    ]
