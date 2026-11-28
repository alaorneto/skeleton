from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_notifications', '0012_announcements'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_notifications',
            models=[
                ('instancenotificationsetting', ('sk_notifications', '0009_instance_settings')),
                ('instancenotificationtext', ('sk_notifications', '0009_instance_settings')),
                ('notification', ('sk_notifications', '0001_initial')),
                ('notificationdelivery', ('sk_notifications', '0004_delivery')),
                ('notificationrecipient', ('sk_notifications', '0008_recipient_text')),
                ('organizationnotificationsetting', ('sk_notifications', '0010_organization_settings')),
                ('organizationnotificationtext', ('sk_notifications', '0010_organization_settings')),
                ('platformannouncement', ('sk_notifications', '0012_announcements')),
                ('platformnotification', ('sk_notifications', '0011_platform_notifications')),
                ('platformnotificationrecipient', ('sk_notifications', '0011_platform_notifications')),
                ('usernotificationpreference', ('sk_notifications', '0003_preferences')),
                ('webpushsubscription', ('sk_notifications', '0006_web_push')),
            ],
            guard_version=2,
        ),
    ]
