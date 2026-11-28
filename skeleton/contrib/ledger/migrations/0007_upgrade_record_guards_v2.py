from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('skeleton_ledger', '0006_idempotency_scope'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='skeleton_ledger',
            models=[
                ('account', ('skeleton_ledger', '0002_chart_of_accounts')),
                ('accountbinding', ('skeleton_ledger', '0002_chart_of_accounts')),
                ('book', ('skeleton_ledger', '0001_initial')),
                ('costcenter', ('skeleton_ledger', '0002_chart_of_accounts')),
                ('entry', ('skeleton_ledger', '0003_entries')),
                ('entryline', ('skeleton_ledger', '0003_entries')),
                ('recurringtitle', ('skeleton_ledger', '0006_idempotency_scope')),
                ('settlement', ('skeleton_ledger', '0004_titles')),
                ('title', ('skeleton_ledger', '0005_recurrences')),
            ],
            guard_version=2,
        ),
    ]
