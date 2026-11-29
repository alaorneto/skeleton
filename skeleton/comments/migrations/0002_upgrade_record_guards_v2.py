from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_comments', '0001_initial'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_comments',
            models=[
                ('comment', ('sk_comments', '0001_initial')),
            ],
            guard_version=2,
        ),
    ]
