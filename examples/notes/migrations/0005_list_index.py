"""Listing index of the exposed table (#1224); backwards keeps the previous infrastructure."""

import skeleton.common.migration_operations
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('example_notes', '0004_upgrade_record_guards_v2'),
        ('sk_audit', '0002_record_infrastructure'),
    ]

    operations = [
        skeleton.common.migration_operations.InstallRecordInfrastructure(
            app_label='example_notes',
            model_name='note',
            specification={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'code', 'sensitive': False, 'type': 'CharField'}, {'name': 'title', 'sensitive': False, 'type': 'CharField'}, {'name': 'body', 'sensitive': True, 'type': 'TextField'}], 'guard_version': 2, 'list_index': True, 'scope': 'organization', 'sensitive_fields': ['body']},
            replaces={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'code', 'sensitive': False, 'type': 'CharField'}, {'name': 'title', 'sensitive': False, 'type': 'CharField'}, {'name': 'body', 'sensitive': True, 'type': 'TextField'}], 'guard_version': 2, 'scope': 'organization', 'sensitive_fields': ['body']},
        ),
    ]
