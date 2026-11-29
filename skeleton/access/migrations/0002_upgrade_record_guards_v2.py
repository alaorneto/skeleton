from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_access', '0001_initial'),
        ('sk_audit', '0002_record_infrastructure'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_access',
            models=[
                ('AccessGroup', ('sk_audit', '0002_record_infrastructure')),
                ('GroupMember', ('sk_audit', '0002_record_infrastructure')),
                ('GroupRole', ('sk_audit', '0002_record_infrastructure')),
                ('MemberRole', ('sk_audit', '0002_record_infrastructure')),
                ('RecordGrant', ('sk_audit', '0002_record_infrastructure')),
                ('Role', ('sk_audit', '0002_record_infrastructure')),
                ('TablePermission', ('sk_audit', '0002_record_infrastructure')),
            ],
            guard_version=2,
        ),
    ]
