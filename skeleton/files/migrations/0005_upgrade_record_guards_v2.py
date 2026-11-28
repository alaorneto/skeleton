from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_files', '0004_storage_locations'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_files',
            models=[
                ('attachment', ('sk_files', '0001_initial')),
                ('organizationstorage', ('sk_files', '0004_storage_locations')),
                ('storagelocation', ('sk_files', '0004_storage_locations')),
                ('storagequota', ('sk_files', '0002_storage_quota')),
                ('storageusage', ('sk_files', '0002_storage_quota')),
            ],
            guard_version=2,
        ),
    ]
