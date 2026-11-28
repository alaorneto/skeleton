from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_jobs', '0004_job_operation_indexes'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_jobs',
            models=[
                ('job', ('sk_jobs', '0001_initial')),
                ('workerheartbeat', ('sk_jobs', '0002_worker_heartbeat')),
            ],
            guard_version=2,
        ),
    ]
