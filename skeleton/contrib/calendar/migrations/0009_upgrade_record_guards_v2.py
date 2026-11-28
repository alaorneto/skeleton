from django.db import migrations

from skeleton.common.migration_operations import UpgradeRecordGuards


class Migration(migrations.Migration):
    dependencies = [
        ('skeleton_calendar', '0008_managed_calendars'),
    ]

    operations = [
        UpgradeRecordGuards(
            app_label='skeleton_calendar',
            models=[
                ('calendar', ('skeleton_calendar', '0008_managed_calendars')),
                ('event', ('skeleton_calendar', '0007_managed_events')),
                ('eventattendee', ('skeleton_calendar', '0004_attendees')),
                ('eventreminder', ('skeleton_calendar', '0005_reminders')),
            ],
            guard_version=2,
        ),
    ]
