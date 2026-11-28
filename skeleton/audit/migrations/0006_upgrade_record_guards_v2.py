from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_audit', '0005_audit_indexes'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_audit',
            models=[
                ('AuditEvent', ('sk_audit', '0004_platform_auditor')),
            ],
            guard_version=2,
        ),
    ]
