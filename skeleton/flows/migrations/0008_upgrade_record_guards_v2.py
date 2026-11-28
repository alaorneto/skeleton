from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_flows', '0007_form_retention'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_flows',
            models=[
                ('flowabsence', ('sk_flows', '0006_absences')),
                ('flowactivity', ('sk_flows', '0001_initial')),
                ('flowdefinition', ('sk_flows', '0001_initial')),
                ('flowdraft', ('sk_flows', '0002_flow_drafts')),
                ('flowinstance', ('sk_flows', '0007_form_retention')),
                ('flowsteprun', ('sk_flows', '0001_initial')),
                ('flowsubmission', ('sk_flows', '0007_form_retention')),
                ('flowtask', ('sk_flows', '0003_task_self_discovery')),
            ],
            guard_version=2,
        ),
    ]
