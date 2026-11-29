from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_billing', '0012_invoice_status_refunded'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_billing',
            models=[
                ('billingaccount', ('sk_billing', '0006_providers')),
                ('bundleoffer', ('sk_billing', '0011_bundle_offers')),
                ('checkoutattempt', ('sk_billing', '0006_providers')),
                ('invoice', ('sk_billing', '0007_platform')),
                ('invoicecounter', ('sk_billing', '0001_initial')),
                ('invoiceline', ('sk_billing', '0010_invoice_line_metric')),
                ('payment', ('sk_billing', '0001_initial')),
                ('price', ('sk_billing', '0008_usage_terms')),
                ('product', ('sk_billing', '0001_initial')),
                ('provideraccount', ('sk_billing', '0006_providers')),
                ('providerevent', ('sk_billing', '0006_providers')),
                ('subscription', ('sk_billing', '0002_engine')),
                ('subscriptionitem', ('sk_billing', '0002_engine')),
                ('usagebalance', ('sk_billing', '0009_usage_events')),
                ('usageevent', ('sk_billing', '0009_usage_events')),
                ('usagesnapshot', ('sk_billing', '0004_usage')),
                ('voucher', ('sk_billing', '0003_vouchers')),
                ('voucherredemption', ('sk_billing', '0003_vouchers')),
            ],
            guard_version=2,
        ),
    ]
