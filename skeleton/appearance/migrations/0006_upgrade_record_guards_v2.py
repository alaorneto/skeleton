from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('sk_appearance', '0005_theme_font_default'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='sk_appearance',
            models=[
                ('instancebrand', ('sk_appearance', '0004_app_theme')),
                ('instancepage', ('sk_appearance', '0002_instance_page')),
                ('instancetheme', ('sk_appearance', '0003_theme_packages')),
            ],
            guard_version=2,
        ),
    ]
