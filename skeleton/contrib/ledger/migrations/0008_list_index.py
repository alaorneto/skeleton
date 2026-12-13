"""Listing index of the exposed table (#1224); backwards keeps the previous infrastructure."""

import skeleton.common.migration_operations
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('sk_audit', '0002_record_infrastructure'),
        ('skeleton_ledger', '0007_upgrade_record_guards_v2'),
    ]

    operations = [
        skeleton.common.migration_operations.InstallRecordInfrastructure(
            app_label='skeleton_ledger',
            model_name='book',
            specification={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'name', 'sensitive': False, 'type': 'CharField'}, {'name': 'currency', 'sensitive': False, 'type': 'CharField'}, {'name': 'basis', 'sensitive': False, 'type': 'CharField'}, {'name': 'is_default', 'sensitive': False, 'type': 'BooleanField'}, {'name': 'locked_until', 'sensitive': False, 'type': 'DateField'}], 'guard_version': 2, 'immutable_fields': ['currency', 'basis'], 'list_index': True, 'scope': 'organization', 'sensitive_fields': []},
            replaces={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'name', 'sensitive': False, 'type': 'CharField'}, {'name': 'currency', 'sensitive': False, 'type': 'CharField'}, {'name': 'basis', 'sensitive': False, 'type': 'CharField'}, {'name': 'is_default', 'sensitive': False, 'type': 'BooleanField'}, {'name': 'locked_until', 'sensitive': False, 'type': 'DateField'}], 'guard_version': 2, 'immutable_fields': ['currency', 'basis'], 'scope': 'organization', 'sensitive_fields': []},
        ),
    ]
