"""Only exposed organization tables freeze the listing index (#1224)."""

from types import SimpleNamespace

import pytest

from skeleton.common.migration_operations import (
    InstallRecordInfrastructure,
    build_infrastructure_specification,
    list_index_name,
    list_index_sql,
)


def test_the_frozen_listing_index_follows_exposure_for_every_registered_table():
    from skeleton.system.checks import frozen_operations
    from skeleton.system.registry import all_specs

    frozen = frozen_operations(from_migrations=True)[0]
    for spec in all_specs():
        operation = frozen.get(spec.model._meta.label_lower)
        if operation is None:
            continue
        built = build_infrastructure_specification(spec.model, spec)
        assert built.get("list_index") is (True if spec.expose_api else None), spec.model._meta.label_lower
        # Derived, global and operational tables are never exposed, so they never get it.
        assert operation.specification.get("list_index") == built.get("list_index"), spec.model._meta.label_lower


@pytest.mark.parametrize(
    "specification",
    [
        {"scope": "organization", "list_index": False},
        {"scope": "organization", "list_index": "yes"},
        {"scope": "global", "list_index": True},
        {"scope": "organization", "lifecycle": "operational", "list_index": True},
    ],
)
def test_a_listing_index_outside_an_exposed_organization_table_is_refused(specification):
    with pytest.raises(ValueError, match="list_index"):
        InstallRecordInfrastructure("app", "model", specification)


def test_the_listing_index_is_partial_and_ordered_like_the_generic_list():
    sql = list_index_sql("app_model", lambda name: f'"{name}"')
    assert list_index_name("app_model") == "app_model_sk_list"
    assert sql == (
        'CREATE INDEX IF NOT EXISTS "app_model_sk_list" ON skeleton."app_model" '
        "(organization_id,created_at,sysid) WHERE deleted_at IS NULL"
    )


@pytest.mark.needs_example_app
def test_a_spec_without_expose_api_builds_no_listing_index():
    from examples.notes.models import NoteCategory

    spec = SimpleNamespace(scope="global", sensitive_fields=())
    assert "list_index" not in build_infrastructure_specification(NoteCategory, spec)
