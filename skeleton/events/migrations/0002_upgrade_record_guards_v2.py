from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_events', '0001_initial'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_events',
            models=[
                ('domainevent', ('sk_events', '0001_initial')),
            ],
            guard_version=2,
        ),
    ]
