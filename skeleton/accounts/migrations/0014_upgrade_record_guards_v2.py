from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_accounts', '0013_user_mfa_reset_at'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_accounts',
            models=[
                ('erasurerequest', ('sk_accounts', '0008_erasure_requests')),
                ('identityprovider', ('sk_accounts', '0006_identity_provider_sync')),
                ('nativeclient', ('sk_accounts', '0010_native_clients')),
                ('platformroleassignment', ('sk_accounts', '0007_platform_roles')),
                ('user', ('sk_accounts', '0013_user_mfa_reset_at')),
                ('userprofile', ('sk_accounts', '0011_profile_color_scheme')),
            ],
            guard_version=2,
        ),
    ]
