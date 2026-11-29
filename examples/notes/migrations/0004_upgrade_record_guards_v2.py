from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('example_notes', '0003_note_category'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='example_notes',
            models=[
                ('note', ('example_notes', '0001_initial')),
                ('notecategory', ('example_notes', '0003_note_category')),
            ],
            guard_version=2,
        ),
    ]
