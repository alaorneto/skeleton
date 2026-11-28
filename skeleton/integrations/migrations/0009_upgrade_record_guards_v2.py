from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_integrations', '0008_remote_instances'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_integrations',
            models=[
                ('apitoken', ('sk_integrations', '0007_platform_tokens')),
                ('apitokenactivity', ('sk_integrations', '0005_api_token_activity')),
                ('remoteinstanceconnection', ('sk_integrations', '0008_remote_instances')),
                ('webhookdelivery', ('sk_integrations', '0003_delivery_resend')),
                ('webhookendpoint', ('sk_integrations', '0001_initial')),
                ('webhookendpointhealth', ('sk_integrations', '0002_delivery')),
            ],
            guard_version=2,
        ),
    ]
