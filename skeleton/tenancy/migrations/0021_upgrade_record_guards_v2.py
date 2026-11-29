from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_audit', '0002_record_infrastructure'),
        ('sk_tenancy', '0020_organization_mutable_slug'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_tenancy',
            models=[
                ('domainclaim', ('sk_tenancy', '0007_verified_domains')),
                ('externalaccess', ('sk_tenancy', '0013_external_access')),
                ('externalaccesspolicy', ('sk_tenancy', '0013_external_access')),
                ('externalinvitation', ('sk_tenancy', '0014_external_invitations')),
                ('identityprovideradmission', ('sk_tenancy', '0008_identity_providers')),
                ('Invitation', ('sk_audit', '0002_record_infrastructure')),
                ('joinlink', ('sk_tenancy', '0006_join_links')),
                ('joinrequest', ('sk_tenancy', '0006_join_links')),
                ('Membership', ('sk_tenancy', '0003_membership_self_discovery')),
                ('Organization', ('sk_tenancy', '0020_organization_mutable_slug')),
                ('organizationadmissionpolicy', ('sk_tenancy', '0005_admission_and_join_requests')),
                ('organizationdirectoryentry', ('sk_tenancy', '0007_verified_domains')),
                ('organizationpage', ('sk_tenancy', '0015_organization_pages')),
                ('organizationprovisioningrule', ('sk_tenancy', '0017_organization_provisioning_rules')),
                ('organizationsettinglock', ('sk_tenancy', '0016_organization_setting_locks')),
                ('organizationsettings', ('sk_tenancy', '0019_organization_mfa_policy')),
                ('organizationsignup', ('sk_tenancy', '0018_organization_signups')),
                ('organizationsite', ('sk_tenancy', '0011_organization_icon')),
                ('organizationsitepage', ('sk_tenancy', '0015_organization_pages')),
                ('sitedomain', ('sk_tenancy', '0012_site_domains')),
                ('sitedomainclaim', ('sk_tenancy', '0012_site_domains')),
                ('verifieddomain', ('sk_tenancy', '0007_verified_domains')),
            ],
            guard_version=2,
        ),
    ]
