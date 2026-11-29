"""One inbox row per person and notification (#902).

Before the constraint, an ``OFFSET`` fan-out could create a second row for the same person when
the audience changed between two batches. The duplicates are removed here, keeping one row per
``(notification, user)``: a row the person already read or archived wins, then the oldest. This
is the only physical deletion outside ``notifications.retention``; it touches only rows that are
exact repeats of another row of the same person (the same notification), and the deliveries
reference the notification, never the row, so nothing else changes. Idempotent: on a database
without duplicates it deletes nothing.
"""

from django.conf import settings
from django.db import migrations, models

DEDUPLICATE = """
SET LOCAL skeleton.system = 'on';
SET LOCAL skeleton.source = 'migration:sk_notifications.0015';
DELETE FROM sk_notifications_notificationrecipient AS row
USING (
    SELECT sysid, row_number() OVER (
        PARTITION BY notification_id, user_id
        ORDER BY (read_at IS NULL AND archived_at IS NULL), created_at, sysid
    ) AS position
    FROM sk_notifications_notificationrecipient
) AS ranked
WHERE row.sysid = ranked.sysid AND ranked.position > 1;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("sk_notifications", "0014_delivery_delivered_subscriptions"),
        ("sk_tenancy", "0021_upgrade_record_guards_v2"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunSQL(DEDUPLICATE, reverse_sql=migrations.RunSQL.noop),
        migrations.AddConstraint(
            model_name="notificationrecipient",
            constraint=models.UniqueConstraint(fields=("notification", "user"), name="sk_notif_recipient_once"),
        ),
    ]
