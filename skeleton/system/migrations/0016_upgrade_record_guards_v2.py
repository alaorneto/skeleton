from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_audit', '0002_record_infrastructure'),
        ('sk_system', '0015_app_bundles'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_system',
            models=[
                ('appavailability', ('sk_system', '0012_app_availability_limits')),
                ('appbundle', ('sk_system', '0015_app_bundles')),
                ('appinstallation', ('sk_system', '0003_appinstallation')),
                ('apporganizationgrant', ('sk_system', '0006_app_availability')),
                ('componentinstallation', ('sk_system', '0004_deployment')),
                ('deploymentoperation', ('sk_system', '0004_deployment')),
                ('FieldDefinition', ('sk_audit', '0002_record_infrastructure')),
                ('instanceidentity', ('sk_system', '0014_instance_identity')),
                ('nativeclientchannel', ('sk_system', '0011_native_client_releases')),
                ('nativeclientrelease', ('sk_system', '0011_native_client_releases')),
                ('nativeclientsync', ('sk_system', '0011_native_client_releases')),
                ('organizationbundle', ('sk_system', '0015_app_bundles')),
                ('organizationlimitoverride', ('sk_system', '0013_organization_limit_overrides')),
                ('TableDefinition', ('sk_audit', '0002_record_infrastructure')),
            ],
            guard_version=2,
        ),
    ]
