"""Listing index of the exposed table (#1224); backwards keeps the previous infrastructure."""

import skeleton.common.migration_operations
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('sk_audit', '0002_record_infrastructure'),
        ('skeleton_support', '0001_initial'),
    ]

    operations = [
        skeleton.common.migration_operations.InstallRecordInfrastructure(
            app_label='skeleton_support',
            model_name='ticket',
            specification={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'code', 'sensitive': False, 'type': 'CharField'}, {'name': 'queue', 'sensitive': False, 'type': 'CharField'}, {'name': 'subject', 'sensitive': False, 'type': 'CharField'}, {'name': 'body', 'sensitive': True, 'type': 'TextField'}, {'name': 'category', 'sensitive': False, 'type': 'CharField'}, {'name': 'priority', 'sensitive': False, 'type': 'CharField'}, {'name': 'status', 'sensitive': False, 'type': 'CharField'}, {'name': 'awaiting', 'sensitive': False, 'type': 'CharField'}, {'name': 'flow_instance', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'last_activity_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'resolved_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'closed_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'idempotency_key', 'sensitive': False, 'type': 'CharField'}], 'guard_version': 2, 'immutable_fields': ['code', 'queue', 'idempotency_key'], 'list_index': True, 'scope': 'organization', 'sensitive_fields': ['body']},
            replaces={'columns': [{'name': 'sysid', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'created_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'updated_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'created_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'updated_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_by', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'deleted_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'revision', 'sensitive': False, 'type': 'PositiveBigIntegerField'}, {'name': 'organization_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'owner_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'visibility', 'sensitive': False, 'type': 'CharField'}, {'name': 'owning_group_id', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'code', 'sensitive': False, 'type': 'CharField'}, {'name': 'queue', 'sensitive': False, 'type': 'CharField'}, {'name': 'subject', 'sensitive': False, 'type': 'CharField'}, {'name': 'body', 'sensitive': True, 'type': 'TextField'}, {'name': 'category', 'sensitive': False, 'type': 'CharField'}, {'name': 'priority', 'sensitive': False, 'type': 'CharField'}, {'name': 'status', 'sensitive': False, 'type': 'CharField'}, {'name': 'awaiting', 'sensitive': False, 'type': 'CharField'}, {'name': 'flow_instance', 'sensitive': False, 'type': 'UUIDField'}, {'name': 'last_activity_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'resolved_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'closed_at', 'sensitive': False, 'type': 'DateTimeField'}, {'name': 'idempotency_key', 'sensitive': False, 'type': 'CharField'}], 'guard_version': 2, 'immutable_fields': ['code', 'queue', 'idempotency_key'], 'scope': 'organization', 'sensitive_fields': ['body']},
        ),
    ]
