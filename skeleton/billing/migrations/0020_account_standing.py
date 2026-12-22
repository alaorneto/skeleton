import django.db.models.deletion
import django.db.models.manager
import django.utils.timezone
import uuid
from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):

    dependencies = [
        ('sk_billing', '0019_overage_cap'),
        ('sk_tenancy', '0025_external_signup'),
    ]

    operations = [
        migrations.CreateModel(
            name='AccountStanding',
            fields=[
                ('sysid', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ('updated_at', models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ('currency', models.CharField(max_length=3)),
                ('access_state', models.CharField(choices=[('active', 'Em dia'), ('past_due', 'Em atraso'), ('restricted', 'Somente leitura'), ('suspended', 'Suspensa')], max_length=16)),
                ('access_override_until', models.DateTimeField(blank=True, null=True)),
                ('overdue_amount', models.BigIntegerField(default=0)),
                ('overdue_count', models.PositiveIntegerField(default=0)),
                ('invoice_id', models.UUIDField(blank=True, null=True)),
                ('invoice_number', models.CharField(blank=True, default='', max_length=40)),
                ('invoice_status', models.CharField(blank=True, default='', max_length=16)),
                ('oldest_due_at', models.DateTimeField(blank=True, null=True)),
                ('payment_pending', models.BooleanField(default=False)),
                ('subject_organization', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='sk_tenancy.organization')),
            ],
            options={
                'abstract': False,
                'base_manager_name': 'all_objects',
                'default_manager_name': 'objects',
                'indexes': [models.Index(condition=models.Q(('overdue_count__gt', 0)), fields=['oldest_due_at'], name='sk_billing_standing_overdue')],
            },
            managers=[
                ('objects', django.db.models.manager.Manager()),
                ('all_objects', django.db.models.manager.Manager()),
            ],
        ),
        InstallRecordInfrastructure(
            "sk_billing",
            "accountstanding",
            {
                "columns": [
                    {"name": "sysid", "sensitive": False, "type": "UUIDField"},
                    {"name": "created_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "updated_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "subject_organization_id", "sensitive": False, "type": "UUIDField"},
                    {"name": "currency", "sensitive": False, "type": "CharField"},
                    {"name": "access_state", "sensitive": False, "type": "CharField"},
                    {"name": "access_override_until", "sensitive": False, "type": "DateTimeField"},
                    {"name": "overdue_amount", "sensitive": False, "type": "BigIntegerField"},
                    {"name": "overdue_count", "sensitive": False, "type": "PositiveIntegerField"},
                    {"name": "invoice_id", "sensitive": False, "type": "UUIDField"},
                    {"name": "invoice_number", "sensitive": False, "type": "CharField"},
                    {"name": "invoice_status", "sensitive": False, "type": "CharField"},
                    {"name": "oldest_due_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "payment_pending", "sensitive": False, "type": "BooleanField"},
                ],
                "immutable_fields": ["subject_organization_id"],
                "guard_version": 2,
                "lifecycle": "operational",
                "scope": "global",
                "sensitive_fields": [],
            },
        ),
    ]
