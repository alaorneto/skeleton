# The configuration of an installed suite per organization (#1141).

import django.db.models.deletion
import django.db.models.manager
import django.utils.timezone
import uuid
from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):

    dependencies = [
        ('sk_system', '0018_component_suites'),
        ('sk_tenancy', '0022_invitation_name'),
    ]

    operations = [
        migrations.CreateModel(
            name='SuiteConfiguration',
            fields=[
                ('sysid', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ('updated_at', models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ('created_by', models.UUIDField(blank=True, editable=False, null=True)),
                ('updated_by', models.UUIDField(blank=True, editable=False, null=True)),
                ('deleted_by', models.UUIDField(blank=True, editable=False, null=True)),
                ('deleted_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('revision', models.PositiveBigIntegerField(default=1, editable=False)),
                ('suite_id', models.CharField(max_length=100)),
                ('configuration', models.JSONField(blank=True, default=dict)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(app_label)s_%(class)s_records', to='sk_tenancy.organization')),
            ],
            options={
                'abstract': False,
                'base_manager_name': 'all_objects',
                'default_manager_name': 'objects',
                'constraints': [models.CheckConstraint(condition=models.Q(('revision__gte', 1)), name='sk_system_suiteconfiguration_revision_positive'), models.CheckConstraint(condition=models.Q(('deleted_by__isnull', True), ('deleted_at__isnull', False), _connector='OR'), name='sk_system_suiteconfiguration_deleted_actor'), models.UniqueConstraint(fields=('organization', 'sysid'), name='sk_system_suiteconfiguration_org_sysid', violation_error_code='unique'), models.UniqueConstraint(fields=('organization', 'suite_id'), name='sk_system_suiteconfiguration_unique')],
            },
            managers=[
                ('objects', django.db.models.manager.Manager()),
                ('all_objects', django.db.models.manager.Manager()),
            ],
        ),
        InstallRecordInfrastructure(
            app_label='sk_system',
            model_name='suiteconfiguration',
            specification={'scope': 'organization', 'sensitive_fields': ['configuration'], 'immutable_fields': ['suite_id'], 'guard_version': 2, 'columns': [{'name': 'sysid', 'type': 'UUIDField', 'sensitive': False}, {'name': 'created_at', 'type': 'DateTimeField', 'sensitive': False}, {'name': 'updated_at', 'type': 'DateTimeField', 'sensitive': False}, {'name': 'created_by', 'type': 'UUIDField', 'sensitive': False}, {'name': 'updated_by', 'type': 'UUIDField', 'sensitive': False}, {'name': 'deleted_by', 'type': 'UUIDField', 'sensitive': False}, {'name': 'deleted_at', 'type': 'DateTimeField', 'sensitive': False}, {'name': 'revision', 'type': 'PositiveBigIntegerField', 'sensitive': False}, {'name': 'organization_id', 'type': 'UUIDField', 'sensitive': False}, {'name': 'suite_id', 'type': 'CharField', 'sensitive': False}, {'name': 'configuration', 'type': 'JSONField', 'sensitive': True}]},
        ),
    ]
